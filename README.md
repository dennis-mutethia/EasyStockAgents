# EasyStock Agents (agents.easystock.co.ke)

Referral programme portal for EasyStock. Agents share a link or code; shops that sign up
and subscribe earn the agent commission, paid out by M-PESA.

Built on the EasyStock app's Flask shell and theme, as its own repo. It shares the
**same Postgres database** as the app and never writes to the app's tables.

| | |
|---|---|
| Agent pages | Dashboard, Referrals, Earnings (trend + history), Payouts, Leaderboard, Share, Profile |
| Admin pages | Agents (add / activate / suspend / reset password), Payout requests (mark paid / reject) |
| Commission | KSh 300 on a referred shop's first paid subscription, KSh 100 on each later payment within 12 months (editable, see below) |
| Payout | Agent requests their whole available balance (min KSh 1,000); admin sends M-PESA, enters the code, marks paid |

## Setup

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env_template .env          # fill in SECRET_KEY and DATABASE_URL (same DB as the app)

psql "$DATABASE_URL" -f sql/agents_schema.sql      # additive + idempotent, safe on the live DB
python create_admin.py "Your Name" 0712345678 "a-strong-password"
python app.py                                      # http://localhost:5001
```

Then make the three small edits in the EasyStock app: **docs/APP_INTEGRATION.md**.

> Do not run the app's `db_schema.sql` / `db.migration()` against the shared database from this
> repo: it starts with `DROP TABLE` statements. This repo only ever uses `sql/agents_schema.sql`.

## Deploy (Vercel)

`vercel.json` is already set up like the app. Add the env vars from `.env_template`, then point
`agents.easystock.co.ke` (CNAME) at the Vercel project.

## How commissions work

1. Agent registers (PENDING) -> admin activates -> referral code works.
2. A visitor opens `app.easystock.co.ke/r/<code>` (or types the code) -> the app saves a row in `agent_referrals`.
3. The app inserts a row in `subscription_payments` after each successful Paystack charge.
4. A database trigger (`agent_award_commission`) creates the commission. Free trials (amount 0), unreferred shops
   and payments outside the 12-month window earn nothing; a repeated Paystack reference cannot double-pay.
5. Commission lifecycle: `AVAILABLE` -> `REQUESTED` (payout requested) -> `PAID`. Rejecting a payout returns it to `AVAILABLE`.

Change rates without a deploy:

```sql
UPDATE agent_settings SET value = '400' WHERE key = 'initial_commission';  -- also renewal_commission, renewal_months, min_payout
```

## Notes

* Agents only see the business name, package and status of shops they referred, never phone numbers or shop data.
* Sessions use a signed cookie (7 days), all forms are CSRF-protected, agent passwords use salted hashes
  (the app's unsalted SHA-256 is untouched, since agents live in their own table).
* "Forgot password" sends the agent to WhatsApp support; admins reset it from **Agents > Reset password**.
* Tests: `DATABASE_URL=<scratch local db> SECRET_KEY=x python tests/smoke_test.py` (refuses to run on a non-local DB).
