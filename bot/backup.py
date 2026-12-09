"""النسخ الاحتياطي والاسترجاع: فحص الملف قبل ما نستبدل بيه أي حاجة."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

SQLITE_MAGIC = b"SQLite format 3\x00"
MAX_BACKUP_BYTES = 50 * 1024 * 1024
REQUIRED_TABLES = {"users", "settings", "invites", "subjects", "files", "quizzes", "questions", "attempts", "answers"}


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
