"""تجميع البوت من الإعدادات — بيستخدمه وضع الاستقبال على السيرفر (webhook).

نفس المحرك ونفس طبقة تيليجرام اللي في aiogram_app.py، الفرق الوحيد إن
التحديثات بتيجي من طلب HTTP بدل long polling.
"""
from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties

from .aiogram_app import TelegramApp, build_dispatcher
from .config import Config
from .db import Database
from .dbconn import TursoConn
from .engine import BotEngine

logger = logging.getLogger(__name__)


def open_database(config: Config) -> Database:
    """قاعدة البيانات: Turso لو DB_URL متظبط، وإلا ملف SQLite محلي."""
    if config.db_url:
        return Database(conn=TursoConn(config.db_url, config.db_token))
    return Database(config.db_path)


class AppState:
    """كل حاجة البوت محتاجها في العملية الواحدة (بتتبني مرة وتفضل للطلبات اللي بعدها)."""

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or Config.from_env()
        token = self.config.require_token()
        self.db = open_database(self.config)
        self.engine = BotEngine(
            self.db,
            admin_ids=self.config.admin_ids,
            storage_dir=self.config.storage_dir,
            timezone=self.config.timezone,
            backup_keep=self.config.backup_keep,
        )
        self.bot = Bot(token, default=DefaultBotProperties(parse_mode=None))
        self.telegram = TelegramApp(self.engine, self.bot)
        self.dispatcher = build_dispatcher(self.telegram)

    async def close(self) -> None:
        try:
            await self.bot.session.close()
        finally:
            self.db.close()
