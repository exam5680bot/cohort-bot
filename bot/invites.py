"""توليد أكواد الدعوة."""
from __future__ import annotations

import secrets

# من غير حروف/أرقام بتتلخبط: 0/O و 1/I/L
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
DEFAULT_LENGTH = 6


def generate_code(length: int = DEFAULT_LENGTH, exists=None) -> str:
    """كود عشوائي آمن، وبيتأكد إنه مش مستخدم قبل كده."""
    if length < 4:
        raise ValueError("طول الكود لازم 4 على الأقل")
    for _ in range(200):
        code = "".join(secrets.choice(ALPHABET) for _ in range(length))
        if exists is None or not exists(code):
            return code
    raise RuntimeError("مش قادر أولّد كود جديد مش مستخدم، جرّب تاني.")


def normalize_code(raw: str) -> str:
    """ينضّف اللي المستخدم كتبه: مسافات، حروف صغيرة، شرطات."""
    return "".join(ch for ch in raw.strip().upper() if ch.isalnum())
