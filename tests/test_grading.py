from bot import grading


def q(**kwargs):
    base = {
        "id": 1,
        "position": 0,
        "text": "سؤال",
        "options": ["أ", "ب", "ج"],
        "correct": [1],
        "explanation": "",
        "kind": "mcq",
        "points": 1.0,
    }
    base.update(kwargs)
    return base


def test_single_choice_exact_match():
    question = q()
    assert grading.is_correct(question, [1])
    assert not grading.is_correct(question, [0])
    assert not grading.is_correct(question, [])


def test_multi_choice_requires_all_and_nothing_extra():
    question = q(correct=[0, 2])
    assert grading.is_correct(question, [2, 0])
    assert not grading.is_correct(question, [0])
    assert not grading.is_correct(question, [0, 1, 2])


def test_essay_is_never_auto_correct():
    assert not grading.is_correct(q(kind="essay", options=[], correct=[]), [])


def test_grade_counts_points_and_flags_pending_essay():
    quiz = {
        "questions": [
            q(id=1, correct=[1], points=1.0),
            q(id=2, correct=[0, 2], points=2.0),
            q(id=3, kind="essay", options=[], correct=[], points=3.0),
        ]
    }
    result = grading.grade(quiz, {1: [1], 2: [0]})
    assert result.score == 1.0
    assert result.total == 6.0
    assert result.percent == 17
    assert result.pending_essays == 1
    assert result.per_question[2]["pending"] is True


def test_question_stats_counts_each_option():
    quiz = {"questions": [q(id=1, correct=[1])]}
    attempts = [{"id": 10}, {"id": 11}, {"id": 12}]
    answers = {
        10: [{"question_id": 1, "chosen": [1], "is_correct": 1, "points_awarded": 1.0}],
        11: [{"question_id": 1, "chosen": [0], "is_correct": 0, "points_awarded": 0.0}],
        12: [{"question_id": 1, "chosen": [0], "is_correct": 0, "points_awarded": 0.0}],
    }
    stats = grading.question_stats(quiz, attempts, answers)
    assert stats[0]["option_counts"] == [2, 1, 0]
    assert stats[0]["correct_count"] == 1
    assert stats[0]["correct_rate"] == 33


def test_killer_question_skips_essays_and_picks_lowest():
    stats = [
        {"question_id": 1, "position": 0, "kind": "mcq", "attempts": 4, "correct_rate": 75},
        {"question_id": 2, "position": 1, "kind": "mcq", "attempts": 4, "correct_rate": 25},
        {"question_id": 3, "position": 2, "kind": "essay", "attempts": 4, "correct_rate": 0},
    ]
    assert grading.killer_question(stats)["question_id"] == 2


def test_killer_question_handles_no_attempts():
    assert grading.killer_question([]) is None


def test_format_seconds():
    assert grading.format_seconds(0) == "0:00"
    assert grading.format_seconds(65) == "1:05"
    assert grading.format_seconds(3725).endswith("د")
