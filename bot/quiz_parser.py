"""قراءة الاختبار من نص بسيط أو JSON.

الفورمات مشروحة في docs/QUIZ_FORMAT.md وفيه أمثلة في examples/.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field


class QuizParseError(ValueError):
    """خطأ في صيغة الاختبار. الرسالة بالعربي وجاهزة تتبعت للمستخدم."""


@dataclass
class ParsedQuestion:
    text: str
    options: list[str] = field(default_factory=list)
    correct: list[int] = field(default_factory=list)
    explanation: str = ""
    kind: str = "mcq"  # "mcq" أو "essay"
    points: float = 1.0
    model_answer: str = ""


@dataclass
class ParsedQuiz:
    title: str
    questions: list[ParsedQuestion] = field(default_factory=list)
    description: str = ""
    time_limit_minutes: int | None = None


DIRECTIVE_RE = re.compile(r"^#\s*(?P<key>[A-Za-z_\u0600-\u06FF]+)\s*[:=]\s*(?P<value>.*)$")
QUESTION_RE = re.compile(r"^\s*(?:س\s*)?(\d+)\s*[\.\)\-:]\s*(?P<text>\S.*)$")
OPTION_RE = re.compile(r"^\s*(?P<mark>[-*•+✅✔])\s*(?P<text>\S.*)$")
EXPLANATION_RE = re.compile(r"^\s*[>»]\s*(?P<text>\S.*)$")
OPTION_PREFIX_RE = re.compile(r"^\s*(?:[أ-يa-zA-Z]|[0-9]{1,2})\s*[\)\.\-]\s*")
ESSAY_MARK_RE = re.compile(r"\[\s*(?:مقالي|مقال|essay|written)\s*\]", re.I)
POINTS_MARK_RE = re.compile(r"\[\s*(\d+(?:[.,]\d+)?)\s*(?:درجة|درجات|نقطة|نقاط)?\s*\]")

AR_LETTERS = {"أ": 0, "ا": 0, "ب": 1, "ج": 2, "د": 3, "ه": 4, "هـ": 4, "و": 5}
EN_LETTERS = {c: i for i, c in enumerate("abcdef")}


def _letters_to_index(value: str) -> int | None:
    v = value.strip()
    if not v:
        return None
    if v.isdigit():
        n = int(v)
        return n - 1 if n >= 1 else None
    if v in AR_LETTERS:
        return AR_LETTERS[v]
    if v.lower() in EN_LETTERS:
        return EN_LETTERS[v.lower()]
    return None


def _clean_option(text: str) -> str:
    return OPTION_PREFIX_RE.sub("", text).strip() or text.strip()


def _check_quiz(quiz: ParsedQuiz) -> ParsedQuiz:
    if not quiz.title.strip():
        raise QuizParseError("الاختبار محتاج عنوان. حط سطر زي: #title: اسم الاختبار")
    if not quiz.questions:
        raise QuizParseError("مفيش أسئلة. كل سؤال يبدأ بـ 1) وكل اختيار يبدأ بـ - أو *")
    for index, question in enumerate(quiz.questions, start=1):
        if not question.text.strip():
            raise QuizParseError(f"السؤال رقم {index} مش فيه نص.")
        if question.kind == "mcq" and not question.options:
            # سؤال من غير اختيارات = مقالي
            question.kind = "essay"
        if question.kind == "essay":
            if question.options:
                raise QuizParseError(
                    f"السؤال رقم {index} متعلّم مقالي وليه اختيارات. شيل الاختيارات أو شيل كلمة [مقالي]."
                )
            question.model_answer = question.model_answer or question.explanation
            if question.points <= 0:
                raise QuizParseError(f"السؤال رقم {index}: درجة السؤال لازم تكون أكبر من صفر.")
            continue
        if len(question.options) < 2:
            raise QuizParseError(f"السؤال رقم {index} محتاج اختيارين على الأقل.")
        if not question.correct:
            raise QuizParseError(
                f"السؤال رقم {index} مش فيه إجابة صحيحة. حط * قبل الاختيار الصحيح."
            )
        if any(c < 0 or c >= len(question.options) for c in question.correct):
            raise QuizParseError(f"السؤال رقم {index} فيه رقم إجابة صحيح غلط.")
        question.correct = sorted(set(question.correct))
        if question.points <= 0:
            raise QuizParseError(f"السؤال رقم {index}: درجة السؤال لازم تكون أكبر من صفر.")
    return quiz


def _extract_marks(raw_text: str) -> tuple[str, str, float]:
    """يشيل [مقالي] و [3] من نص السؤال ويرجّع (النص، النوع، الدرجة)."""
    kind = "mcq"
    points = 1.0
    text = raw_text
    if ESSAY_MARK_RE.search(text):
        kind = "essay"
        text = ESSAY_MARK_RE.sub(" ", text)
    match = POINTS_MARK_RE.search(text)
    if match:
        try:
            points = float(match.group(1).replace(",", "."))
        except ValueError:
            points = 1.0
        text = text[: match.start()] + " " + text[match.end() :]
    return re.sub(r"\s+", " ", text).strip(), kind, points


def parse_text_quiz(raw: str) -> ParsedQuiz:
    quiz = ParsedQuiz(title="")
    current: ParsedQuestion | None = None
    for lineno, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        directive = DIRECTIVE_RE.match(line.strip())
        if directive and not QUESTION_RE.match(line):
            key = directive.group("key").strip().lower()
            value = directive.group("value").strip()
            if key in ("title", "عنوان", "name"):
                quiz.title = value
            elif key in ("desc", "description", "وصف", "شرح"):
                quiz.description = value
            elif key in ("timer", "time", "وقت", "مدة"):
                try:
                    minutes = int(float(value))
                except ValueError:
                    raise QuizParseError(f"سطر {lineno}: الوقت لازم يكون رقم دقايق.") from None
                if minutes <= 0:
                    raise QuizParseError(f"سطر {lineno}: الوقت لازم يكون أكبر من صفر.")
                quiz.time_limit_minutes = minutes
            else:
                raise QuizParseError(f"سطر {lineno}: إعداد مش معروف: #{key}")
            continue

        question_match = QUESTION_RE.match(line)
        if question_match and not OPTION_RE.match(line):
            text, kind, points = _extract_marks(question_match.group("text").strip())
            current = ParsedQuestion(text=text, kind=kind, points=points)
            quiz.questions.append(current)
            continue

        explanation_match = EXPLANATION_RE.match(line)
        if explanation_match:
            if current is None:
                raise QuizParseError(f"سطر {lineno}: شرح من غير سؤال قبله.")
            current.explanation = (current.explanation + " " + explanation_match.group("text").strip()).strip()
            continue

        option_match = OPTION_RE.match(line)
        if option_match:
            if current is None:
                raise QuizParseError(f"سطر {lineno}: اختيار من غير سؤال قبله.")
            is_correct = option_match.group("mark") in "*✅✔"
            current.options.append(_clean_option(option_match.group("text")))
            if is_correct:
                current.correct.append(len(current.options) - 1)
            continue

        # سطر مكمّل لآخر حاجة
        if current is None:
            raise QuizParseError(
                f"سطر {lineno}: مش فاهم السطر ده. السؤال يبدأ بـ 1) والاختيار بـ - أو *"
            )
        if current.options:
            current.options[-1] = (current.options[-1] + " " + line.strip()).strip()
        else:
            current.text = (current.text + " " + line.strip()).strip()
    return _check_quiz(quiz)


def parse_json_quiz(raw: str) -> ParsedQuiz:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise QuizParseError(f"الملف مش JSON سليم: {exc.msg} (سطر {exc.lineno})") from None
    if not isinstance(data, dict):
        raise QuizParseError("الملف لازم يكون JSON object فيه title و questions.")
    quiz = ParsedQuiz(
        title=str(data.get("title", "")).strip(),
        description=str(data.get("description") or data.get("desc") or "").strip(),
    )
    timer = data.get("time_limit_minutes", data.get("timer"))
    if timer not in (None, "", 0):
        try:
            quiz.time_limit_minutes = int(timer)
        except (TypeError, ValueError):
            raise QuizParseError("time_limit_minutes لازم يكون رقم دقايق.") from None
        if quiz.time_limit_minutes <= 0:
            raise QuizParseError("time_limit_minutes لازم يكون أكبر من صفر.")
    raw_questions = data.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise QuizParseError("مفيش questions في الملف.")
    for index, item in enumerate(raw_questions, start=1):
        if not isinstance(item, dict):
            raise QuizParseError(f"السؤال رقم {index} لازم يكون object.")
        text = str(item.get("text") or item.get("question") or "").strip()
        options = item.get("options") or []
        if not isinstance(options, list):
            raise QuizParseError(f"السؤال رقم {index}: options لازم تكون list.")
        kind_raw = str(item.get("type") or item.get("kind") or "").strip().lower()
        kind = "essay" if kind_raw in ("essay", "مقالي", "written") else "mcq"
        if kind == "mcq" and not options:
            kind = "essay"
        try:
            points = float(item.get("points", 1) or 1)
        except (TypeError, ValueError):
            raise QuizParseError(f"السؤال رقم {index}: points لازم تكون رقم.") from None
        explanation = str(item.get("explanation") or "").strip()
        model_answer = str(item.get("model_answer") or "").strip()
        correct: list[int] = []
        if kind == "mcq":
            if len(options) < 2:
                raise QuizParseError(f"السؤال رقم {index} محتاج options فيها اختيارين على الأقل.")
            correct_raw = item.get("correct")
            if isinstance(correct_raw, int) and not isinstance(correct_raw, bool):
                correct_raw = [correct_raw]
            if not isinstance(correct_raw, list) or not correct_raw:
                raise QuizParseError(f"السؤال رقم {index} محتاج correct.")
            for value in correct_raw:
                if isinstance(value, bool):
                    raise QuizParseError(f"السؤال رقم {index}: correct فيه قيمة غلط.")
                if isinstance(value, int):
                    idx = value
                else:
                    idx = _letters_to_index(str(value))
                    if idx is None:
                        raise QuizParseError(f"السؤال رقم {index}: مش فاهم correct={value!r}.")
                correct.append(idx)
        quiz.questions.append(
            ParsedQuestion(
                text=text,
                options=[str(o).strip() for o in options],
                correct=sorted(set(correct)),
                explanation=explanation,
                kind=kind,
                points=points,
                model_answer=model_answer,
            )
        )
    return _check_quiz(quiz)


def parse_quiz(raw: str) -> ParsedQuiz:
    """بيفهم لوحده: JSON لو النص يبدأ بـ { ، وإلا النص البسيط."""
    text = raw.strip()
    if not text:
        raise QuizParseError("النص فاضي.")
    if text.startswith("{"):
        return parse_json_quiz(text)
    return parse_text_quiz(text)


def format_quiz_preview(quiz: ParsedQuiz, max_questions: int | None = None) -> str:
    lines = [f"📋 {quiz.title}"]
    if quiz.time_limit_minutes:
        lines.append(f"⏱ الوقت: {quiz.time_limit_minutes} دقيقة")
    if quiz.description:
        lines.append(f"ℹ️ {quiz.description}")
    mcq = sum(1 for q in quiz.questions if q.kind == "mcq")
    essay = len(quiz.questions) - mcq
    summary = f"❓ الأسئلة: {len(quiz.questions)}"
    if essay:
        summary += f" ({mcq} اختيار من متعدد + {essay} مقالي)"
    lines.append(summary)
    shown = quiz.questions if max_questions is None else quiz.questions[:max_questions]
    for index, question in enumerate(shown, start=1):
        lines.append("")
        if question.kind == "essay":
            lines.append(f"{index}) ✍️ [مقالي من {question.points:g}] {question.text}")
            if question.model_answer:
                lines.append(f"  💡 نموذج: {question.model_answer}")
            continue
        lines.append(f"{index}) {question.text}")
        for option_index, option in enumerate(question.options):
            mark = "✅" if option_index in question.correct else "▫️"
            lines.append(f"  {mark} {option}")
        if question.explanation:
            lines.append(f"  💡 {question.explanation}")
    if max_questions is not None and len(quiz.questions) > max_questions:
        lines.append("")
        lines.append(f"… وفيه {len(quiz.questions) - max_questions} سؤال كمان.")
    return "\n".join(lines)
