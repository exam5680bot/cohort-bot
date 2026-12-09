"""بيحوّل نسخة JSON اللي بيبعتها البوت لملف SQLite تقدر تفتحه بأي برنامج.

    python scripts/dump_to_sqlite.py backup-20260101-120000-auto.json out.sqlite3
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.db import DUMP_TABLES, SCHEMA  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("الاستخدام: dump_to_sqlite.py <backup.json> <out.sqlite3>", file=sys.stderr)
        return 2
    source = Path(argv[1])
    target = Path(argv[2])
    payload = json.loads(source.read_text(encoding="utf-8"))
    if payload.get("format") != "cohort-bot-dump":
        print("الملف ده مش نسخة من البوت.", file=sys.stderr)
        return 2
    if target.exists():
        target.unlink()
    conn = sqlite3.connect(str(target))
    try:
        conn.executescript(SCHEMA)
        for table in DUMP_TABLES:
            rows = (payload.get("tables") or {}).get(table) or []
            if not rows:
                continue
            columns = list(rows[0].keys())
            marks = ",".join("?" for _ in columns)
            conn.executemany(
                f"INSERT INTO {table}({','.join(columns)}) VALUES({marks})",
                [tuple(row.get(column) for column in columns) for row in rows],
            )
        conn.commit()
        total = sum(
            conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in DUMP_TABLES
        )
    finally:
        conn.close()
    print(f"تم: {target} ({total} صف)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
