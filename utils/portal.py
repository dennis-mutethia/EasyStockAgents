
import os
import logging

from datetime import date

from utils.helper import Helper
from utils.waha import WAHA


class Portal:
    """Read/write operations for a logged-in agent's own data."""

    def __init__(self, db):
        self.db = db

    # ---- whatsapp notifications ----
    def _notify_admin_payout(self, payout_id, agent, amount):
        """Notify admin through WhatsApp when an agent requests a payout."""

        phone = os.getenv('ADMIN_WHATSAPP_PHONE')

        if not phone:
            logging.warning(
                "Payout WhatsApp notification skipped: "
                "ADMIN_WHATSAPP_PHONE is not configured."
            )
            return

        message = (
            "🔔 *NEW EASYStock PAYOUT REQUEST*\n\n"
            f"*Payout Reference:* #{payout_id}\n"
            f"*Agent:* {agent.name}\n"
            f"*M-PESA Number:* {agent.mpesa_phone}\n"
            f"*Amount:* KSh {Helper.money(amount)}\n"
            "*Status:* Pending Approval\n\n"
            "Please log in to EasyStock Admin to review and process this payout."
        )

        try:
            WAHA().send_text(phone, message)

            logging.info(
                "Payout WhatsApp notification sent. Payout ID: %s",
                payout_id
            )

        except Exception:
            logging.exception(
                "Failed to send payout WhatsApp notification. "
                "Payout ID: %s",
                payout_id
            )

    # ---- settings ----
    def settings(self):
        rows = self.db.all("SELECT key, value FROM agent_settings")
        s = {r['key']: r['value'] for r in rows}

        return {
            'initial_commission': float(s.get('initial_commission', 300)),
            'renewal_commission': float(s.get('renewal_commission', 100)),
            'renewal_months': int(s.get('renewal_months', 12)),
            'min_payout': float(s.get('min_payout', 1000)),
        }

    # ---- headline numbers ----
    def summary(self, agent_id):
        return self.db.one(
            """
            SELECT
              (SELECT COUNT(*) FROM agent_referrals
                 WHERE agent_id = %(a)s) AS total_referrals,

              (SELECT COUNT(DISTINCT company_id) FROM agent_commissions
                 WHERE agent_id = %(a)s
                   AND type = 'INITIAL'
                   AND status <> 'CANCELLED') AS paying_customers,

              COALESCE(SUM(amount) FILTER (
                  WHERE status <> 'CANCELLED'), 0) AS total_earned,

              COALESCE(SUM(amount) FILTER (
                  WHERE status = 'AVAILABLE'), 0) AS available,

              COALESCE(SUM(amount) FILTER (
                  WHERE status = 'REQUESTED'), 0) AS pending_approval,

              COALESCE(SUM(amount) FILTER (
                  WHERE status = 'PAID'), 0) AS paid,

              COALESCE(SUM(amount) FILTER (
                  WHERE type = 'INITIAL'
                    AND status <> 'CANCELLED'), 0) AS initial_total,

              COALESCE(SUM(amount) FILTER (
                  WHERE type = 'RENEWAL'
                    AND status <> 'CANCELLED'), 0) AS renewal_total

            FROM agent_commissions
            WHERE agent_id = %(a)s
            """,
            {'a': agent_id}
        )

    # ---- referrals ----
    def referrals(self, agent_id, limit=None):
        sql = """
            SELECT c.name AS business, r.created_at, p.name AS package,
              COALESCE(l.expires_at < NOW(), FALSE) AS is_expired,

              (SELECT COUNT(*) FROM subscription_payments sp
                 WHERE sp.company_id = r.company_id
                   AND sp.amount > 0) AS payments,

              COALESCE((SELECT SUM(ac.amount) FROM agent_commissions ac
                 WHERE ac.company_id = r.company_id
                   AND ac.agent_id = r.agent_id
                   AND ac.status <> 'CANCELLED'), 0) AS earned

            FROM agent_referrals r
            JOIN companies c ON c.id = r.company_id
            LEFT JOIN licenses l ON l.id = c.license_id
            LEFT JOIN packages p ON p.id = l.package_id

            WHERE r.agent_id = %s
            ORDER BY r.created_at DESC
        """

        params = [agent_id]

        if limit:
            sql += " LIMIT %s"
            params.append(limit)

        rows = self.db.all(sql, tuple(params))

        for row in rows:
            if row['payments'] > 0:
                row['status'] = 'PAID'
            elif row['is_expired']:
                row['status'] = 'EXPIRED'
            else:
                row['status'] = 'TRIAL'

        return rows

    # ---- earnings ----
    def monthly_trend(self, agent_id, months=6):
        rows = self.db.all(
            """
            SELECT date_trunc('month', created_at)::date AS month,
                   SUM(amount) AS total

            FROM agent_commissions

            WHERE agent_id = %s
              AND status <> 'CANCELLED'
              AND created_at >= date_trunc('month', NOW())
                  - make_interval(months => %s)

            GROUP BY 1
            """,
            (agent_id, months - 1)
        )

        totals = {r['month']: r['total'] for r in rows}

        today = date.today()
        labels, values = [], []

        for i in range(months - 1, -1, -1):
            y, m = today.year, today.month - i

            while m < 1:
                m += 12
                y -= 1

            d = date(y, m, 1)

            labels.append(d.strftime('%b'))
            values.append(round(float(totals.get(d, 0))))

        return labels, values

    def commissions(self, agent_id, limit=100):
        return self.db.all(
            """
            SELECT ac.created_at, ac.type, ac.amount, ac.status,
                   c.name AS business

            FROM agent_commissions ac
            LEFT JOIN companies c ON c.id = ac.company_id

            WHERE ac.agent_id = %s
              AND ac.status <> 'CANCELLED'

            ORDER BY ac.created_at DESC
            LIMIT %s
            """,
            (agent_id, limit)
        )

    # ---- payouts ----
    def payouts(self, agent_id):
        return self.db.all(
            """
            SELECT *
            FROM agent_payouts
            WHERE agent_id = %s
            ORDER BY requested_at DESC
            """,
            (agent_id,)
        )

    def request_payout(self, agent):
        """Locks every AVAILABLE commission for the agent, attaches them to one payout.
        Returns (amount, error)."""

        min_payout = self.settings()['min_payout']
        payout_id = None

        with self.db.cursor() as cur:
            cur.execute(
                """
                SELECT id, amount
                FROM agent_commissions
                WHERE agent_id = %s
                  AND status = 'AVAILABLE'
                FOR UPDATE
                """,
                (agent.id,)
            )

            rows = cur.fetchall()
            total = sum(r['amount'] for r in rows)

            if total < min_payout:
                return 0, (
                    f"You need at least KSh {Helper.money(min_payout)} "
                    "available to request a payout."
                )

            cur.execute(
                """
                INSERT INTO agent_payouts
                    (agent_id, amount, mpesa_phone)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (agent.id, total, agent.mpesa_phone)
            )

            payout_id = cur.fetchone()['id']

            cur.execute(
                """
                UPDATE agent_commissions
                SET status = 'REQUESTED',
                    payout_id = %s
                WHERE id = ANY(%s)
                """,
                (payout_id, [r['id'] for r in rows])
            )

        # Notify admin only after the payout transaction succeeds.
        # WhatsApp failure must not affect the payout.
        self._notify_admin_payout(payout_id, agent, total)

        return total, None

    # ---- leaderboard ----
    def leaderboard(self, period='month', limit=10):
        where = (
            "AND ac.created_at >= date_trunc('month', NOW())"
            if period == 'month' else ""
        )

        return self.db.all(
            f"""
            SELECT a.id, a.name,

                   COUNT(*) FILTER (
                       WHERE ac.type = 'INITIAL'
                   ) AS new_customers,

                   SUM(ac.amount) AS earnings

            FROM agent_commissions ac
            JOIN agents a ON a.id = ac.agent_id

            WHERE ac.status <> 'CANCELLED'
              AND a.status = 'ACTIVE'
              AND a.is_admin = FALSE
              {where}

            GROUP BY a.id, a.name

            HAVING COUNT(*) FILTER (
                WHERE ac.type = 'INITIAL'
            ) > 0

            ORDER BY new_customers DESC, earnings DESC
            LIMIT %s
            """,
            (limit,)
        )

    def rank_of(self, agent_id, period='month'):
        for i, row in enumerate(
            self.leaderboard(period, limit=1000),
            start=1
        ):
            if row['id'] == agent_id:
                return i

        return None
