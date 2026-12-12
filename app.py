import os
from datetime import timedelta
from functools import wraps
from urllib.parse import quote

from dotenv import load_dotenv
from flask import Flask, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_wtf.csrf import CSRFProtect

from utils.admin import Admin
from utils.agents import Agents
from utils.db import Db
from utils.helper import Helper
from utils.portal import Portal

load_dotenv()

IS_DEBUG = os.getenv('IS_DEBUG', 'False') in ['True', '1', 't']

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY')
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 31536000  # static files are cached a year: bump ?v= on CSS changes
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = not IS_DEBUG   # HTTPS only in production
app.config['REMEMBER_COOKIE_SECURE'] = not IS_DEBUG
app.config['REMEMBER_COOKIE_HTTPONLY'] = True

CSRFProtect(app)

APP_BASE_URL = os.getenv('APP_BASE_URL', 'https://app.easystock.co.ke').rstrip('/')
SUPPORT_WHATSAPP = os.getenv('SUPPORT_WHATSAPP', '254105565532')

db = Db()

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'


@app.before_request
def keep_db_alive():
    if request.endpoint != 'static':
        db.ensure_connection()


@login_manager.user_loader
def load_user(user_id):
    return Agents(db).get_by_id(user_id)


@app.context_processor
def inject_globals():
    return {
        'money': Helper.money,
        'support_whatsapp': SUPPORT_WHATSAPP,
        'referral_link': (lambda code: f"{APP_BASE_URL}/r/{code}"),
    }


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def whatsapp_share_url(agent):
    text = (f"Run your shop smarter with EasyStock: track stock, sales and profit from your phone. "
            f"Sign up here: {APP_BASE_URL}/r/{agent.referral_code}")
    return f"https://wa.me/?text={quote(text)}"


# ------------------------------------------------------------------ auth
@app.route('/')
def index():
    return redirect(url_for('dashboard'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    error = None
    if request.method == 'POST':
        phone = Helper.normalize_phone(request.form.get('phone', ''))
        agent = Agents(db).authenticate(phone, request.form.get('password', ''))
        if agent is None:
            error = 'Login failed! Phone and password do not match.'
        elif agent.status == 'SUSPENDED':
            error = 'Your agent account is suspended. Please contact support.'
        else:
            login_user(agent, remember=True)
            return redirect(url_for('dashboard'))
    return render_template('login.html', error=error, tab='login')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    error = None
    if request.method == 'POST':
        f = request.form
        if f.get('password') != f.get('confirm_password'):
            error = 'Passwords do not match.'
        else:
            agent, error = Agents(db).register(f.get('name'), f.get('phone'), f.get('password'), f.get('email'))
            if agent:
                login_user(agent, remember=True)
                if not agent.is_approved:
                    flash('Welcome! Your account is awaiting approval. We will activate it shortly.', 'success')
                return redirect(url_for('dashboard'))
    return render_template('login.html', error=error, tab='register')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))


# ------------------------------------------------------------------ agent pages
@app.route('/dashboard')
@login_required
def dashboard():
    portal = Portal(db)
    return render_template(
        'dashboard.html', page_title='Agent Dashboard', menu='dashboard',
        summary=portal.summary(current_user.id),
        referrals=portal.referrals(current_user.id, limit=5),
        settings=portal.settings(),
        whatsapp_url=whatsapp_share_url(current_user))


@app.route('/referrals')
@login_required
def referrals():
    portal = Portal(db)
    return render_template('referrals.html', page_title='My Referrals', menu='referrals',
                           referrals=portal.referrals(current_user.id),
                           whatsapp_url=whatsapp_share_url(current_user))


@app.route('/earnings')
@login_required
def earnings():
    portal = Portal(db)
    labels, values = portal.monthly_trend(current_user.id)
    return render_template('earnings.html', page_title='My Earnings', menu='earnings',
                           summary=portal.summary(current_user.id),
                           commissions=portal.commissions(current_user.id),
                           labels=labels, values=values, settings=portal.settings())


@app.route('/payouts', methods=['GET', 'POST'])
@login_required
def payouts():
    portal = Portal(db)
    if request.method == 'POST':
        if not current_user.is_approved:
            flash('Your account must be active before you can request a payout.', 'error')
        else:
            amount, error = portal.request_payout(current_user)
            if error:
                flash(error, 'error')
            else:
                flash(f"Payout of KSh {Helper.money(amount)} requested. Payments are made via M-PESA within 1-2 working days.", 'success')
        return redirect(url_for('payouts'))
    return render_template('payouts.html', page_title='Payouts', menu='payouts',
                           summary=portal.summary(current_user.id),
                           payouts=portal.payouts(current_user.id), settings=portal.settings())


@app.route('/leaderboard')
@login_required
def leaderboard():
    period = 'all' if request.args.get('period') == 'all' else 'month'
    portal = Portal(db)
    return render_template('leaderboard.html', page_title='Agent Leaderboard', menu='leaderboard',
                           period=period, rows=portal.leaderboard(period),
                           my_rank=portal.rank_of(current_user.id, period))


@app.route('/share')
@login_required
def share():
    return render_template('share.html', page_title='Share EasyStock', menu='share',
                           rank=Portal(db).rank_of(current_user.id),
                           whatsapp_url=whatsapp_share_url(current_user))


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    agents = Agents(db)
    if request.method == 'POST':
        action = request.form.get('action')
        error = None
        if action == 'details':
            error = agents.update_profile(current_user.id, request.form.get('name', ''),
                                          request.form.get('email'), request.form.get('mpesa_phone', ''))
            if not error and request.form.get('referral_code', '') != current_user.referral_code:
                error = agents.update_code(current_user.id, request.form.get('referral_code', ''))
        elif action == 'password':
            error = agents.change_password(current_user.id, request.form.get('current_password', ''),
                                           request.form.get('new_password', ''))
        flash(error or 'Saved.', 'error' if error else 'success')
        return redirect(url_for('profile'))
    return render_template('profile.html', page_title='My Profile', menu='profile',
                           has_referrals=bool(Portal(db).summary(current_user.id)['total_referrals']),
                           whatsapp_url=whatsapp_share_url(current_user))


@app.route('/api/code-available')
@login_required
def code_available():
    code = Helper.clean_code(request.args.get('code', ''))
    ok = 4 <= len(code) <= 20 and Agents(db).code_available(code, current_user.id)
    return jsonify({'code': code, 'available': ok})


# ------------------------------------------------------------------ admin
@app.route('/admin/agents', methods=['GET', 'POST'])
@admin_required
def admin_agents():
    admin = Admin(db)
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add':
            f = request.form
            agent, error = Agents(db).register(f.get('name'), f.get('phone'), f.get('password'),
                                               f.get('email'), status='ACTIVE')
            flash(error or f"Agent {agent.name} added. Referral code: {agent.referral_code}",
                  'error' if error else 'success')
        elif action in ('activate', 'suspend'):
            admin.set_status(request.form.get('agent_id', type=int),
                             'ACTIVE' if action == 'activate' else 'SUSPENDED')
            flash('Agent updated.', 'success')
        elif action == 'reset_password':
            temp = admin.reset_password(request.form.get('agent_id', type=int))
            flash(f"Temporary password: {temp}  (share it with the agent and ask them to change it)", 'success')
        return redirect(url_for('admin_agents', **{k: v for k, v in request.args.items()}))

    search = request.args.get('q', '').strip()
    status = request.args.get('status', '')
    return render_template('admin/agents.html', page_title='Agents Management', menu='admin_agents',
                           stats=admin.stats(), agents=admin.agents(search, status),
                           search=search, status=status)


@app.route('/admin/payouts', methods=['GET', 'POST'])
@admin_required
def admin_payouts():
    admin = Admin(db)
    if request.method == 'POST':
        payout_id = request.form.get('payout_id', type=int)
        if request.form.get('action') == 'paid':
            error = admin.mark_paid(payout_id, current_user.id, request.form.get('mpesa_ref'))
        else:
            error = admin.reject(payout_id, current_user.id, request.form.get('note'))
        flash(error or 'Payout updated.', 'error' if error else 'success')
        return redirect(url_for('admin_payouts', status=request.args.get('status', '')))

    status = request.args.get('status', 'REQUESTED')
    return render_template('admin/payouts.html', page_title='Payout Requests', menu='admin_payouts',
                           stats=admin.stats(), payouts=admin.payouts(status), status=status)


@app.errorhandler(403)
def forbidden(_):
    return render_template('error.html', page_title='Not allowed', message='You do not have access to that page.'), 403


@app.errorhandler(404)
def not_found(_):
    return render_template('error.html', page_title='Page not found', message='That page does not exist.'), 404


if __name__ == '__main__':
    app.run(debug=IS_DEBUG, port=int(os.getenv('APP_PORT', 5001)))
