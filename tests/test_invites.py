import re

from bot.invites import ALPHABET, generate_code, normalize_code
from bot.permissions import ADMIN_ONLY_MESSAGE

from .conftest import ADMIN_ID, STUDENT_ID, message, texts


def test_generated_code_shape():
    code = generate_code()
    assert len(code) == 6
    assert all(ch in ALPHABET for ch in code)
    assert "0" not in ALPHABET and "O" not in ALPHABET


def test_generated_code_avoids_taken_codes():
    taken = {"AAAAAA", "BBBBBB"}
    code = generate_code(exists=lambda c: c in taken)
    assert code not in taken


def test_normalize_code_cleans_input():
    assert normalize_code(" a7k2-qp ") == "A7K2QP"


def codes_in(text: str) -> list[str]:
    return re.findall(r"<code>([A-Z0-9]{6})</code>", text)


def test_admin_generates_codes_and_student_redeems_one(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(message(ADMIN_ID, "/invite 2"))
    codes = codes_in(texts(outs))
    assert len(codes) == 2

    engine.handle(message(STUDENT_ID, "/start"))
    welcome = engine.handle(message(STUDENT_ID, codes[0].lower()))
    assert "تم تفعيل حسابك" in texts(welcome)
    assert engine.db.get_user(STUDENT_ID)["approved"] == 1

    # نفس الكود ما ينفعش تاني
    engine.handle(message(2001, "/start"))
    second = engine.handle(message(2001, codes[0]))
    assert "مستخدم قبل كده" in texts(second)


def test_revoked_code_is_refused(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    codes = codes_in(texts(engine.handle(message(ADMIN_ID, "/invite"))))
    engine.handle(message(ADMIN_ID, f"/revoke {codes[0]}"))
    engine.handle(message(STUDENT_ID, "/start"))
    outs = engine.handle(message(STUDENT_ID, codes[0]))
    assert "ملغي" in texts(outs)


def test_wrong_code_is_refused(engine):
    engine.handle(message(STUDENT_ID, "/start"))
    outs = engine.handle(message(STUDENT_ID, "ZZZZZZ"))
    assert "مش موجود" in texts(outs)
    assert engine.db.get_user(STUDENT_ID)["approved"] == 0


def test_open_join_switch_lets_everyone_in(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    outs = engine.handle(message(STUDENT_ID, "/start"))
    assert "أهلاً" in texts(outs)
    assert engine.db.get_user(STUDENT_ID)["approved"] == 1


def test_student_cannot_generate_codes(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    outs = engine.handle(message(STUDENT_ID, "/invite 5"))
    assert ADMIN_ONLY_MESSAGE in texts(outs)
    assert engine.db.list_invites() == []
