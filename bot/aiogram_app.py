"""طبقة تيليجرام (aiogram 3): تحويل بسيط حوالين المحرك، ومفيش منطق هنا."""
from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from .config import Config
from .db import Database
from .engine import Attachment, BotEngine, Button, Doc, Incoming, Outgoing
from .health import start_health_server
from .profile import ADMIN_EXTRA_COMMANDS as ADMIN_EXTRA_COPY
from .profile import DESCRIPTION, NAME, SHORT_DESCRIPTION, STUDENT_COMMANDS as STUDENT_COPY

logger = logging.getLogger(__name__)

MAX_DOC_BYTES = 512 * 1024
TEXT_SUFFIXES = (".json", ".txt")
BACKUP_SUFFIXES = (".sqlite3", ".sqlite", ".db")
MAX_BACKUP_BYTES = 20 * 1024 * 1024  # حد تيليجرام لتنزيل ملف من البوت


def build_keyboard(rows: list[list[Button]]) -> InlineKeyboardMarkup | None:
    if not rows:
        return None
    keyboard = []
    for row in rows:
        line = []
        for button in row:
            if button.url:
                line.append(InlineKeyboardButton(text=button.text, url=button.url))
            elif button.data:
                line.append(InlineKeyboardButton(text=button.text, callback_data=button.data))
            else:
                line.append(InlineKeyboardButton(text=button.text, callback_data="menu:main"))
        keyboard.append(line)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


class TelegramApp:
    """بيربط المحرك بتليجرام. أي بوت بيتحط هنا لازم يبقى فيه send_message / edit_message_text / send_document."""

    def __init__(self, engine: BotEngine, bot: Any):
        self.engine = engine
        self.bot = bot
        self.upload_dir = Path(engine.storage_dir) / "uploads"

    # ------------------------------------------------------------ incoming
    async def _read_document_text(self, document) -> str | None:
        name = (document.file_name or "").lower()
        if not name.endswith(TEXT_SUFFIXES):
            return None
        if document.file_size and document.file_size > MAX_DOC_BYTES:
            return None
        try:
            file = await self.bot.get_file(document.file_id)
            stream = await self.bot.download_file(file.file_path)
            data = stream.read()
            if isinstance(data, bytes):
                return data.decode("utf-8", errors="replace")
            return str(data)
        except Exception:  # noqa: BLE001 - لو التحميل فشل بنكمل من غير نص
            logger.warning("مش قادر أحمّل الملف %s", document.file_name, exc_info=True)
            return None

    async def _download_document(self, document) -> str | None:
        """بينزّل ملف (زي النسخة الاحتياطية) على القرص ويرجّع مساره."""
        if document.file_size and document.file_size > MAX_BACKUP_BYTES:
            return None
        try:
            file = await self.bot.get_file(document.file_id)
            self.upload_dir.mkdir(parents=True, exist_ok=True)
            safe_name = Path(document.file_name or "upload.sqlite3").name
            dest = self.upload_dir / f"{uuid.uuid4().hex}-{safe_name}"
            await self.bot.download_file(file.file_path, destination=dest)
            return str(dest)
        except Exception:  # noqa: BLE001
            logger.warning("مش قادر أنزّل الملف %s", document.file_name, exc_info=True)
            return None

    async def _incoming_from_message(self, message: Message) -> Incoming:
        document = None
        if message.document is not None:
            raw = message.document
            name = (raw.file_name or "").lower()
            local_path = None
            if name.endswith(BACKUP_SUFFIXES):
                local_path = await self._download_document(raw)
            document = Doc(
                file_id=raw.file_id,
                file_name=raw.file_name or "",
                mime_type=raw.mime_type or "",
                size=raw.file_size or 0,
                text=None if local_path else await self._read_document_text(raw),
                local_path=local_path,
            )
        sender = message.from_user
        return Incoming(
            kind="message",
            user_id=sender.id if sender else message.chat.id,
            chat_id=message.chat.id,
            text=message.text or message.caption or "",
            username=sender.username if sender and sender.username else "",
            full_name=(sender.full_name if sender else "") or "",
            message_id=message.message_id,
            document=document,
        )

    # ------------------------------------------------------------ handlers
    async def on_message(self, message: Message) -> None:
        incoming = await self._incoming_from_message(message)
        await self.deliver(self.engine.handle(incoming))
        if self.engine.admin_list_dirty:
            self.engine.admin_list_dirty = False
            try:
                await apply_command_lists(self.bot, self.engine.all_admin_ids())
            except Exception:  # noqa: BLE001 - قائمة الأوامر مش حاجة توقف البوت
                logger.warning("مش قادر أظبط قائمة أوامر المشرف", exc_info=True)

    async def on_callback(self, query: CallbackQuery) -> None:
        try:
            if query.message is None:
                await query.answer("الرسالة دي مش متاحة.")
                return
            sender = query.from_user
            incoming = Incoming(
                kind="callback",
                user_id=sender.id,
                chat_id=query.message.chat.id,
                callback_data=query.data or "",
                message_id=query.message.message_id,
                username=sender.username or "",
                full_name=sender.full_name or "",
            )
            await self.deliver(self.engine.handle(incoming))
        finally:
            try:
                await query.answer()
            except Exception:  # noqa: BLE001 - الزرار ممكن يبقى قديم
                logger.debug("callback answer failed", exc_info=True)

    # ------------------------------------------------------------- sending
    async def deliver(self, outs: list[Outgoing]) -> None:
        for out in outs:
            try:
                await self.send(out)
            except Exception:  # noqa: BLE001
                logger.exception("فشل إرسال رد على الشات %s", out.chat_id)

    async def send(self, out: Outgoing) -> None:
        if out.effect == "set_profile":
            await self._apply_profile(out)
            return
        markup = build_keyboard(out.rows)
        parse_mode = ParseMode.HTML if out.parse_mode == "HTML" else None
        if out.document is not None:
            await self._send_document(out, markup, parse_mode)
            return
        if not out.text:
            return
        if out.edit_message_id:
            try:
                await self.bot.edit_message_text(
                    text=out.text,
                    chat_id=out.chat_id,
                    message_id=out.edit_message_id,
                    reply_markup=markup,
                    parse_mode=parse_mode,
                )
                return
            except Exception:  # noqa: BLE001 - الرسالة مش بتتعدل، نرسل جديدة
                logger.debug("edit failed, sending a new message", exc_info=True)
        await self.bot.send_message(
            chat_id=out.chat_id, text=out.text, reply_markup=markup, parse_mode=parse_mode
        )

    async def _apply_profile(self, out: Outgoing) -> None:
        """أمر /setprofile: بيطبّق البروفايل ويرد على المشرف بالنتيجة."""
        try:
            done = await apply_profile(self.bot, self.engine.all_admin_ids())
        except Exception as exc:  # noqa: BLE001 - بنقول للمشرف السبب بدل ما نرميه
            logger.warning("فشل ظبط البروفايل", exc_info=True)
            await self.bot.send_message(
                chat_id=out.chat_id,
                text=f"⚠️ مش قادر أظبط البروفايل: {type(exc).__name__}: {exc}",
                reply_markup=build_keyboard(out.rows),
                parse_mode=ParseMode.HTML,
            )
            return
        await self.bot.send_message(
            chat_id=out.chat_id,
            text=(
                "✅ <b>البروفايل اتظبط</b>\n"
                + "\n".join(f"• {item}" for item in done)
                + "\n\nصورة البروفايل مش بتتظبط من الـ API — "
                "روح لـ @BotFather → /setuserpic وابعت الصورة."
            ),
            reply_markup=build_keyboard(out.rows),
            parse_mode=ParseMode.HTML,
        )

    async def _send_document(self, out: Outgoing, markup, parse_mode) -> None:
        document: Attachment = out.document  # type: ignore[assignment]
        payload = FSInputFile(document.value, filename=document.filename or None) if document.kind == "path" else document.value
        await self.bot.send_document(
            chat_id=out.chat_id,
            document=payload,
            caption=out.text or None,
            reply_markup=markup,
            parse_mode=parse_mode,
        )


STUDENT_COMMANDS = [BotCommand(command=command, description=description) for command, description in STUDENT_COPY]

ADMIN_EXTRA_COMMANDS = [
    BotCommand(command=command, description=description) for command, description in ADMIN_EXTRA_COPY
]


def admin_commands() -> list[BotCommand]:
    return STUDENT_COMMANDS + ADMIN_EXTRA_COMMANDS


async def apply_profile(bot, admin_ids=()) -> list[str]:
    """بيطبّق كوبي البروفايل على تيليجرام من جوه البوت (الاسم، الوصف، الأوامر).

    بيرجّع قائمة بالحاجات اللي نجحت، وأي فشل بيترمي زي ما هو.
    صورة البروفايل مش بتتظبط من هنا — دي من BotFather بـ /setuserpic.
    """
    done = []
    await bot.set_my_name(name=NAME)
    done.append("الاسم")
    await bot.set_my_short_description(short_description=SHORT_DESCRIPTION)
    done.append("الوصف القصير")
    await bot.set_my_description(description=DESCRIPTION)
    done.append("الوصف")
    await apply_command_lists(bot, admin_ids)
    done.append("قائمة الأوامر")
    return done


async def apply_command_lists(bot, admin_ids) -> None:
    """قائمة أوامر للطلاب، وقائمة أوسع في شات كل مشرف."""
    from aiogram.types import BotCommandScopeChat, BotCommandScopeDefault

    await bot.set_my_commands(STUDENT_COMMANDS, scope=BotCommandScopeDefault())
    for admin_id in admin_ids:
        try:
            await bot.set_my_commands(admin_commands(), scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception:  # noqa: BLE001 - المشرف ممكن ما يكونش فتح شات مع البوت لسه
            logger.warning("مش قادر أظبط أوامر المشرف %s", admin_id, exc_info=True)


def build_dispatcher(app: TelegramApp) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.message.register(app.on_message)
    dispatcher.callback_query.register(app.on_callback)
    return dispatcher


async def run(config: Config | None = None) -> None:
    config = config or Config.from_env()
    token = config.require_token()
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    db = Database(config.db_path)
    engine = BotEngine(
        db,
        admin_ids=config.admin_ids,
        storage_dir=config.storage_dir,
        timezone=config.timezone,
        backup_keep=config.backup_keep,
    )
    bot = Bot(token, default=DefaultBotProperties(parse_mode=None))
    app = TelegramApp(engine, bot)
    dispatcher = build_dispatcher(app)
    if config.health_port:
        start_health_server(config.health_port)
    backup_task = asyncio.create_task(backup_loop(app, config.backup_interval_minutes))
    try:
        await apply_command_lists(bot, config.admin_ids)
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info(
            "البوت شغال... (نسخة احتياطية كل %s دقيقة) | مشرفين متظبطين: %s",
            config.backup_interval_minutes,
            ", ".join(str(i) for i in config.admin_ids) or "مفيش — أول واحد يكلّم البوت هيبقى مشرف",
        )
        await dispatcher.start_polling(bot)
    finally:
        backup_task.cancel()
        await bot.session.close()
        db.close()


async def backup_tick(app: TelegramApp) -> None:
    """دورة واحدة من النسخ الاحتياطي (بتتنادى من المؤقت، وبتتختبر لوحدها)."""
    await app.deliver(app.engine.auto_backup())


async def backup_loop(app: TelegramApp, interval_minutes: int) -> None:
    """بيبعت نسخة احتياطية للمشرفين على تيليجرام كل فترة، من غير ما يكرر نسخة ما اتغيرتش."""
    interval = max(5, int(interval_minutes)) * 60
    while True:
        try:
            await asyncio.sleep(interval)
            await backup_tick(app)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - النسخ الاحتياطي ما ينفعش يوقّف البوت
            logger.exception("النسخة الاحتياطية التلقائية فشلت")


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
