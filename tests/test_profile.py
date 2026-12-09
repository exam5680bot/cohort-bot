"""كوبي البروفايل: الحدود، ومطابقته للدوك، وأمر /setprofile."""
from pathlib import Path

from bot import profile

from .conftest import ADMIN_ID, STUDENT_ID, message, texts

DOCS = Path(__file__).resolve().parent.parent / "docs" / "BOT_PROFILE.md"


def test_profile_copy_fits_telegram_limits():
    assert profile.check_limits() == []
    assert profile.tg_len(profile.NAME) <= 64
    assert profile.tg_len(profile.SHORT_DESCRIPTION) <= 120
    assert profile.tg_len(profile.DESCRIPTION) <= 512


def test_profile_copy_matches_the_doc():
    doc = DOCS.read_text(encoding="utf-8")
    assert profile.NAME in doc
    assert profile.SHORT_DESCRIPTION in doc
    for line in profile.DESCRIPTION.splitlines():
        if line.strip():
            assert line in doc, line


def test_commands_match_the_doc():
    doc = DOCS.read_text(encoding="utf-8")
    for command, description in profile.STUDENT_COMMANDS:
        assert f"{command} - {description}" in doc
    for command, description in profile.ADMIN_EXTRA_COMMANDS:
        if command == "setprofile":
            continue  # أمر داخلي مش في كوبي BotFather
        assert f"{command} - {description}" in doc


def test_setprofile_returns_an_effect(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(message(ADMIN_ID, "/setprofile"))
    assert outs[0].effect == "set_profile"
    assert "بظبط بروفايل البوت" in outs[0].text


def test_setprofile_is_admin_only(engine):
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    outs = engine.handle(message(STUDENT_ID, "/setprofile"))
    assert "للمشرفين" in texts(outs)
    assert all(out.effect == "" for out in outs)
