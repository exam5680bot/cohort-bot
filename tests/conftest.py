import pytest

from bot.db import Database
from bot.engine import BotEngine, Doc, Incoming

ADMIN_ID = 1000
STUDENT_ID = 2000
OTHER_STUDENT = 2001


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    yield database
    database.close()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def engine(db, clock, tmp_path):
    return BotEngine(
        db,
        admin_ids=(ADMIN_ID,),
        clock=clock,
        storage_dir=tmp_path / "tmp",
        timezone="Africa/Cairo",
    )


def message(user_id: int, text: str = "", document: Doc | None = None) -> Incoming:
    return Incoming(
        kind="message",
        user_id=user_id,
        chat_id=user_id,
        text=text,
        full_name=f"User {user_id}",
        document=document,
    )


def click(user_id: int, data: str, message_id: int = 42) -> Incoming:
    return Incoming(
        kind="callback",
        user_id=user_id,
        chat_id=user_id,
        callback_data=data,
        message_id=message_id,
        full_name=f"User {user_id}",
    )


def texts(outs) -> str:
    return "\n".join(out.text for out in outs)


def buttons(outs) -> list[str]:
    return [button.data for out in outs for row in out.rows for button in row]


def created_quiz_id(outs) -> int:
    import re

    match = re.search(r"اختبار #(\d+)", texts(outs))
    assert match, texts(outs)[:300]
    return int(match.group(1))
