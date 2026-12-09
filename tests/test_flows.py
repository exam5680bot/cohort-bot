from pathlib import Path

from bot.engine import Doc

from .conftest import (
    ADMIN_ID,
    OTHER_STUDENT,
    STUDENT_ID,
    click,
    created_quiz_id,
    message,
    texts,
)

SAMPLE = """#title: القانون الإداري - محاضرة 3
#timer: 10

1) إيه تعريف العقد الإداري؟
- عقد مدني عادي
* عقد إداري بيساهم في مرفق عام
> الشرط هو المشاركة في المرفق العام

2) من شروط العقد الإداري؟
- الإرادة
* المشاركة في المرفق العام
* الشروط الاستثنائية

3) [مقالي] [2] اشرح نظرية الظروف الطارئة
> الظروف الطارئة بتقوم على ثلاثة شروط
"""


def setup(engine, raw=SAMPLE, publish=True):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/newquiz"))
    quiz_id = created_quiz_id(engine.handle(message(ADMIN_ID, raw)))
    if publish:
        engine.handle(click(ADMIN_ID, f"quiz:pub:{quiz_id}"))
    return quiz_id


def essay_answer_id(engine, quiz_id):
    row = engine.db.conn.execute(
        "SELECT a.id FROM answers a JOIN attempts t ON t.id=a.attempt_id"
        " WHERE t.quiz_id=? AND a.answer_text != '' ORDER BY a.id DESC",
        (quiz_id,),
    ).fetchone()
    return int(row["id"])


def test_publishing_notifies_students(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/newquiz"))
    quiz_id = created_quiz_id(engine.handle(message(ADMIN_ID, SAMPLE)))
    outs = engine.handle(click(ADMIN_ID, f"quiz:pub:{quiz_id}"))
    student_msgs = [o for o in outs if o.chat_id == STUDENT_ID]
    assert student_msgs and "اختبار جديد" in student_msgs[0].text
    assert engine.db.get_quiz(quiz_id)["status"] == "published"


def test_draft_quiz_cannot_be_taken(engine):
    quiz_id = setup(engine, publish=False)
    outs = engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    assert "مش منشور" in texts(outs)


def test_student_takes_quiz_with_mcq_and_essay(engine):
    quiz_id = setup(engine)
    outs = engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    assert "سؤال 1 من 3" in texts(outs)

    outs = engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))  # صح
    assert "سؤال 2 من 3" in texts(outs)

    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:2"))
    outs = engine.handle(click(STUDENT_ID, f"q:ok:{quiz_id}:1"))  # صح (متعدد)
    assert "سؤال 3 من 3" in texts(outs)
    assert "مقالي" in texts(outs)

    outs = engine.handle(message(STUDENT_ID, "الظروف الطارئة هي حوادث استثنائية غير متوقعة."))
    text = texts(outs)
    assert "تم تسليم الاختبار" in text
    assert "مستني تصحيح" in text

    attempt = engine.db.get_attempt(quiz_id, STUDENT_ID)
    assert attempt["score"] == 2.0  # سؤال 1 + سؤال 2
    assert attempt["total"] == 4.0  # 1 + 1 + 2 (المقالي)
    assert attempt["submitted_at"] is not None
    assert attempt["finalized_at"] is None


def test_mcq_answers_are_plain_and_essay_answers_are_spoiled(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:2"))
    engine.handle(click(STUDENT_ID, f"q:ok:{quiz_id}:1"))
    outs = engine.handle(message(STUDENT_ID, "إجابة مقالية طويلة"))
    text = texts(outs)

    # الاختيار من متعدد ظاهر عادي
    assert "الصح: ب) عقد إداري بيساهم في مرفق عام" in text
    assert "<tg-spoiler>ب) عقد إداري" not in text
    # المقالي مشوّش
    assert "إجابتك (مشوّشة): <tg-spoiler>إجابة مقالية طويلة</tg-spoiler>" in text
    assert "الظروف الطارئة بتقوم على ثلاثة شروط</tg-spoiler>" in text


def test_blind_marking_hides_the_student_name(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:2"))
    engine.handle(click(STUDENT_ID, f"q:ok:{quiz_id}:1"))
    engine.handle(message(STUDENT_ID, "إجابة مقالية"))

    engine.handle(click(ADMIN_ID, "set:toggle:blind_marking"))
    outs = engine.handle(click(ADMIN_ID, "g:next"))
    text = texts(outs)
    assert "كود الإجابة" in text
    assert "User 2000" not in text
    assert "<tg-spoiler>" in text

    engine.handle(click(ADMIN_ID, "set:toggle:blind_marking"))
    outs = engine.handle(click(ADMIN_ID, "g:next"))
    assert "User 2000" in texts(outs)


def test_admin_marks_essay_and_student_gets_final_score(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:2"))
    engine.handle(click(STUDENT_ID, f"q:ok:{quiz_id}:1"))
    engine.handle(message(STUDENT_ID, "إجابة مقالية"))

    answer_id = essay_answer_id(engine, quiz_id)
    outs = engine.handle(click(ADMIN_ID, f"g:mark:{answer_id}:1.5"))
    admin_text = "\n".join(o.text for o in outs if o.chat_id == ADMIN_ID)
    student_text = "\n".join(o.text for o in outs if o.chat_id == STUDENT_ID)
    assert "اتصحح" in admin_text
    assert "درجتك النهائية" in student_text
    assert "3.5" in student_text

    attempt = engine.db.get_attempt(quiz_id, STUDENT_ID)
    assert attempt["score"] == 3.5
    assert attempt["finalized_at"] is not None
    assert engine.db.ungraded_count(attempt["id"]) == 0


def test_manual_grade_validates_range(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:2"))
    engine.handle(click(STUDENT_ID, f"q:ok:{quiz_id}:1"))
    engine.handle(message(STUDENT_ID, "إجابة مقالية"))
    answer_id = essay_answer_id(engine, quiz_id)

    outs = engine.handle(click(ADMIN_ID, f"g:mark:{answer_id}:99"))
    assert "لازم تكون" in texts(outs)
    assert engine.db.get_answer(answer_id)["graded_at"] is None

    engine.handle(click(ADMIN_ID, f"g:type:{answer_id}"))
    outs = engine.handle(message(ADMIN_ID, "1"))
    assert "اتصحح" in texts(outs)
    assert engine.db.get_answer(answer_id)["points_awarded"] == 1.0


def test_results_overview_students_questions_and_csv(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:0"))  # غلط
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:2"))
    engine.handle(click(STUDENT_ID, f"q:ok:{quiz_id}:1"))
    engine.handle(message(STUDENT_ID, "إجابة مقالية"))
    answer_id = essay_answer_id(engine, quiz_id)
    engine.handle(click(ADMIN_ID, f"g:mark:{answer_id}:2"))

    overview = texts(engine.handle(click(ADMIN_ID, f"res:overview:{quiz_id}")))
    assert "المتوسط" in overview
    assert "أصعب سؤال" in overview

    students = texts(engine.handle(click(ADMIN_ID, f"res:students:{quiz_id}")))
    assert "User 2000" in students

    questions = texts(engine.handle(click(ADMIN_ID, f"res:questions:{quiz_id}")))
    assert "صح:" in questions
    assert "شخص" in questions

    outs = engine.handle(click(ADMIN_ID, f"res:csv:{quiz_id}"))
    doc = outs[0].document
    assert doc is not None and doc.kind == "path"
    path = Path(doc.value)
    assert path.exists()
    content = path.read_text(encoding="utf-8-sig")
    assert "User 2000" in content
    assert "رقم الطالب" in content


def test_timer_expiry_submits_what_is_answered(engine, clock):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))
    clock.advance(11 * 60)
    outs = engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:1:1"))
    assert "الوقت خلص" in texts(outs)
    attempt = engine.db.get_attempt(quiz_id, STUDENT_ID)
    assert attempt["timed_out"] == 1
    assert attempt["submitted_at"] is not None


def test_quiz_resumes_after_losing_the_session(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    engine.handle(click(STUDENT_ID, f"q:opt:{quiz_id}:0:1"))
    engine.sessions.clear()
    outs = engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    assert "سؤال 2 من 3" in texts(outs)


def test_retake_flag_controls_second_attempt(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    for data in (f"q:opt:{quiz_id}:0:1", f"q:opt:{quiz_id}:1:1", f"q:opt:{quiz_id}:1:2", f"q:ok:{quiz_id}:1"):
        engine.handle(click(STUDENT_ID, data))
    engine.handle(message(STUDENT_ID, "إجابة"))

    outs = engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    assert "درجتك" in texts(outs)

    engine.handle(click(ADMIN_ID, "set:toggle:allow_retakes"))
    outs = engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    assert "سؤال 1 من 3" in texts(outs)


def test_skip_records_zero_for_that_question(engine):
    quiz_id = setup(engine)
    engine.handle(click(STUDENT_ID, f"q:start:{quiz_id}"))
    outs = engine.handle(click(STUDENT_ID, f"q:skip:{quiz_id}:0"))
    assert "سؤال 2 من 3" in texts(outs)
    attempt = engine.db.get_attempt(quiz_id, STUDENT_ID)
    answers = engine.db.get_answers(attempt["id"])
    assert answers[0]["points_awarded"] == 0.0


def test_files_upload_and_browse(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))

    doc = Doc(file_id="FILE-123", file_name="lecture3.pdf", mime_type="application/pdf", size=999)
    outs = engine.handle(message(ADMIN_ID, "", document=doc))
    assert "أي مادة" in texts(outs)

    engine.handle(click(ADMIN_ID, "files:newsubj"))
    outs = engine.handle(message(ADMIN_ID, "القانون الإداري"))
    assert "عنوان الملف" in texts(outs)

    outs = engine.handle(message(ADMIN_ID, "محاضرة 3 - العقد الإداري"))
    assert "اتحفظ" in texts(outs)

    outs = engine.handle(click(STUDENT_ID, "files:menu"))
    subject_id = engine.db.list_subjects()[0]["id"]
    outs = engine.handle(click(STUDENT_ID, f"files:list:{subject_id}"))
    assert "محاضرة 3" in texts(outs)

    file_id = engine.db.list_files(subject_id)[0]["id"]
    outs = engine.handle(click(STUDENT_ID, f"files:send:{file_id}"))
    attachment = outs[0].document
    assert attachment.kind == "file_id"
    assert attachment.value == "FILE-123"


def test_student_cannot_upload_documents(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    outs = engine.handle(message(STUDENT_ID, "", document=Doc(file_id="X", file_name="a.pdf")))
    assert "للمشرفين" in texts(outs)


def test_backup_sends_the_sqlite_file(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(message(ADMIN_ID, "/backup"))
    doc = outs[0].document
    assert doc is not None
    assert Path(doc.value).exists()
    assert doc.filename.endswith(".sqlite3")


def test_quiz_can_be_created_from_a_json_document(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/newquiz"))
    raw = (
        '{"title": "اختبار من ملف", "questions": ['
        '{"text": "سؤال؟", "options": ["أ", "ب"], "correct": [0]}]}'
    )
    outs = engine.handle(message(ADMIN_ID, "", document=Doc(file_id="F", file_name="q.json", text=raw)))
    quiz_id = created_quiz_id(outs)
    assert engine.db.get_quiz(quiz_id)["title"] == "اختبار من ملف"


def test_quiz_edit_replaces_questions(engine):
    quiz_id = setup(engine, publish=False)
    engine.handle(click(ADMIN_ID, f"quiz:edit:{quiz_id}"))
    new_raw = "#title: نسخة معدلة\n1) سؤال جديد؟\n- أ\n* ب\n"
    engine.handle(message(ADMIN_ID, new_raw))
    quiz = engine.db.get_quiz(quiz_id)
    assert quiz["title"] == "نسخة معدلة"
    assert len(quiz["questions"]) == 1


def test_other_student_sees_own_empty_scores(engine):
    setup(engine)
    engine.handle(message(OTHER_STUDENT, "/start"))
    outs = engine.handle(click(OTHER_STUDENT, "menu:scores"))
    assert "لسه مدخلتش" in texts(outs)
