"""النسخ الاحتياطي والاسترجاع: فحص الملف قبل ما نستبدل بيه أي حاجة.

فيه شكلين للنسخة:
- ملف SQLite كامل (الوضع المحلي/الدوكر).
- دفعة JSON محمولة (وضع Turso، وبرضه بتتقبل في الوضع المحلي).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

SQLITE_MAGIC = b"SQLite format 3\x00"
MAX_BACKUP_BYTES = 50 * 1024 * 1024
REQUIRED_TABLES = {"users", "settings", "invites", "subjects", "files", "quizzes", "questions", "attempts", "answers"}
DUMP_FORMAT = "cohort-bot-dump"
DUMP_VERSION = 1


class BackupError(ValueError):
    """ملف النسخة الاحتياطية مش صالح. الرسالة بالعربي وجاهزة تتبعت."""


@dataclass
class BackupInfo:
    path: str
    size: int
    students: int
    quizzes: int
    submissions: int
    files: int
    invites: int
    answers: int

    def summary_ar(self) -> str:
        return (
            f"الطلاب: {self.students}\n"
            f"الاختبارات: {self.quizzes}\n"
            f"التسليمات: {self.submissions}\n"
            f"الملفات: {self.files}\n"
            f"أكواد الدعوة: {self.invites}"
        )


def _count(conn: sqlite3.Connection, table: str, where: str = "") -> int:
    try:
        row = conn.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0


def inspect_backup(path: str | Path) -> BackupInfo:
    """بيفحص الملف كويس قبل أي استبدال. بيرمي BackupError لو مش صالح."""
    candidate = Path(path)
    if not candidate.is_file():
        raise BackupError("الملف مش موجود.")
    size = candidate.stat().st_size
    if size == 0:
        raise BackupError("الملف فاضي.")
    if size > MAX_BACKUP_BYTES:
        raise BackupError("الملف كبير أوي على نسخة قاعدة بيانات.")
    with candidate.open("rb") as handle:
        header = handle.read(len(SQLITE_MAGIC))
    if header != SQLITE_MAGIC:
        raise BackupError("ده مش ملف قاعدة بيانات SQLite. ابعته زي ما وصلك من /backup من غير ما تفتحه أو تعدّله.")

    try:
        conn = sqlite3.connect(f"file:{candidate}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise BackupError(f"مش قادر أفتح الملف: {exc}") from None
    try:
        try:
            check = conn.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise BackupError(f"الملف تالف: {exc}") from None
        if not check or str(check[0]).lower() != "ok":
            raise BackupError("الملف تالف (integrity check فشل). جرّب نسخة تانية.")
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            raise BackupError(
                "الملف ده مش نسخة من البوت (ناقص جداول: " + "، ".join(sorted(missing)) + ")."
            )
        info = BackupInfo(
            path=str(candidate),
            size=size,
            students=_count(conn, "users", "WHERE role='student'"),
            quizzes=_count(conn, "quizzes"),
            submissions=_count(conn, "attempts", "WHERE submitted_at IS NOT NULL"),
            files=_count(conn, "files"),
            invites=_count(conn, "invites"),
            answers=_count(conn, "answers"),
        )
    finally:
        conn.close()
    return info


def apply_backup(db, candidate: str | Path, storage_dir: str | Path, now: float) -> tuple[Path, BackupInfo]:
    """بياخد نسخة أمان من الحالي، وبعدين يستبدل قاعدة البيانات بالملف الجديد."""
    info = inspect_backup(candidate)
    storage = Path(storage_dir)
    storage.mkdir(parents=True, exist_ok=True)
    safety = storage / f"pre-restore-{int(now)}.sqlite3"
    db.snapshot(safety)
    db.replace_from(candidate)
    return safety, info


# ------------------------------------------------------------------ JSON dump
def _info_from_tables(path: str, size: int, tables: dict[str, list[dict]]) -> BackupInfo:
    def count(table: str, predicate=None) -> int:
        rows = tables.get(table) or []
        if predicate is None:
            return len(rows)
        return sum(1 for row in rows if predicate(row))

    return BackupInfo(
        path=path,
        size=size,
        students=count("users", lambda row: row.get("role") == "student"),
        quizzes=count("quizzes"),
        submissions=count("attempts", lambda row: row.get("submitted_at") is not None),
        files=count("files"),
        invites=count("invites"),
        answers=count("answers"),
    )


def dump_from_db(db) -> dict:
    """بياخد كل البيانات من قاعدة البيانات (محلية أو Turso) في قاموس واحد."""
    return {
        "format": DUMP_FORMAT,
        "version": DUMP_VERSION,
        "tables": db.dump_tables(),
    }


def dump_text_from_db(db) -> str:
    return json.dumps(dump_from_db(db), ensure_ascii=False)


def write_dump(db, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_text_from_db(db), encoding="utf-8")
    return target


def looks_like_dump(text: str | None) -> bool:
    if not text:
        return False
    head = text.lstrip()[:80]
    return head.startswith("{") and DUMP_FORMAT in head


def inspect_dump(text: str) -> BackupInfo:
    """بيفحص دفعة JSON قبل أي استبدال. بيرمي BackupError لو مش صالحة."""
    if not text or not text.strip():
        raise BackupError("الملف فاضي.")
    if len(text.encode("utf-8")) > MAX_BACKUP_BYTES:
        raise BackupError("الملف كبير أوي على نسخة قاعدة بيانات.")
    try:
        payload = json.loads(text)
    except ValueError:
        raise BackupError("الملف ده مش نسخة من البوت (مش JSON صالح).") from None
    if not isinstance(payload, dict) or payload.get("format") != DUMP_FORMAT:
        raise BackupError("الملف ده مش نسخة من البوت (صيغة غير معروفة).")
    if int(payload.get("version") or 0) != DUMP_VERSION:
        raise BackupError("نسخة الملف من إصدار تاني من البوت.")
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise BackupError("الملف ناقص البيانات جواه.")
    missing = REQUIRED_TABLES - set(tables)
    if missing:
        raise BackupError(
            "الملف ده مش نسخة من البوت (ناقص جداول: " + "، ".join(sorted(missing)) + ")."
        )
    return _info_from_tables("", len(text.encode("utf-8")), tables)


def dump_from_sqlite_file(path: str | Path) -> str:
    """بيحوّل ملف SQLite قديم (نسخة قديمة من البوت) لدفعة JSON محمولة."""
    candidate = Path(path)
    if not candidate.is_file():
        raise BackupError("الملف مش موجود.")
    size = candidate.stat().st_size
    if size == 0:
        raise BackupError("الملف فاضي.")
    if size > MAX_BACKUP_BYTES:
        raise BackupError("الملف كبير أوي على نسخة قاعدة بيانات.")
    with candidate.open("rb") as handle:
        if handle.read(len(SQLITE_MAGIC)) != SQLITE_MAGIC:
            raise BackupError("ده مش ملف قاعدة بيانات SQLite.")
    try:
        conn = sqlite3.connect(f"file:{candidate}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise BackupError(f"مش قادر أفتح الملف: {exc}") from None
    conn.row_factory = sqlite3.Row
    try:
        try:
            check = conn.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise BackupError(f"الملف تالف: {exc}") from None
        if not check or str(check[0]).lower() != "ok":
            raise BackupError("الملف تالف (integrity check فشل). جرّب نسخة تانية.")
        present = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        missing = REQUIRED_TABLES - present
        if missing:
            raise BackupError(
                "الملف ده مش نسخة من البوت (ناقص جداول: " + "، ".join(sorted(missing)) + ")."
            )
        tables = {}
        for table in sorted(REQUIRED_TABLES):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            tables[table] = [dict(row) for row in rows]
    finally:
        conn.close()
    return json.dumps(
        {"format": DUMP_FORMAT, "version": DUMP_VERSION, "tables": tables}, ensure_ascii=False
    )


def apply_dump(db, text: str, storage_dir: str | Path, now: float) -> tuple[Path, BackupInfo]:
    """بياخد نسخة أمان من الحالي، وبعدين يستبدل البيانات باللي في الدفعة."""
    info = inspect_dump(text)
    storage = Path(storage_dir)
    storage.mkdir(parents=True, exist_ok=True)
    safety = storage / f"pre-restore-{int(now)}.json"
    try:
        safety.write_text(dump_text_from_db(db), encoding="utf-8")
    except Exception:  # noqa: BLE001 - لو نسخة الأمان فشلت منكملش
        safety = Path("")
    payload = json.loads(text)
    db.restore_tables(payload.get("tables") or {})
    db.clear_sessions()
    return safety, info
