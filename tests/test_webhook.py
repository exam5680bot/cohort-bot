"""اختبارات وضع السيرفر: webhook + قاعدة بيانات بعيدة + جلسات بتفضل بين الطلبات."""
from __future__ import annotations

import json
import sqlite3

import pytest

from bot import backup as backup_mod
from bot.db import Database
from bot.dbconn import Cursor, TursoConn, _decode, _encode
from bot.engine import BotEngine, Doc

from .conftest import ADMIN_ID, STUDENT_ID, click, message, texts

WEBHOOK_SECRET = "s3cret-token-value"


# ------------------------------------------------------------------ helpers
class FakeTurso:
    """بيقلّد رد Turso من غير شبكة، ويسجّل الجمل اللي اتبعتت."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.responses: list[dict] = []

    def __call__(self, payload: dict) -> dict:
        self.calls.append(payload)
        if self.responses:
            return self.responses.pop(0)
        return {"results": [{"type": "ok", "response": {"type": "execute", "result": {
            "cols": [], "rows": [], "affected_row_count": 0, "last_insert_rowid": None}}}]}


def _execute_result(rows: list[list[dict]], columns: list[str], lastrowid=None) -> dict:
    return {"results": [{"type": "ok", "response": {"type": "execute", "result": {
        "cols": [{"name": name, "decltype": None} for name in columns],
        "rows": rows,
        "affected_row_count": len(rows),
        "last_insert_rowid": lastrowid,
    }}}]}


# ------------------------------------------------------------------ dbconn
def test_value_encoding_round_trip():
    assert _encode(None) == {"type": "null"}
    assert _encode(True) == {"type": "integer", "value": "1"}
    assert _encode(7) == {"type": "integer", "value": "7"}
    assert _encode(1.5) == {"type": "float", "value": 1.5}
    assert _encode("نص") == {"type": "text", "value": "نص"}
    assert _decode({"type": "integer", "value": "42"}) == 42
    assert _decode({"type": "float", "value": "2.5"}) == 2.5
    assert _decode({"type": "null"}) is None
    assert _decode({"type": "text", "value": "x"}) == "x"


def test_turso_execute_sends_sql_and_params(monkeypatch):
    fake = FakeTurso()
    fake.responses.append(
        _execute_result([[{"type": "integer", "value": "1"}, {"type": "text", "value": "Ahmed"}]],
                        ["user_id", "display_name"], lastrowid="1")
    )
    conn = TursoConn("libsql://example.turso.io", "token")
    monkeypatch.setattr(conn, "_post", fake)
    cursor = conn.execute("SELECT * FROM users WHERE user_id=?", (1,))
    stmt = fake.calls[0]["requests"][0]["stmt"]
    assert stmt["sql"] == "SELECT * FROM users WHERE user_id=?"
    assert stmt["args"] == [{"type": "integer", "value": "1"}]
    assert cursor.fetchone() == {"user_id": 1, "display_name": "Ahmed"}
    assert cursor.lastrowid == 1


def test_turso_url_is_https(monkeypatch):
    conn = TursoConn("libsql://cohort.turso.io", "t")
    assert conn.url == "https://cohort.turso.io/v2/pipeline"


# --------------------------------------------------------- sessions survive
def test_session_survives_between_requests(tmp_path):
    """نفس قاعدة البيانات، محركين مختلفين: زي طلبين على السيرفر."""
    db_path = tmp_path / "s.sqlite3"
    db = Database(db_path)
    engine = BotEngine(db, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp")
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(click(ADMIN_ID, "quiz:new"))
    assert "ابعت" in texts(outs) or "اختبار" in texts(outs)
    assert db.get_session(ADMIN_ID) is not None

    # محرك جديد تماماً (عملية تانية) على نفس قاعدة البيانات
    db2 = Database(db_path)
    engine2 = BotEngine(db2, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp2")
    outs2 = engine2.handle(message(ADMIN_ID, "مش فاهم"))
    # المحرك الجديد لسه فاكر إننا في نص إنشاء الاختبار، فحاول يقراها كاختبار
    assert "الصيغة" in texts(outs2)
    assert db2.get_session(ADMIN_ID) is not None
    db.close()
    db2.close()


def test_session_document_survives(tmp_path):
    """ملف مرفوع في خطوة، والمشرف بيكمّل في خطوة تانية."""
    db_path = tmp_path / "d.sqlite3"
    db = Database(db_path)
    engine = BotEngine(db, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp")
    engine.handle(message(ADMIN_ID, "/start"))
    doc = Doc(file_id="f1", file_name="ملف.pdf", mime_type="application/pdf", size=10)
    engine.handle(message(ADMIN_ID, "", document=doc))

    db2 = Database(db_path)
    engine2 = BotEngine(db2, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp2")
    session = db2.get_session(ADMIN_ID)
    assert session is not None and session["name"] == "file_subject"
    assert session["data"]["doc"]["__doc__"]["file_id"] == "f1"
    outs = engine2.handle(click(ADMIN_ID, "menu:main"))
    assert outs  # المحرك كمّل من غير أي خطأ
    db.close()
    db2.close()


def test_session_cleared_after_cancel(tmp_path):
    db = Database(tmp_path / "c.sqlite3")
    engine = BotEngine(db, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp")
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(click(ADMIN_ID, "quiz:new"))
    assert db.get_session(ADMIN_ID) is not None
    engine.handle(message(ADMIN_ID, "/cancel"))
    assert db.get_session(ADMIN_ID) is None
    db.close()


# ------------------------------------------------------------ dump/restore
def test_dump_and_apply_round_trip(tmp_path):
    db = Database(tmp_path / "a.sqlite3")
    engine = BotEngine(db, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp")
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(STUDENT_ID, "/start"))
    text = backup_mod.dump_text_from_db(db)
    info = backup_mod.inspect_dump(text)
    assert info.students == 1  # الطالب مسجّل بس لسه مش متفعّل
    assert info.quizzes == 0

    fresh = Database(tmp_path / "b.sqlite3")
    backup_mod.apply_dump(fresh, text, tmp_path / "tmp2", 1000.0)
    assert fresh.counts() == db.counts()
    assert fresh.get_user(ADMIN_ID)["role"] == "admin"
    db.close()
    fresh.close()


def test_dump_rejects_other_json(tmp_path):
    with pytest.raises(backup_mod.BackupError):
        backup_mod.inspect_dump('{"format": "something-else", "tables": {}}')
    with pytest.raises(backup_mod.BackupError):
        backup_mod.inspect_dump("not json")


def test_restore_from_forwarded_json_dump(tmp_path):
    """استرجاع نسخة JSON (اللي بيبعتها البوت على السيرفر) عن طريق توجيه الملف للبوت."""
    db = Database(tmp_path / "src.sqlite3")
    engine = BotEngine(db, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp")
    engine.handle(message(ADMIN_ID, "/start"))
    payload = backup_mod.dump_text_from_db(db)

    fresh = Database(tmp_path / "dst.sqlite3")
    engine2 = BotEngine(fresh, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp2")
    engine2.handle(message(ADMIN_ID, "/start"))
    outs = engine2.handle(
        message(ADMIN_ID, "", document=Doc(file_id="d1", file_name="backup.json", text=payload))
    )
    assert "استرجاع نسخة احتياطية" in texts(outs)
    outs = engine2.handle(click(ADMIN_ID, "restore:yes"))
    assert "تم الاسترجاع" in texts(outs)
    assert fresh.counts()["students"] == db.counts()["students"]
    db.close()
    fresh.close()


def test_remote_mode_backup_is_json(tmp_path, monkeypatch):
    """في وضع Turso النسخة بتبقى JSON محمولة، مش ملف sqlite."""
    db = Database(tmp_path / "r.sqlite3")
    engine = BotEngine(db, admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "tmp")
    engine.handle(message(ADMIN_ID, "/start"))
    db.remote = True  # بنقلّد وضع Turso من غير شبكة
    path = engine._make_backup("manual")
    assert path is not None and path.suffix == ".json"
    info = backup_mod.inspect_dump(path.read_text(encoding="utf-8"))
    assert info.size > 0
    db.close()


# ---------------------------------------------------------------- webhook
def test_webhook_rejects_wrong_secret(monkeypatch, tmp_path):
    import api.index as webhook_module

    monkeypatch.setenv("BOT_TOKEN", "123:abc")
    monkeypatch.setenv("WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "w.sqlite3"))
    webhook_module._state.clear()

    from fastapi.testclient import TestClient

    with TestClient(webhook_module.app) as client:
        assert client.post("/api/webhook", json={"update_id": 1}).status_code == 401
        assert (
            client.post(
                "/api/webhook",
                json={"update_id": 1},
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            ).status_code
            == 401
        )
        assert client.get("/api/health").text == "ok"
        # المفتاح الصح: التحديث بيتقبل (الرد 200 حتى لو الإرسال لتيليجرام فشل)
        ok = client.post(
            "/api/webhook",
            json={
                "update_id": 2,
                "message": {
                    "message_id": 1,
                    "date": 1700000000,
                    "chat": {"id": 1, "type": "private"},
                    "from": {"id": 1, "is_bot": False, "first_name": "T"},
                    "text": "/start",
                },
            },
            headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
        )
        assert ok.status_code == 200


def test_cron_backup_requires_secret(monkeypatch, tmp_path):
    import api.index as webhook_module

    monkeypatch.setenv("BOT_TOKEN", "123:abc")
    monkeypatch.setenv("CRON_SECRET", "cron-secret")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "c.sqlite3"))
    webhook_module._state.clear()

    from fastapi.testclient import TestClient

    with TestClient(webhook_module.app) as client:
        assert client.get("/api/cron/backup").status_code == 401
        assert (
            client.get(
                "/api/cron/backup", headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 401
        )
