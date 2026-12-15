
import os
import secrets
import logging

from flask_login import UserMixin
from psycopg2 import errors
from werkzeug.security import check_password_hash, generate_password_hash

from utils.helper import Helper
from utils.waha import WAHA


class Agent(UserMixin):
    def __init__(self, row):
        self.id = row['id']
        self.name = row['name']
        self.phone = row['phone']
        self.email = row['email']
        self.mpesa_phone = row['mpesa_phone'] or row['phone']
        self.referral_code = row['referral_code']
        self.status = row['status']
        self.is_admin = row['is_admin']

    @property
    def is_active(self):
        # Flask-Login: a suspended agent is logged out on their next request
        return self.status != 'SUSPENDED'

    @property
    def is_approved(self):
        return self.status == 'ACTIVE'

    @property
    def initials(self):
        parts = [p for p in self.name.split() if p]
        return ''.join(p[0] for p in parts[:2]).upper() or '?'

    @property
    def first_name(self):
        return self.name.split()[0] if self.name else ''


class Agents:
    COLUMNS = "id, name, phone, email, mpesa_phone, referral_code, status, is_admin"

    def __init__(self, db):
        self.db = db

    # ---- whatsapp notifications ----
    def _send_welcome_message(self, agent):
        """Send onboarding instructions to a newly registered agent."""

        message = (
            f"Hello *{agent.first_name.capitalize()}* 👋\n\n"
            "Welcome to the *EasyStock Sales Agents Team!* 🎉\n\n"

            "*WHAT IS EASYSTOCK?*\n"
            "EasyStock is a simple stock management app for shops, "
            "agrovets, hardware stores, bars and wines & spirits outlets.\n\n"

            "Business owners just record daily opening stock and what they buy(purchases) - EasyStock "
            "monitors their stock levels and sales in real time. "
            "They can track Expenses, Customer debts and daily Profits/Losses "
            "without complicated paperwork or guesswork.\n\n"

            "*HOW TO GET STARTED*\n\n"

            "1️⃣ *Watch the walkthrough video:*\n"
            "https://youtu.be/21iwK5S2hV0\n\n"

            "2️⃣ *Download the EasyStock app:*\n"
            "https://median.co/share/zejpmj#apk\n\n"

            "3️⃣ *Try the demo account:*\n"
            "Phone: 0722000000\n"
            "Password: demo\n\n"

            "Explore the app and understand how business owners "
            "manage their stock, sales and daily operations.\n\n"

            "*YOUR JOB AS AN AGENT*\n\n"

            "Your role is simple:\n"
            "• Introduce EasyStock to shop owners and business operators.\n"
            "• Demonstrate how it helps them manage their businesses.\n"
            "• Help interested business owners sign up using your "
            "personal referral link.\n\n"

            "*HOW YOU EARN*\n\n"

            "You earn commissions when businesses you refer subscribe "
            "to EasyStock.\n\n"
            "💰 Earn an initial commission of *KShs. 500* for every new paying customer.\n"
            "💰 Continue earning commissions of *KShs. 100 monthly* whenever those customers "
            "renew their subscriptions.\n\n"

            f"*YOUR REFERRAL CODE: {agent.referral_code}*\n"
            f"*YOUR REFERRAL LINK:* https://app.easystock.co.ke/r/{agent.referral_code}\n\n"
            "Log in to your agent dashboard to access your personal "
            "referral link, track registrations, monitor commissions "
            "and request payouts.\n"
            "https://agents.easystock.co.ke\n\n"

            "*OUR ADVICE*\n"
            "Start with businesses around you. Visit shops, bars, "
            "agrovets and hardware stores. Show owners how EasyStock "
            "works and explain how it can help them reduce stock "
            "losses and understand their daily profits.\n\n"

            "You don't need to be a technical expert. Just understand "
            "the app, demonstrate its value and help business owners "
            "get started.\n\n"

            "Welcome aboard! Let's grow together. 🚀"
        )

        try:
            WAHA().send_text(f"254{agent.phone[-9:]}", message)

            logging.info(
                "Welcome WhatsApp message sent to agent ID: %s",
                agent.id
            )

        except Exception:
            logging.exception(
                "Failed to send welcome WhatsApp message "
                "to agent ID: %s",
                agent.id
            )

    # ---- lookups ----
    def get_by_id(self, agent_id):
        row = self.db.one(
            f"SELECT {self.COLUMNS} FROM agents WHERE id = %s",
            (agent_id,)
        )
        return Agent(row) if row else None

    def authenticate(self, phone, password):
        row = self.db.one(
            f"""
            SELECT {self.COLUMNS}, password_hash
            FROM agents
            WHERE phone = %s
            """,
            (phone,)
        )

        if row and check_password_hash(row['password_hash'], password):
            return Agent(row)

        return None

    def code_available(self, code, exclude_agent_id=0):
        return self.db.one(
            """
            SELECT 1
            FROM agents
            WHERE referral_code = %s AND id <> %s
            """,
            (code, exclude_agent_id)
        ) is None

    def unique_code(self, name):
        code = Helper.code_from_name(name)

        while not self.code_available(code):
            code = (code[:14] + secrets.token_hex(2))[:20]

        return code

    # ---- create / update ----
    def register(self, name, phone, password, email=None, status='ACTIVE'):
        """
        Returns (agent, error).

        Self-registered agents start PENDING unless
        AUTO_APPROVE_AGENTS is on.
        """

        phone = Helper.normalize_phone(phone)
        name = (name or '').strip().title()

        if len(name) < 3:
            return None, 'Please enter your full name.'

        if not Helper.is_valid_phone(phone):
            return None, 'Enter a valid Kenyan phone number, e.g. 0712345678.'

        if len(password or '') < 6:
            return None, 'Password must be at least 6 characters.'

        if status is None:
            auto = os.getenv(
                'AUTO_APPROVE_AGENTS', 'False'
            ).lower() in ('true', '1', 't')

            status = 'ACTIVE' if auto else 'PENDING'

        try:
            row = self.db.run(
                """
                INSERT INTO agents
                    (name, phone, email, mpesa_phone, password_hash,
                     referral_code, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    name,
                    phone,
                    (email or '').strip() or None,
                    phone,
                    generate_password_hash(password),
                    self.unique_code(name),
                    status
                )
            )

        except errors.UniqueViolation:
            return None, (
                'An agent with that phone number already exists. '
                'Please log in.'
            )

        agent = self.get_by_id(row['id'])

        # Send onboarding instructions after successful registration.
        # WhatsApp failure must not affect account creation.
        if agent:
            self._send_welcome_message(agent)

        return agent, None

    def update_profile(self, agent_id, name, email, mpesa_phone):
        mpesa_phone = Helper.normalize_phone(mpesa_phone)

        if not Helper.is_valid_phone(mpesa_phone):
            return 'Enter a valid M-PESA number, e.g. 0712345678.'

        self.db.run(
            """
            UPDATE agents
            SET name=%s, email=%s, mpesa_phone=%s, updated_at=NOW()
            WHERE id=%s
            """,
            (
                name.strip().title(),
                (email or '').strip() or None,
                mpesa_phone,
                agent_id
            )
        )

        return None

    def update_code(self, agent_id, code):
        """
        A code can only change before the agent has referred anyone,
        so shared links never break.
        """

        code = Helper.clean_code(code)

        if not 4 <= len(code) <= 20:
            return 'Referral code must be 4-20 letters or numbers.'

        if not self.code_available(code, agent_id):
            return 'That code is already taken. Try another.'

        if self.db.one(
            """
            SELECT 1
            FROM agent_referrals
            WHERE agent_id = %s
            LIMIT 1
            """,
            (agent_id,)
        ):
            return (
                'Your code can no longer be changed because '
                'you already have referrals.'
            )

        self.db.run(
            """
            UPDATE agents
            SET referral_code=%s, updated_at=NOW()
            WHERE id=%s
            """,
            (code, agent_id)
        )

        return None

    def change_password(self, agent_id, current, new):
        row = self.db.one(
            "SELECT password_hash FROM agents WHERE id = %s",
            (agent_id,)
        )

        if not row or not check_password_hash(row['password_hash'], current):
            return 'Your current password is incorrect.'

        if len(new or '') < 6:
            return 'New password must be at least 6 characters.'

        self.db.run(
            """
            UPDATE agents
            SET password_hash=%s, updated_at=NOW()
            WHERE id=%s
            """,
            (generate_password_hash(new), agent_id)
        )

        return None
