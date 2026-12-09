"""كل أمر وكل زرار للمشرف لازم يرجّع ردود سليمة من غير أي exception."""
import pytest

from bot.engine import Doc, Outgoing

from .conftest import ADMIN_ID, STUDENT_ID, click, message

QUIZ = """#title: اختبار شامل
1) سؤال؟
- أ
* ب
2) [مقالي] [2] اشرح
> نموذج الإجابة
"""

COMMANDS = [
    "/help",
    "/id",
    "/cancel",
    "/quizzes",
    "/quiz 1",
    "/publish 1",
    "/close 1",
    "/edit 1",
    "/results",
    "/results 1",
    "/grade",
    "/invites",
    "/invite 2",
    "/revoke ZZZZZZ",
    "/openjoin off",
    "/students",
    "/rename 2000 اسم جديد",
    "/addsubject مادة تانية",
    "/subjects",
    "/delsubject 99",
    "/backup",
    "/settings",
    "/files",
    "/scores",
    "/code ABC123",
    "/newquiz",
    "/start",
    "/حاجة_مش_موجودة",
]


@pytest.fixture
def seeded(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/newquiz"))
    engine.handle(message(ADMIN_ID, QUIZ))
    engine.handle(click(ADMIN_ID, "quiz:pub:1"))
    engine.handle(click(STUDENT_ID, "q:start:1"))
    engine.handle(click(STUDENT_ID, "q:opt:1:0:1"))
    engine.handle(message(STUDENT_ID, "إجابة الطالب"))
    engine.handle(message(ADMIN_ID, "", document=Doc(file_id="F1", file_name="lec.pdf")))
    engine.handle(click(ADMIN_ID, "files:newsubj"))
    engine.handle(message(ADMIN_ID, "مادة"))
    engine.handle(message(ADMIN_ID, "محاضرة 1"))
    return engine


def assert_flat(outs):
    assert isinstance(outs, list) and outs, outs
    for out in outs:
        assert isinstance(out, Outgoing), outs
        assert out.chat_id


@pytest.mark.parametrize("command", COMMANDS)
def test_admin_command_returns_clean_output(seeded, command):
    assert_flat(seeded.handle(message(ADMIN_ID, command)))


def test_admin_callbacks_return_clean_output(seeded):
    answer = seeded.db.next_ungraded_essay()
    assert answer is not None
    subject_id = [s for s in seeded.db.list_subjects() if s["files_count"]][0]["id"]
    file_id = seeded.db.list_files(subject_id)[0]["id"]
    invites = seeded.db.list_invites()
    invite_code = invites[0]["code"] if invites else "ABCDEF"
    callbacks = [
        "menu:main",
        "menu:help",
        "menu:quizzes",
        "menu:scores",
        "quiz:list",
        "quiz:view:1",
        "quiz:format",
        "quiz:pub:1",
        "quiz:close:1",
        "quiz:del:1",
        "quiz:edit:1",
        "res:menu",
        "res:overview:1",
        "res:students:1",
        "res:questions:1",
        "res:csv:1",
        "inv:menu",
        "inv:list",
        "inv:new:2",
        f"inv:revoke:{invite_code}",
        "set:menu",
        "set:toggle:blind_marking",
        "set:toggle:shuffle_options",
        "set:toggle:allow_retakes",
        "adm:students",
        "g:next",
        f"g:type:{answer['id']}",
        f"files:list:{subject_id}",
        f"files:send:{file_id}",
        f"files:del:{file_id}",
        "files:pick:99",
        "quiz:delok:1",
        "garbage",
    ]
    for data in callbacks:
        assert_flat(seeded.handle(click(ADMIN_ID, data)))


def test_manual_grade_flow_after_g_type(seeded):
    answer = seeded.db.next_ungraded_essay()
    seeded.handle(click(ADMIN_ID, f"g:type:{answer['id']}"))
    outs = seeded.handle(message(ADMIN_ID, "2"))
    assert any("اتصحح" in out.text for out in outs)
    assert seeded.db.get_answer(answer["id"])["points_awarded"] == 2.0
