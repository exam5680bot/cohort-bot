import pytest

from bot.permissions import ADMIN_ONLY_MESSAGE

from .conftest import ADMIN_ID, STUDENT_ID, click, message, texts

ADMIN_COMMANDS = [
    "/newquiz",
    "/quizzes",
    "/quiz 1",
    "/publish 1",
    "/close 1",
    "/delete 1",
    "/edit 1",
    "/results 1",
    "/grade",
    "/invites",
    "/invite 3",
    "/revoke ABCDEF",
    "/openjoin on",
    "/students",
    "/rename 2000 علي",
    "/reset 1 2000",
    "/addsubject قانون",
    "/subjects",
    "/delsubject 1",
    "/backup",
    "/settings",
]

ADMIN_CALLBACKS = [
    "quiz:new",
    "quiz:list",
    "quiz:view:1",
    "quiz:pub:1",
    "quiz:delok:1",
    "res:menu",
    "res:overview:1",
    "res:csv:1",
    "inv:menu",
    "inv:new:5",
    "set:menu",
    "set:toggle:open_join",
    "adm:students",
    "g:next",
    "g:type:1",
    "g:mark:1:1",
    "files:pick:1",
    "files:newsubj",
    "files:del:1",
]


@pytest.fixture
def student(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    engine.handle(message(ADMIN_ID, "/openjoin on"))
    engine.handle(message(STUDENT_ID, "/start"))
    return engine


@pytest.mark.parametrize("command", ADMIN_COMMANDS)
def test_student_is_blocked_from_admin_commands(student, command):
    outs = student.handle(message(STUDENT_ID, command))
    assert ADMIN_ONLY_MESSAGE in texts(outs)


@pytest.mark.parametrize("data", ADMIN_CALLBACKS)
def test_student_is_blocked_from_admin_callbacks(student, data):
    outs = student.handle(click(STUDENT_ID, data))
    assert ADMIN_ONLY_MESSAGE in texts(outs)


def test_student_can_use_own_menu(student):
    for data in ("menu:main", "menu:quizzes", "menu:scores", "files:menu", "menu:help"):
        outs = student.handle(click(STUDENT_ID, data))
        assert ADMIN_ONLY_MESSAGE not in texts(outs)


@pytest.mark.parametrize("command", ADMIN_COMMANDS)
def test_admin_is_not_blocked(engine, command):
    engine.handle(message(ADMIN_ID, "/start"))
    outs = engine.handle(message(ADMIN_ID, command))
    assert ADMIN_ONLY_MESSAGE not in texts(outs)


def test_unapproved_stranger_sees_code_prompt(engine):
    outs = engine.handle(message(9999, "/start"))
    assert "كود الدعوة" in texts(outs)


def test_admin_is_registered_as_admin_even_without_code(engine):
    engine.handle(message(ADMIN_ID, "/start"))
    user = engine.db.get_user(ADMIN_ID)
    assert user["role"] == "admin"
    assert user["approved"] == 1
