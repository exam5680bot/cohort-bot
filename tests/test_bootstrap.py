"""المشرف التلقائي: لما ADMIN_IDS تبقى فاضية، أول واحد يكلّم البوت يبقى مشرف."""
from bot.config import Config
from bot.db import Database
from bot.engine import BotEngine

from .conftest import ADMIN_ID, STUDENT_ID, message, texts

FIRST = 5001
SECOND = 5002


def make_engine(tmp_path, admin_ids=()):
    db = Database(tmp_path / "boot.sqlite3")
    return BotEngine(db, admin_ids=admin_ids, storage_dir=tmp_path / "tmp"), db


def test_first_person_becomes_admin_and_is_told(tmp_path):
    engine, db = make_engine(tmp_path)
    outs = engine.handle(message(FIRST, "/start"))
    text = texts(outs)
    assert "بقيت مشرف" in text
    user = db.get_user(FIRST)
    assert user["role"] == "admin"
    assert bool(user["approved"]) is True
    assert db.get_setting("bootstrap_admin_id") == str(FIRST)


def test_second_person_is_not_admin(tmp_path):
    engine, db = make_engine(tmp_path)
    engine.handle(message(FIRST, "/start"))
    outs = engine.handle(message(SECOND, "/start"))
    assert "بقيت مشرف" not in texts(outs)
    assert db.get_user(SECOND)["role"] == "student"
    assert "كود الدعوة" in texts(outs)


def test_bootstrap_admin_keeps_admin_rights_after_restart(tmp_path):
    engine, db = make_engine(tmp_path)
    engine.handle(message(FIRST, "/start"))
    db.close()

    engine2, db2 = make_engine(tmp_path)
    outs = engine2.handle(message(FIRST, "/newquiz"))
    assert "للمشرفين" not in texts(outs)
    engine2.handle(message(SECOND, "/start"))
    assert db2.get_user(SECOND)["role"] == "student"


def test_configured_admins_disable_bootstrap(tmp_path):
    engine, db = make_engine(tmp_path, admin_ids=(ADMIN_ID,))
    outs = engine.handle(message(FIRST, "/start"))
    assert "بقيت مشرف" not in texts(outs)
    assert db.get_user(FIRST)["role"] == "student"
    assert engine.handle(message(ADMIN_ID, "/start"))
    assert db.get_user(ADMIN_ID)["role"] == "admin"


def test_admin_list_dirty_flag_then_clean(tmp_path):
    engine, _db = make_engine(tmp_path)
    assert engine.all_admin_ids() == ()
    engine.handle(message(FIRST, "/start"))
    assert engine.admin_list_dirty is True
    assert engine.all_admin_ids() == (FIRST,)
    engine.admin_list_dirty = False
    engine.handle(message(SECOND, "/start"))
    assert engine.admin_list_dirty is False


def test_config_allows_empty_admin_ids():
    config = Config.from_env({"BOT_TOKEN": "123:abc", "ADMIN_IDS": ""})
    assert config.admin_ids == ()
    assert config.require_token() == "123:abc"
