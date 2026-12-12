"""End-to-end smoke test against a scratch Postgres that already has the EasyStock schema
and sql/agents_schema.sql applied.   DATABASE_URL=... SECRET_KEY=x python tests/smoke_test.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('IS_DEBUG', 'True')

if not any(h in os.environ.get('DATABASE_URL', '') for h in ('localhost', '127.0.0.1')):
    sys.exit('Refusing to run: this test TRUNCATES tables. Point DATABASE_URL at a scratch local database.')

from app import app, db  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
db.ensure_connection()
db.run("TRUNCATE agent_commissions, agent_payouts, agent_referrals, subscription_payments, agents RESTART IDENTITY CASCADE")
db.run("TRUNCATE companies, licenses RESTART IDENTITY")

def check(cond, msg):
    print(("PASS  " if cond else "FAIL  ") + msg)
    if not cond:
        sys.exit(1)

# --- seed three companies: referred+paying, referred+trial, not referred
for i, name in enumerate(['DEMO WINES', 'JOHNS BAR', 'CITY MINI MART'], start=1):
    lic = db.run("INSERT INTO licenses (key, package_id, expires_at) VALUES (%s, 1, NOW() + INTERVAL '7 days') RETURNING id", (f'k{i}',))
    db.run("INSERT INTO companies (name, license_id) VALUES (%s, %s)", (name, lic['id']))

web = app.test_client()
admin_web = app.test_client()

# --- registration: new agent is PENDING, gets a code from their name
r = web.post('/register', data={'name': 'john mwangi', 'phone': '+254 712 345 678', 'password': 'secret1',
                                'confirm_password': 'secret1'}, follow_redirects=True)
a = db.one("SELECT * FROM agents WHERE phone = '0712345678'")
check(r.status_code == 200 and a and a['status'] == 'PENDING', "register creates a PENDING agent, phone normalised")
check(a['referral_code'] == 'johnmwangi', "referral code derived from name")
check(b'awaiting approval' in r.data, "pending banner shown")
r = app.test_client().post('/register', data={'name': 'x', 'phone': '0712345678', 'password': 'secret1', 'confirm_password': 'secret1'})
check(b'at least' in r.data or b'full name' in r.data or b'already' in r.data, "bad / duplicate registration rejected")

# --- admin bootstrap + activation
os.system('python create_admin.py "Boss Admin" 0700000001 "adminpass1" >/dev/null')
r = admin_web.post('/login', data={'phone': '0700000001', 'password': 'adminpass1'}, follow_redirects=True)
check(r.status_code == 200 and b'Agent Dashboard' in r.data, "admin can log in")
r = web.get('/admin/agents'); check(r.status_code == 403, "non-admin blocked from /admin/agents")
admin_web.post('/admin/agents', data={'action': 'activate', 'agent_id': a['id']})
check(db.one("SELECT status FROM agents WHERE id=%s", (a['id'],))['status'] == 'ACTIVE', "admin activates agent")

# --- attach referrals (what the EasyStock app will do at signup)
db.run("INSERT INTO agent_referrals (agent_id, company_id, referral_code) VALUES (%s, 1, 'johnmwangi'), (%s, 2, 'johnmwangi')", (a['id'], a['id']))

def pay(company, amount, ref, paid_at='NOW()'):
    db.run(f"INSERT INTO subscription_payments (company_id, package_id, amount, reference, paid_at) VALUES (%s, 2, %s, %s, {paid_at})", (company, amount, ref))

def commissions():
    return db.all("SELECT company_id, type, amount FROM agent_commissions ORDER BY id")

pay(1, 1000, 'R1');  check(commissions() == [{'company_id': 1, 'type': 'INITIAL', 'amount': 300}], "first payment -> INITIAL KSh 300")
pay(1, 1000, 'R2');  check(len(commissions()) == 2 and commissions()[1]['type'] == 'RENEWAL' and commissions()[1]['amount'] == 100, "second payment -> RENEWAL KSh 100")
pay(1, 1000, 'R3', "NOW() + INTERVAL '13 months'"); check(len(commissions()) == 2, "payment after 12 months earns nothing")
pay(2, 0, 'R4');     check(len(commissions()) == 2, "free trial row earns nothing")
pay(3, 1000, 'R5');  check(len(commissions()) == 2, "unreferred company earns nothing")
try:
    pay(1, 1000, 'R1'); check(False, "duplicate Paystack reference must be rejected")
except Exception:
    db.conn.rollback(); check(True, "duplicate Paystack reference rejected (no double commission)")

# --- every agent page renders
agent_web = app.test_client()
agent_web.post('/login', data={'phone': '0712345678', 'password': 'secret1'})
for path in ['/dashboard', '/referrals', '/earnings', '/payouts', '/leaderboard', '/leaderboard?period=all', '/share', '/profile']:
    r = agent_web.get(path)
    check(r.status_code == 200, f"GET {path} -> 200")
d = agent_web.get('/dashboard').data.decode()
check('KSh 400' in d and 'DEMO WINES' in d and 'JOHNS BAR' in d, "dashboard shows earnings and referred businesses")
check('app.easystock.co.ke/r/johnmwangi' in d, "referral link built from APP_BASE_URL")
check('Paid' in d and 'Trial' in d, "referral statuses Paid / Trial")

# --- payouts: below minimum, then above
agent_web.post('/payouts'); check(db.one("SELECT COUNT(*) c FROM agent_payouts")['c'] == 0, "payout blocked below KSh 1,000")
for i in range(7):
    pay(1, 1000, f'X{i}')           # 7 more renewals = 700 -> total 1100
check(agent_web.get('/payouts').status_code == 200, "payouts page renders")
agent_web.post('/payouts')
p = db.one("SELECT * FROM agent_payouts"); check(p and p['amount'] == 1100 and p['status'] == 'REQUESTED', "payout of KSh 1,100 requested")
check(db.one("SELECT COUNT(*) c FROM agent_commissions WHERE status='REQUESTED'")['c'] == 9, "commissions locked to the payout")
agent_web.post('/payouts'); check(db.one("SELECT COUNT(*) c FROM agent_payouts")['c'] == 1, "second request with 0 available is refused")

# --- admin pages + approve / reject
for path in ['/admin/agents', '/admin/payouts', '/admin/payouts?status=PAID', '/admin/agents?q=john&status=ACTIVE']:
    check(admin_web.get(path).status_code == 200, f"GET {path} -> 200 (admin)")
admin_web.post('/admin/payouts', data={'action': 'reject', 'payout_id': p['id'], 'note': 'wrong number'})
check(db.one("SELECT COUNT(*) c FROM agent_commissions WHERE status='AVAILABLE'")['c'] == 9, "reject returns money to available balance")
agent_web.post('/payouts'); p2 = db.one("SELECT * FROM agent_payouts WHERE status='REQUESTED'")
admin_web.post('/admin/payouts', data={'action': 'paid', 'payout_id': p2['id'], 'mpesa_ref': 'ab12cd34ef'})
check(db.one("SELECT SUM(amount) s FROM agent_commissions WHERE status='PAID'")['s'] == 1100, "mark paid -> commissions PAID")
admin_web.post('/admin/payouts', data={'action': 'paid', 'payout_id': p2['id'], 'mpesa_ref': 'ZZZZZZZZ'})
check(db.one("SELECT mpesa_ref FROM agent_payouts WHERE id=%s", (p2['id'],))['mpesa_ref'] == 'AB12CD34EF', "a processed payout cannot be paid twice")

# --- profile: code locked once referrals exist; password change; suspend logs out
r = agent_web.post('/profile', data={'action': 'details', 'name': 'John Mwangi', 'mpesa_phone': '0722000111', 'email': '', 'referral_code': 'newcode1'}, follow_redirects=True)
check(db.one("SELECT referral_code FROM agents WHERE id=%s", (a['id'],))['referral_code'] == 'johnmwangi', "referral code locked after first referral")
agent_web.post('/profile', data={'action': 'password', 'current_password': 'secret1', 'new_password': 'newsecret2'})
check(app.test_client().post('/login', data={'phone': '0712345678', 'password': 'newsecret2'}).status_code == 302, "password changed")
admin_web.post('/admin/agents', data={'action': 'suspend', 'agent_id': a['id']})
check(agent_web.get('/dashboard').status_code == 302, "suspended agent is logged out on next request")
check(b'suspended' in app.test_client().post('/login', data={'phone': '0712345678', 'password': 'newsecret2'}).data, "suspended agent cannot log in")
print("\nALL CHECKS PASSED")
