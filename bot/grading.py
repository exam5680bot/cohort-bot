"""التصحيح والإحصائيات."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence


def normalize_choice(chosen: Iterable[int]) -> list[int]:
    return sorted({int(c) for c in chosen})


def is_correct(question: dict, chosen: Iterable[int]) -> bool:
    """الاختيار من متعدد: صح لو اختار كل الصح وبس. المقالي بيتصحح يدوي."""
    if question.get("kind") == "essay":
        return False
    picked = set(normalize_choice(chosen))
    return bool(picked) and picked == set(question["correct"])


def total_points(quiz: dict) -> float:
    return float(sum(float(q.get("points", 1)) for q in quiz["questions"]))


@dataclass
class AttemptResult:
    score: float
    total: float
    percent: int
    per_question: list[dict] = field(default_factory=list)
    pending_essays: int = 0


def grade(quiz: dict, answers: dict[int, list[int]]) -> AttemptResult:
    """تصحيح الاختيار من متعدد بس. answers: question_id -> الاختيارات."""
    per_question = []
    score = 0.0
    pending = 0
    for question in quiz["questions"]:
        if question.get("kind") == "essay":
            pending += 1
            per_question.append(
                {
                    "question_id": question["id"],
                    "chosen": [],
                    "correct": False,
                    "points_awarded": None,
                    "pending": True,
                }
            )
            continue
        chosen = normalize_choice(answers.get(question["id"], []))
        ok = is_correct(question, chosen)
        points = float(question.get("points", 1)) if ok else 0.0
        score += points
        per_question.append(
            {
                "question_id": question["id"],
                "chosen": chosen,
                "correct": ok,
                "points_awarded": points,
                "pending": False,
                "correct_choices": list(question["correct"]),
            }
        )
    total = total_points(quiz)
    percent = round(100 * score / total) if total else 0
    return AttemptResult(score, total, percent, per_question, pending)


def question_stats(
    quiz: dict, attempts: Sequence[dict], answers_by_attempt: dict[int, list[dict]]
) -> list[dict]:
    """لكل سؤال: كام واحد جاوب صح، توزيع الاختيارات، ونسبة النجاح."""
    stats = []
    total_attempts = len(attempts)
    for question in quiz["questions"]:
        entries = []
        for attempt in attempts:
            for answer in answers_by_attempt.get(attempt["id"], []):
                if answer["question_id"] == question["id"]:
                    entries.append(answer)
                    break
        answered = len(entries)
        if question.get("kind") == "essay":
            graded = [e for e in entries if e.get("points_awarded") is not None]
            full = float(question.get("points", 1)) or 1.0
            average = sum(float(e["points_awarded"]) for e in graded) / len(graded) if graded else 0.0
            stats.append(
                {
                    "question_id": question["id"],
                    "position": question["position"],
                    "text": question["text"],
                    "kind": "essay",
                    "options": question["options"],
                    "correct": [],
                    "option_counts": [],
                    "correct_count": len([e for e in graded if float(e["points_awarded"]) >= full - 1e-9]),
                    "answered": answered,
                    "graded": len(graded),
                    "average_points": round(average, 2),
                    "points": full,
                    "attempts": total_attempts,
                    "correct_rate": round(100 * average / full) if full else 0,
                }
            )
            continue
        option_counts = [0] * len(question["options"])
        correct_count = 0
        for entry in entries:
            for choice in entry["chosen"]:
                if 0 <= choice < len(option_counts):
                    option_counts[choice] += 1
            if entry["is_correct"]:
                correct_count += 1
        stats.append(
            {
                "question_id": question["id"],
                "position": question["position"],
                "text": question["text"],
                "kind": "mcq",
                "options": question["options"],
                "correct": list(question["correct"]),
                "option_counts": option_counts,
                "correct_count": correct_count,
                "answered": answered,
                "attempts": total_attempts,
                "correct_rate": round(100 * correct_count / total_attempts) if total_attempts else 0,
            }
        )
    return stats


def killer_question(stats: Sequence[dict]) -> dict | None:
    """أصعب سؤال اختيار من متعدد: أقل نسبة إجابات صح."""
    candidates = [s for s in stats if s.get("kind") == "mcq" and s["attempts"] > 0]
    if not candidates:
        return None
    return min(candidates, key=lambda s: (s["correct_rate"], s["position"]))


def format_seconds(seconds: float) -> str:
    seconds = int(max(0, seconds))
    minutes, sec = divmod(seconds, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours} س {minutes} د"
    return f"{minutes}:{sec:02d}"
