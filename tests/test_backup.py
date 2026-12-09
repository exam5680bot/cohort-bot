import sqlite3
from pathlib import Path

import pytest

from bot import backup as backup_mod
from bot.db import Database
from bot.engine import BotEngine, Doc

from .conftest import ADMIN_ID, STUDENT_ID, click, message, texts

QUIZ = """#title: اختبار النسخ
1) سؤال؟
- أ
* ب
2) [مقالي] [2] اشرح
> نموذج
"""


def seed(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/newquiz"))
    engine.handle(message(ADMIN_ID, QUIZ))
    engine.handle(click(ADMIN_ID, "quiz:pub:1"))
    engine.handle(click(STUDENT_ID, "q:start:1"))
    engine.handle(click(STUDENT_ID, "q:opt:1:0:1"))
    engine.handle(message(STUDENT_ID, "إجابتي المقالية"))
    engine.handle(message(ADMIN_ID, "", document=Doc(file_id="F1", file_name="lec.pdf")))
    engine.handle(click(ADMIN_ID, "files:newsubj"))
    engine.handle(message(ADMIN_ID, "مادة"))
    engine.handle(message(ADMIN_ID, "محاضرة 1"))
    return engine


def test_snapshot_is_a_valid_backup(engine, tmp_path):
    seed(engine)
    path = engine.db.snapshot(tmp_path / "b.sqlite3")
    info = backup_mod.inspect_backup(path)
    assert info.students == 1
    assert info.quizzes == 1
    assert info.submissions == 1
    assert info.files == 1
    assert "الطلاب" in info.summary_ar()


def test_inspect_rejects_missing_file(tmp_path):
    with pytest.raises(backup_mod.BackupError):
        backup_mod.inspect_backup(tmp_path / "nope.sqlite3")


def test_inspect_rejects_empty_file(tmp_path):
    path = tmp_path / "empty.sqlite3"
    path.write_bytes(b"")
    with pytest.raises(backup_mod.BackupError):
        backup_mod.inspect_backup(path)


def test_inspect_rejects_plain_text(tmp_path):
    path = tmp_path / "notes.sqlite3"
    path.write_text("ده ملف نص عادي مش قاعدة بيانات", encoding="utf-8")
    with pytest.raises(backup_mod.BackupError) as exc:
        backup_mod.inspect_backup(path)
    assert "SQLite" in str(exc.value)


def test_inspect_rejects_sqlite_without_bot_tables(tmp_path):
    path = tmp_path / "other.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE something(x INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(backup_mod.BackupError) as exc:
        backup_mod.inspect_backup(path)
    assert "ناقص" in str(exc.value)


def test_inspect_rejects_truncated_file(tmp_path, engine):
    seed(engine)
    good = engine.db.snapshot(tmp_path / "good.sqlite3")
    broken = tmp_path / "broken.sqlite3"
    data = good.read_bytes()
    broken.write_bytes(data[: 2048])
    with pytest.raises(backup_mod.BackupError):
        backup_mod.inspect_backup(broken)


def test_manual_backup_sends_a_document(engine):
    seed(engine)
    outs = engine.handle(message(ADMIN_ID, "/backup"))
    doc = outs[0].document
    assert doc is not None and doc.kind == "path"
    assert Path(doc.value).exists()
    assert "نسخة احتياطية" in outs[0].text
    assert "الطلاب: 1" in outs[0].text


def test_auto_backup_skips_identical_copies(engine):
    seed(engine)
    first = engine.auto_backup()
    assert len(first) == 1 and first[0].document is not None
    assert engine.auto_backup() == []
    engine.db.upsert_user(9999, "", "طالب جديد")
    assert len(engine.auto_backup()) == 1


def test_closing_a_quiz_sends_a_backup(engine):
    seed(engine)
    outs = engine.handle(click(ADMIN_ID, "quiz:close:1"))
    documents = [out.document for out in outs if out.document is not None]
    assert documents, "لازم تتبعت نسخة بعد قفل الاختبار"
    assert "close" in Path(documents[0].value).name


def test_rotation_keeps_only_the_last_few(db, clock, tmp_path):
    engine = BotEngine(
        db, admin_ids=(ADMIN_ID,), clock=clock, storage_dir=tmp_path / "tmp", backup_keep=2
    )
    engine.handle(message(ADMIN_ID, "/start"))
    for _ in range(4):
        clock.advance(60)
        engine.handle(message(ADMIN_ID, "/backup"))
    files = sorted((tmp_path / "tmp").glob("backup-*.sqlite3"))
    assert len(files) == 2


def test_restore_requires_confirmation_and_returns_counts(engine, tmp_path):
    seed(engine)
    backup_path = tmp_path / "safe-copy.sqlite3"
    engine.db.snapshot(backup_path)

    fresh = BotEngine(
        Database(tmp_path / "fresh.sqlite3"),
        admin_ids=(ADMIN_ID,),
        storage_dir=tmp_path / "fresh-tmp",
    )
    fresh.handle(message(ADMIN_ID, "/start"))
    assert fresh.db.counts()["students"] == 0

    outs = fresh.handle(
        message(ADMIN_ID, "", document=Doc(file_id="d1", file_name="backup-x.sqlite3", local_path=str(backup_path)))
    )
    assert "استرجاع نسخة احتياطية" in texts(outs)
    assert fresh.db.counts()["students"] == 0

    outs = fresh.handle(click(ADMIN_ID, "restore:yes"))
    text = texts(outs)
    assert "تم الاسترجاع" in text
    assert "الطلاب: <b>1</b>" in text
    assert "التسليمات: <b>1</b>" in text
    counts = fresh.db.counts()
    assert counts == {"students": 1, "quizzes": 1, "submissions": 1, "files": 1, "invites": 0}
    assert list((tmp_path / "fresh-tmp").glob("pre-restore-*.sqlite3"))


def test_restore_cancel_changes_nothing(engine, tmp_path):
    seed(engine)
    backup_path = tmp_path / "safe.sqlite3"
    engine.db.snapshot(backup_path)
    fresh = BotEngine(Database(tmp_path / "fresh2.sqlite3"), admin_ids=(ADMIN_ID,), storage_dir=tmp_path / "t2")
    fresh.handle(message(ADMIN_ID, "/start"))
    fresh.handle(
        message(ADMIN_ID, "", document=Doc(file_id="d", file_name="b.sqlite3", local_path=str(backup_path)))
    )
    outs = fresh.handle(click(ADMIN_ID, "restore:no"))
    assert "إلغاء" in texts(outs)
    assert fresh.db.counts()["students"] == 0


def test_restore_refuses_a_non_backup_file(engine, tmp_path):
    bogus = tmp_path / "notes.sqlite3"
    bogus.write_text("مش قاعدة بيانات", encoding="utf-8")
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(
        message(ADMIN_ID, "", document=Doc(file_id="d", file_name="notes.sqlite3", local_path=str(bogus)))
    )
    assert "مش هسترجع" in texts(outs)
    assert engine.sessions.get(ADMIN_ID) is None


def test_restore_refuses_when_download_failed(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(
        message(ADMIN_ID, "", document=Doc(file_id="d", file_name="b.sqlite3", local_path=None))
    )
    assert "مش قادر أنزّل" in texts(outs)


def test_student_cannot_restore(engine, tmp_path):
    seed(engine)
    backup_path = tmp_path / "s.sqlite3"
    engine.db.snapshot(backup_path)
    outs = engine.handle(
        message(STUDENT_ID, "", document=Doc(file_id="d", file_name="b.sqlite3", local_path=str(backup_path)))
    )
    assert "للمشرفين" in texts(outs)


def test_restore_help_button(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(click(ADMIN_ID, "restore:help"))
    assert "الاسترجاع" in texts(outs)
