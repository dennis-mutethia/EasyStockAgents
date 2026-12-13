import os
import secrets

from flask_login import UserMixin
from psycopg2 import errors
from werkzeug.security import check_password_hash, generate_password_hash

from utils.helper import Helper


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
    def is_active(self):  # Flask-Login: a suspended agent is logged out on their next request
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


class Agents():
    COLUMNS = "id, name, phone, email, mpesa_phone, referral_code, status, is_admin"

    def __init__(self, db):
        self.db = db

    # ---- lookups ----
    def get_by_id(self, agent_id):
        row = self.db.one(f"SELECT {self.COLUMNS} FROM agents WHERE id = %s", (agent_id,))
        return Agent(row) if row else None

    def authenticate(self, phone, password):
        row = self.db.one(f"SELECT {self.COLUMNS}, password_hash FROM agents WHERE phone = %s", (phone,))
        if row and check_password_hash(row['password_hash'], password):
            return Agent(row)
        return None

    def code_available(self, code, exclude_agent_id=0):
        return self.db.one("SELECT 1 FROM agents WHERE referral_code = %s AND id <> %s",
                           (code, exclude_agent_id)) is None

    def unique_code(self, name):
        code = Helper.code_from_name(name)
        while not self.code_available(code):
            code = (code[:14] + secrets.token_hex(2))[:20]
        return code

    # ---- create / update ----
    def register(self, name, phone, password, email=None, status='ACTIVE'):
        """Returns (agent, error). Self-registered agents start PENDING unless AUTO_APPROVE_AGENTS is on."""
        phone = Helper.normalize_phone(phone)
        name = (name or '').strip().title()
        if len(name) < 3:
            return None, 'Please enter your full name.'
        if not Helper.is_valid_phone(phone):
            return None, 'Enter a valid Kenyan phone number, e.g. 0712345678.'
        if len(password or '') < 6:
            return None, 'Password must be at least 6 characters.'
        if status is None:
            auto = os.getenv('AUTO_APPROVE_AGENTS', 'False').lower() in ('true', '1', 't')
            status = 'ACTIVE' if auto else 'PENDING'

        try:
            row = self.db.run(
                f"""
                INSERT INTO agents (name, phone, email, mpesa_phone, password_hash, referral_code, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (name, phone, (email or '').strip() or None, phone,
                 generate_password_hash(password), self.unique_code(name), status))
        except errors.UniqueViolation:
            return None, 'An agent with that phone number already exists. Please log in.'
        return self.get_by_id(row['id']), None

    def update_profile(self, agent_id, name, email, mpesa_phone):
        mpesa_phone = Helper.normalize_phone(mpesa_phone)
        if not Helper.is_valid_phone(mpesa_phone):
            return 'Enter a valid M-PESA number, e.g. 0712345678.'
        self.db.run("UPDATE agents SET name=%s, email=%s, mpesa_phone=%s, updated_at=NOW() WHERE id=%s",
                    (name.strip().title(), (email or '').strip() or None, mpesa_phone, agent_id))
        return None

    def update_code(self, agent_id, code):
        """A code can only change before the agent has referred anyone, so shared links never break."""
        code = Helper.clean_code(code)
        if not 4 <= len(code) <= 20:
            return 'Referral code must be 4-20 letters or numbers.'
        if not self.code_available(code, agent_id):
            return 'That code is already taken. Try another.'
        if self.db.one("SELECT 1 FROM agent_referrals WHERE agent_id = %s LIMIT 1", (agent_id,)):
            return 'Your code can no longer be changed because you already have referrals.'
        self.db.run("UPDATE agents SET referral_code=%s, updated_at=NOW() WHERE id=%s", (code, agent_id))
        return None

    def change_password(self, agent_id, current, new):
        row = self.db.one("SELECT password_hash FROM agents WHERE id = %s", (agent_id,))
        if not row or not check_password_hash(row['password_hash'], current):
            return 'Your current password is incorrect.'
        if len(new or '') < 6:
            return 'New password must be at least 6 characters.'
        self.db.run("UPDATE agents SET password_hash=%s, updated_at=NOW() WHERE id=%s",
                    (generate_password_hash(new), agent_id))
        return None
