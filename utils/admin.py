import secrets

from werkzeug.security import generate_password_hash

from utils.helper import Helper


class Admin():
    """Operations only an admin agent may run."""

    def __init__(self, db):
        self.db = db

    def stats(self):
        return self.db.one(
            """
            SELECT
              (SELECT COUNT(*) FROM agents WHERE is_admin = FALSE)                          AS total_agents,
              (SELECT COUNT(*) FROM agents WHERE is_admin = FALSE AND status = 'ACTIVE')    AS active_agents,
              (SELECT COUNT(*) FROM agents WHERE is_admin = FALSE AND status = 'PENDING')   AS pending_agents,
              (SELECT COUNT(*) FROM agents WHERE is_admin = FALSE AND status = 'SUSPENDED') AS suspended_agents,
              (SELECT COALESCE(SUM(amount), 0) FROM agent_commissions WHERE status <> 'CANCELLED') AS total_commissions,
              (SELECT COALESCE(SUM(amount), 0) FROM agent_payouts WHERE status = 'REQUESTED')      AS payouts_due
            """)

    def agents(self, search='', status=''):
        sql = """
            SELECT a.id, a.name, a.phone, a.referral_code, a.status, a.created_at,
              (SELECT COUNT(*) FROM agent_referrals r WHERE r.agent_id = a.id) AS referrals,
              (SELECT COUNT(*) FROM agent_commissions c
                 WHERE c.agent_id = a.id AND c.type = 'INITIAL' AND c.status <> 'CANCELLED') AS paid_customers,
              COALESCE((SELECT SUM(c.amount) FROM agent_commissions c
                 WHERE c.agent_id = a.id AND c.status <> 'CANCELLED'), 0) AS earnings
            FROM agents a WHERE a.is_admin = FALSE
        """
        params = []
        if search:
            sql += " AND (a.name ILIKE %s OR a.phone LIKE %s OR a.referral_code LIKE %s)"
            like = f"%{search}%"
            params += [like, like, like.lower()]
        if status in ('PENDING', 'ACTIVE', 'SUSPENDED'):
            sql += " AND a.status = %s"
            params.append(status)
        sql += " ORDER BY a.created_at DESC"
        return self.db.all(sql, tuple(params))

    def set_status(self, agent_id, status):
        if status in ('PENDING', 'ACTIVE', 'SUSPENDED'):
            self.db.run("UPDATE agents SET status = %s, updated_at = NOW() WHERE id = %s AND is_admin = FALSE",
                        (status, agent_id))

    def reset_password(self, agent_id):
        """Returns the temporary password to show the admin once (to pass on over WhatsApp/phone)."""
        temp = secrets.token_urlsafe(6)
        self.db.run("UPDATE agents SET password_hash = %s, updated_at = NOW() WHERE id = %s AND is_admin = FALSE",
                    (generate_password_hash(temp), agent_id))
        return temp

    # ---- payouts ----
    def payouts(self, status=''):
        sql = """
            SELECT p.*, a.name AS agent_name, a.phone AS agent_phone
            FROM agent_payouts p JOIN agents a ON a.id = p.agent_id
        """
        params = ()
        if status:
            sql += " WHERE p.status = %s"
            params = (status,)
        sql += " ORDER BY (p.status = 'REQUESTED') DESC, p.requested_at DESC LIMIT 200"
        return self.db.all(sql, params)

    def mark_paid(self, payout_id, admin_id, mpesa_ref):
        mpesa_ref = (mpesa_ref or '').strip().upper()
        if len(mpesa_ref) < 6:
            return 'Enter the M-PESA transaction code.'
        with self.db.cursor() as cur:
            cur.execute("SELECT status FROM agent_payouts WHERE id = %s FOR UPDATE", (payout_id,))
            row = cur.fetchone()
            if not row or row['status'] != 'REQUESTED':
                return 'That payout has already been processed.'
            cur.execute(
                "UPDATE agent_payouts SET status='PAID', mpesa_ref=%s, processed_at=NOW(), processed_by=%s WHERE id=%s",
                (mpesa_ref, admin_id, payout_id))
            cur.execute("UPDATE agent_commissions SET status='PAID' WHERE payout_id=%s AND status='REQUESTED'",
                        (payout_id,))
        return None

    def reject(self, payout_id, admin_id, note):
        with self.db.cursor() as cur:
            cur.execute("SELECT status FROM agent_payouts WHERE id = %s FOR UPDATE", (payout_id,))
            row = cur.fetchone()
            if not row or row['status'] != 'REQUESTED':
                return 'That payout has already been processed.'
            cur.execute(
                "UPDATE agent_payouts SET status='REJECTED', note=%s, processed_at=NOW(), processed_by=%s WHERE id=%s",
                ((note or '').strip() or None, admin_id, payout_id))
            # Return the money to the agent's available balance
            cur.execute("UPDATE agent_commissions SET status='AVAILABLE', payout_id=NULL "
                        "WHERE payout_id=%s AND status='REQUESTED'", (payout_id,))
        return None
