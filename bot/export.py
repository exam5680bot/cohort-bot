"""تصدير نتايج الاختبار CSV (بيفتح في إكسل بالعربي عادي)."""
from __future__ import annotations

import csv
import datetime as _dt
from pathlib import Path

AR_LETTERS = "أبجدهوزحطيكلمنسعفصقرشتثخذضظغ"


def fmt_ts(ts: float | None, tz: str = "Africa/Cairo") -> str:
    if not ts:
        return ""
    try:
        from zoneinfo import ZoneInfo

        return _dt.datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001 - التوقيت مش حرج
        return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def choice_label(index: int) -> str:
    if 0 <= index < len(AR_LETTERS):
        return AR_LETTERS[index]
    return str(index + 1)


def results_csv(
    quiz: dict,
    attempts: list[dict],
    answers_by_attempt: dict[int, list[dict]],
    out_path: str | Path,
    tz: str = "Africa/Cairo",
) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    questions = quiz["questions"]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        header = [
            "رقم الطالب",
            "الاسم",
            "يوزر",
            "الدرجة",
            "من",
            "النسبة %",
            "بدأ",
            "سلّم",
            "خلص بالوقت",
            "الوقت المستغرق (ثانية)",
        ]
        for i in range(1, len(questions) + 1):
            header.append(f"س{i} (اختياره)")
            header.append(f"س{i} (صح؟)")
        writer.writerow(header)
        for attempt in attempts:
            answers = {a["question_id"]: a for a in answers_by_attempt.get(attempt["id"], [])}
            total = attempt["total"] or len(questions)
            score = attempt["score"] or 0
            percent = round(100 * score / total) if total else 0
            duration = ""
            if attempt["submitted_at"]:
                duration = int(attempt["submitted_at"] - attempt["started_at"])
            row = [
                attempt["user_id"],
                attempt.get("display_name") or "",
                ("@" + attempt["username"]) if attempt.get("username") else "",
                score,
                total,
                percent,
                fmt_ts(attempt["started_at"], tz),
                fmt_ts(attempt["submitted_at"], tz),
                "نعم" if attempt.get("timed_out") else "لا",
                duration,
            ]
            for q in questions:
                ans = answers.get(q["id"])
                if ans is None:
                    row.extend(["", "مش جاوب"])
                else:
                    row.extend(
                        [
                            "، ".join(choice_label(c) for c in ans["chosen"]),
                            "صح" if ans["is_correct"] else "غلط",
                        ]
                    )
            writer.writerow(row)
    return path
