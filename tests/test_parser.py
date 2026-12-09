import json

import pytest

from bot.quiz_parser import QuizParseError, format_quiz_preview, parse_quiz

SAMPLE = """#title: القانون الإداري - محاضرة 3
#timer: 10
#desc: اختياري

1) إيه تعريف العقد الإداري؟
- عقد مدني عادي
* عقد إداري بيساهم في مرفق عام
> الشرط هو المشاركة في المرفق

2) من شروط العقد الإداري؟
- الإرادة
* المشاركة في المرفق العام
* الشروط الاستثنائية

3) [مقالي] [3] اشرح نظرية الظروف الطارئة
> الظروف الطارئة بتقوم على ...
"""


def test_text_quiz_parses_title_timer_and_questions():
    quiz = parse_quiz(SAMPLE)
    assert quiz.title == "القانون الإداري - محاضرة 3"
    assert quiz.time_limit_minutes == 10
    assert quiz.description == "اختياري"
    assert len(quiz.questions) == 3


def test_multi_correct_and_explanation():
    quiz = parse_quiz(SAMPLE)
    assert quiz.questions[0].correct == [1]
    assert quiz.questions[0].explanation == "الشرط هو المشاركة في المرفق"
    assert quiz.questions[1].correct == [1, 2]


def test_essay_question_detected_with_points_and_model_answer():
    quiz = parse_quiz(SAMPLE)
    essay = quiz.questions[2]
    assert essay.kind == "essay"
    assert essay.points == 3
    assert essay.options == []
    assert essay.text == "اشرح نظرية الظروف الطارئة"
    assert essay.model_answer.startswith("الظروف الطارئة")


def test_question_without_options_becomes_essay():
    quiz = parse_quiz("#title: ت\n1) اشرح كل حاجة\n")
    assert quiz.questions[0].kind == "essay"


def test_option_letter_prefix_is_stripped():
    quiz = parse_quiz("#title: ت\n1) سؤال؟\n- أ) الأول\n* ب) التاني\n")
    assert quiz.questions[0].options == ["الأول", "التاني"]


def test_continuation_line_appends_to_option():
    quiz = parse_quiz("#title: ت\n1) سؤال؟\n- اختيار طويل\nمكمل في سطر تاني\n* تاني\n")
    assert quiz.questions[0].options[0] == "اختيار طويل مكمل في سطر تاني"


def test_json_quiz_with_letters_and_essay():
    raw = json.dumps(
        {
            "title": "اختبار JSON",
            "time_limit_minutes": 5,
            "questions": [
                {"text": "أول سؤال", "options": ["أ", "ب", "ج"], "correct": ["ج"]},
                {"text": "سؤال مقالي", "type": "essay", "points": 2, "model_answer": "نموذج"},
            ],
        }
    )
    quiz = parse_quiz(raw)
    assert quiz.time_limit_minutes == 5
    assert quiz.questions[0].correct == [2]
    assert quiz.questions[1].kind == "essay"
    assert quiz.questions[1].points == 2


@pytest.mark.parametrize(
    "raw",
    [
        "#timer: 10\n1) سؤال\n- أ\n* ب\n",
        "#title: ت\n",
        "#title: ت\n1) سؤال\n- اختيار واحد بس\n",
        "#title: ت\n1) سؤال\n- أ\n- ب\n",
        "#title: ت\n- اختيار من غير سؤال\n",
        "#title: ت\n#timer: كتير\n1) سؤال\n- أ\n* ب\n",
        "#title: ت\n#حاجة: 1\n",
        "#title: ت\n1) [مقالي] سؤال\n- أ\n* ب\n",
    ],
)
def test_bad_text_quizzes_raise_arabic_errors(raw):
    with pytest.raises(QuizParseError) as exc:
        parse_quiz(raw)
    assert str(exc.value).strip()


def test_bad_json_raises():
    with pytest.raises(QuizParseError):
        parse_quiz("{not json")
    with pytest.raises(QuizParseError):
        parse_quiz(json.dumps({"title": "ت", "questions": []}))


def test_preview_mentions_essay_count():
    preview = format_quiz_preview(parse_quiz(SAMPLE))
    assert "مقالي" in preview
    assert "القانون الإداري" in preview
