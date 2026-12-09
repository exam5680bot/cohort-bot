"""اختبار الطبقة بتاعة تيليجرام نفسها: أنواع aiogram الحقيقية وبوت وهمي (من غير شبكة)."""
import asyncio
from datetime import datetime

import pytest

pytest.importorskip("aiogram")

from aiogram import Dispatcher
from aiogram.enums import ParseMode
from aiogram.types import CallbackQuery, Chat, Document, InlineKeyboardMarkup, Message, User

from bot.aiogram_app import TelegramApp, build_dispatcher
from bot.permissions import ADMIN_ONLY_MESSAGE

from .conftest import ADMIN_ID, STUDENT_ID


class FakeBot:
    def __init__(self):
        self.calls = []

    async def send_message(self, chat_id, text, **kwargs):
        self.calls.append({"method": "send_message", "chat_id": chat_id, "text": text, "kwargs": kwargs})

    async def edit_message_text(self, text, chat_id, message_id, **kwargs):
        self.calls.append(
            {
                "method": "edit_message_text",
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "kwargs": kwargs,
            }
        )

    async def send_document(self, chat_id, document, **kwargs):
        self.calls.append(
            {"method": "send_document", "chat_id": chat_id, "document": document, "kwargs": kwargs}
        )

    async def get_file(self, file_id):
        raise RuntimeError("مفيش شبكة في الاختبارات")


def make_message(user_id: int, text: str = "", message_id: int = 1, document=None) -> Message:
    return Message(
        message_id=message_id,
        date=datetime.now(),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name=f"User {user_id}"),
        text=text or None,
        document=document,
    )


def make_callback(user_id: int, data: str, message_id: int = 7) -> CallbackQuery:
    return CallbackQuery(
        id="cb-1",
        from_user=User(id=user_id, is_bot=False, first_name=f"User {user_id}"),
        chat_instance="chat-instance",
        data=data,
        message=make_message(user_id, "قديم", message_id=message_id),
    )


def run(coro):
    return asyncio.run(coro)


def test_dispatcher_registers_handlers(engine):
    app = TelegramApp(engine, FakeBot())
    dispatcher = build_dispatcher(app)
    assert isinstance(dispatcher, Dispatcher)


def test_start_from_stranger_goes_out_through_aiogram(engine):
    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(9999, "/start")))
    assert len(bot.calls) == 1
    call = bot.calls[0]
    assert call["method"] == "send_message"
    assert call["chat_id"] == 9999
    assert "كود الدعوة" in call["text"]
    assert call["kwargs"]["parse_mode"] == ParseMode.HTML


def test_admin_menu_has_inline_keyboard(engine):
    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    call = bot.calls[-1]
    assert "أهلاً" in call["text"]
    assert isinstance(call["kwargs"]["reply_markup"], InlineKeyboardMarkup)


def test_callback_edits_the_original_message(engine):
    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    bot.calls.clear()
    run(app.on_callback(make_callback(ADMIN_ID, "menu:help", message_id=33)))
    call = bot.calls[0]
    assert call["method"] == "edit_message_text"
    assert call["message_id"] == 33
    assert "إزاي تشغّل البوت" in call["text"]


def test_student_callback_for_admin_action_is_refused(engine):
    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    run(app.on_message(make_message(ADMIN_ID, "/openjoin on")))
    run(app.on_message(make_message(STUDENT_ID, "/start")))
    bot.calls.clear()
    run(app.on_callback(make_callback(STUDENT_ID, "res:menu")))
    assert ADMIN_ONLY_MESSAGE in bot.calls[0]["text"]


def test_document_without_downloadable_text_is_reported(engine):
    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    run(app.on_message(make_message(ADMIN_ID, "/newquiz")))
    document = Document(file_id="doc-1", file_unique_id="u-1", file_name="quiz.json", mime_type="application/json", file_size=120)
    bot.calls.clear()
    run(app.on_message(make_message(ADMIN_ID, "", document=document)))
    assert "مش قادر أقرا الملف" in bot.calls[0]["text"]


def test_file_id_attachment_is_sent_back_as_a_document(engine):
    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    subject = engine.db.add_subject("القانون الإداري")
    engine.db.add_file(subject["id"], "محاضرة 1", "FILE-ID-1", "lec1.pdf", "application/pdf", 100, ADMIN_ID)
    run(app.on_message(make_message(ADMIN_ID, "/openjoin on")))
    run(app.on_message(make_message(STUDENT_ID, "/start")))
    file_id = engine.db.list_files(subject["id"])[0]["id"]
    bot.calls.clear()
    run(app.on_callback(make_callback(STUDENT_ID, f"files:send:{file_id}")))
    call = bot.calls[0]
    assert call["method"] == "send_document"
    assert call["document"] == "FILE-ID-1"
    assert "محاضرة 1" in call["kwargs"]["caption"]


class BackupBot(FakeBot):
    """بوت وهمي بينزّل ملف النسخة الاحتياطية اللي اتبعتله."""

    def __init__(self, source):
        super().__init__()
        self.source = source

    async def get_file(self, file_id):
        from types import SimpleNamespace

        return SimpleNamespace(file_path="backups/file.sqlite3")

    async def download_file(self, file_path, destination=None):
        import shutil

        shutil.copyfile(self.source, destination)
        return destination


def test_backup_tick_sends_the_sqlite_file(engine):
    from bot.aiogram_app import backup_tick

    bot = FakeBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    bot.calls.clear()
    run(backup_tick(app))
    call = bot.calls[0]
    assert call["method"] == "send_document"
    assert "نسخة احتياطية" in call["kwargs"]["caption"]
    # النسخة التانية من غير تغيير ما تتبعتش
    bot.calls.clear()
    run(backup_tick(app))
    assert bot.calls == []


def test_forwarded_backup_file_reaches_the_restore_card(engine, tmp_path):
    from aiogram.types import Document

    backup_path = tmp_path / "forwarded.sqlite3"
    engine.db.snapshot(backup_path)

    bot = BackupBot(backup_path)
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    bot.calls.clear()
    document = Document(
        file_id="doc-9",
        file_unique_id="uniq-9",
        file_name="backup-20261209-1900-auto.sqlite3",
        mime_type="application/octet-stream",
        file_size=backup_path.stat().st_size,
    )
    run(app.on_message(make_message(ADMIN_ID, "", document=document)))
    call = bot.calls[0]
    assert "استرجاع نسخة احتياطية" in call["text"]
    markup = call["kwargs"]["reply_markup"]
    data = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert "restore:yes" in data
    # الملف اتنزّل فعلاً على القرص
    uploads = list((tmp_path / "tmp" / "uploads").glob("*.sqlite3"))
    assert uploads


class ProfileBot(FakeBot):
    """بوت وهمي بيسجّل نداءات البروفايل كمان."""

    async def set_my_name(self, name):
        self.calls.append({"method": "set_my_name", "name": name})

    async def set_my_short_description(self, short_description):
        self.calls.append({"method": "set_my_short_description", "text": short_description})

    async def set_my_description(self, description):
        self.calls.append({"method": "set_my_description", "text": description})

    async def set_my_commands(self, commands, scope=None):
        self.calls.append({"method": "set_my_commands", "commands": commands, "scope": scope})


def test_setprofile_applies_the_copy_through_the_api(engine):
    from bot import profile

    bot = ProfileBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    bot.calls.clear()
    run(app.on_message(make_message(ADMIN_ID, "/setprofile")))

    methods = [call["method"] for call in bot.calls]
    assert methods[:4] == [
        "set_my_name",
        "set_my_short_description",
        "set_my_description",
        "set_my_commands",
    ]
    assert bot.calls[0]["name"] == profile.NAME
    assert bot.calls[1]["text"] == profile.SHORT_DESCRIPTION
    assert bot.calls[2]["text"] == profile.DESCRIPTION
    student_commands = [c.command for c in bot.calls[3]["commands"]]
    assert student_commands == [command for command, _ in profile.STUDENT_COMMANDS]
    assert any(call["method"] == "set_my_commands" and call["scope"] is not None for call in bot.calls)
    final = bot.calls[-1]
    assert final["method"] == "send_message"
    assert "البروفايل اتظبط" in final["text"]
    assert "BotFather" in final["text"]


def test_setprofile_reports_api_failure(engine):
    class BrokenBot(ProfileBot):
        async def set_my_name(self, name):
            raise RuntimeError("Bad Request: NAME_INVALID")

    bot = BrokenBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(ADMIN_ID, "/start")))
    bot.calls.clear()
    run(app.on_message(make_message(ADMIN_ID, "/setprofile")))
    assert bot.calls[-1]["method"] == "send_message"
    assert "NAME_INVALID" in bot.calls[-1]["text"]


def test_bootstrap_admin_gets_the_admin_command_list(tmp_path):
    from bot.db import Database
    from bot.engine import BotEngine

    engine = BotEngine(Database(tmp_path / "boot.sqlite3"), admin_ids=(), storage_dir=tmp_path / "tmp")
    bot = ProfileBot()
    app = TelegramApp(engine, bot)
    run(app.on_message(make_message(5001, "/start")))
    assert any("بقيت مشرف" in call.get("text", "") for call in bot.calls if call["method"] == "send_message")
    admin_scopes = [call for call in bot.calls if call["method"] == "set_my_commands" and call["scope"] is not None]
    assert admin_scopes, "لازم قائمة أوامر المشرف تتظبط بعد الترقية التلقائية"
    assert engine.admin_list_dirty is False
