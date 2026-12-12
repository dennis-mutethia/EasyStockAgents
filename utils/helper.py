import re
import secrets


class Helper():
    """Stateless helpers."""

    @staticmethod
    def normalize_phone(phone: str) -> str:
        """Kenyan numbers are stored as 07XXXXXXXX / 01XXXXXXXX, same as the EasyStock app."""
        digits = re.sub(r'\D', '', phone or '')
        return '0' + digits[-9:] if len(digits) >= 9 else digits

    @staticmethod
    def is_valid_phone(phone: str) -> bool:
        return bool(re.fullmatch(r'0[17]\d{8}', phone or ''))

    @staticmethod
    def money(value) -> str:
        return "{:,.0f}".format(value or 0)

    @staticmethod
    def clean_code(value: str) -> str:
        return re.sub(r'[^a-z0-9]', '', (value or '').lower())

    @staticmethod
    def code_from_name(name: str) -> str:
        base = Helper.clean_code(name)[:14]
        return base if len(base) >= 4 else (base + secrets.token_hex(3))[:8]
