-- =========================================================
-- EASYSTOCK AGENTS: referral programme schema
-- Safe to run on the SHARED production database:
--   * additive only (CREATE ... IF NOT EXISTS / CREATE OR REPLACE)
--   * never DROPs anything
--   * touches no existing EasyStock table
-- Run once:  psql "$DATABASE_URL" -f sql/agents_schema.sql
-- =========================================================

-- ---------- Programme settings (editable without a redeploy) ----------
CREATE TABLE IF NOT EXISTS agent_settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

INSERT INTO agent_settings (key, value) VALUES
  ('initial_commission', '300'),   -- KSh for a referred company's first paid subscription
  ('renewal_commission', '100'),   -- KSh for each later paid subscription ...
  ('renewal_months',     '12'),    -- ... made within this many months of the first one
  ('min_payout',         '1000')   -- minimum balance before an agent can request a payout
ON CONFLICT (key) DO NOTHING;

-- ---------- Agents ----------
CREATE TABLE IF NOT EXISTS agents (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  phone         TEXT NOT NULL UNIQUE,
  email         TEXT,
  mpesa_phone   TEXT,
  password_hash TEXT NOT NULL,
  referral_code TEXT NOT NULL UNIQUE CHECK (referral_code ~ '^[a-z0-9]{4,20}$'),
  status        TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'ACTIVE', 'SUSPENDED')),
  is_admin      BOOLEAN NOT NULL DEFAULT FALSE,
  created_at    TIMESTAMP NOT NULL DEFAULT NOW(),
  updated_at    TIMESTAMP
);

-- ---------- Which agent referred which company (one agent per company, ever) ----------
CREATE TABLE IF NOT EXISTS agent_referrals (
  id            SERIAL PRIMARY KEY,
  agent_id      INT  NOT NULL REFERENCES agents(id),
  company_id    INT  NOT NULL UNIQUE,          -- companies.id (no FK: keeps the two apps decoupled)
  referral_code TEXT NOT NULL,                 -- the code as typed at signup, for audit
  created_at    TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_referrals_agent ON agent_referrals(agent_id);

-- ---------- Subscription payments (WRITTEN BY THE EASYSTOCK APP) ----------
-- The existing `payments` table is bill-oriented; licence payments were never
-- recorded anywhere. The app inserts one row here after each successful
-- Paystack charge. A trigger below turns it into a commission.
CREATE TABLE IF NOT EXISTS subscription_payments (
  id         SERIAL PRIMARY KEY,
  company_id INT  NOT NULL,
  license_id INT,
  package_id INT,
  amount     DOUBLE PRECISION NOT NULL,
  reference  TEXT UNIQUE,                      -- Paystack reference: blocks double-counting
  paid_at    TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_subscription_payments_company ON subscription_payments(company_id);

-- ---------- Payouts ----------
CREATE TABLE IF NOT EXISTS agent_payouts (
  id           SERIAL PRIMARY KEY,
  agent_id     INT  NOT NULL REFERENCES agents(id),
  amount       DOUBLE PRECISION NOT NULL,
  mpesa_phone  TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'REQUESTED'
               CHECK (status IN ('REQUESTED', 'PAID', 'REJECTED')),
  mpesa_ref    TEXT,
  note         TEXT,
  requested_at TIMESTAMP NOT NULL DEFAULT NOW(),
  processed_at TIMESTAMP,
  processed_by INT REFERENCES agents(id)
);
CREATE INDEX IF NOT EXISTS idx_agent_payouts_agent ON agent_payouts(agent_id);

-- ---------- Commissions ----------
-- AVAILABLE -> REQUESTED (attached to a payout) -> PAID.  CANCELLED = clawed back by admin.
CREATE TABLE IF NOT EXISTS agent_commissions (
  id                      SERIAL PRIMARY KEY,
  agent_id                INT  NOT NULL REFERENCES agents(id),
  company_id              INT  NOT NULL,
  subscription_payment_id INT  NOT NULL UNIQUE REFERENCES subscription_payments(id),
  type                    TEXT NOT NULL CHECK (type IN ('INITIAL', 'RENEWAL')),
  amount                  DOUBLE PRECISION NOT NULL,
  status                  TEXT NOT NULL DEFAULT 'AVAILABLE'
                          CHECK (status IN ('AVAILABLE', 'REQUESTED', 'PAID', 'CANCELLED')),
  payout_id               INT REFERENCES agent_payouts(id),
  created_at              TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_commissions_agent ON agent_commissions(agent_id, status);

-- ---------- Trigger: subscription payment -> commission ----------
CREATE OR REPLACE FUNCTION agent_award_commission()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
  v_agent_id   INT;
  v_prior      INT;
  v_first_paid TIMESTAMP;
  v_months     INT;
  v_type       TEXT;
  v_amount     DOUBLE PRECISION;
BEGIN
  -- Free trials and zero-value rows never earn anything
  IF NEW.amount IS NULL OR NEW.amount <= 0 THEN
    RETURN NEW;
  END IF;

  SELECT agent_id INTO v_agent_id FROM agent_referrals WHERE company_id = NEW.company_id;
  IF v_agent_id IS NULL THEN
    RETURN NEW;                                   -- company was not referred
  END IF;

  SELECT COUNT(*), MIN(paid_at) INTO v_prior, v_first_paid
  FROM subscription_payments
  WHERE company_id = NEW.company_id AND amount > 0 AND id < NEW.id;

  IF v_prior = 0 THEN
    v_type   := 'INITIAL';
    v_amount := COALESCE((SELECT value::DOUBLE PRECISION FROM agent_settings WHERE key = 'initial_commission'), 300);
  ELSE
    v_months := COALESCE((SELECT value::INT FROM agent_settings WHERE key = 'renewal_months'), 12);
    IF NEW.paid_at > v_first_paid + make_interval(months => v_months) THEN
      RETURN NEW;                                 -- outside the renewal window
    END IF;
    v_type   := 'RENEWAL';
    v_amount := COALESCE((SELECT value::DOUBLE PRECISION FROM agent_settings WHERE key = 'renewal_commission'), 100);
  END IF;

  INSERT INTO agent_commissions (agent_id, company_id, subscription_payment_id, type, amount)
  VALUES (v_agent_id, NEW.company_id, NEW.id, v_type, v_amount)
  ON CONFLICT (subscription_payment_id) DO NOTHING;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_agent_award_commission ON subscription_payments;
CREATE TRIGGER trg_agent_award_commission
  AFTER INSERT ON subscription_payments
  FOR EACH ROW EXECUTE FUNCTION agent_award_commission();
