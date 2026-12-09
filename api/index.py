"""مدخل Vercel: استقبال تحديثات تيليجرام على webhook + health + مهمة النسخ اليومية.

- POST /api/webhook  : تيليجرام بيبعت التحديثات هنا (بتتأكد من الهيدر السري).
- GET  /api/health   : فحص سريع إن الخدمة شغالة.
- GET  /api/cron/backup : بينادي عليه Vercel Cron مرة في اليوم.
"""
from __future__ import annotations

import hmac
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram.types import Update  # noqa: E402
from fastapi import FastAPI, Request, Response  # noqa: E402

from bot.aiogram_app import backup_tick  # noqa: E402
from bot.app import AppState  # noqa: E402

logger = logging.getLogger(__name__)
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))

app = FastAPI()
_state: dict[str, AppState] = {}


def state() -> AppState:
    if "app" not in _state:
        _state["app"] = AppState()
    return _state["app"]


def _header_ok(value: str | None, expected: str) -> bool:
    if not expected:
        return False
    return bool(value) and hmac.compare_digest(value or "", expected)


@app.get("/api/health")
async def health() -> Response:
    return Response("ok", media_type="text/plain")


@app.post("/api/webhook")
async def webhook(request: Request) -> Response:
    current = state()
    secret = current.config.webhook_secret
    if not _header_ok(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), secret):
        return Response("unauthorized", status_code=401)
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - تحديث مش صالح ما ينفعش يوقع الخدمة
        return Response("bad request", status_code=400)
    try:
        update = Update.model_validate(payload, context={"bot": current.bot})
        await current.dispatcher.feed_update(current.bot, update)
        if current.engine.admin_list_dirty:
            current.engine.admin_list_dirty = False
            from bot.aiogram_app import apply_command_lists

            try:
                await apply_command_lists(current.bot, current.engine.all_admin_ids())
            except Exception:  # noqa: BLE001
                logger.warning("مش قادر أظبط قائمة أوامر المشرف", exc_info=True)
    except Exception:  # noqa: BLE001 - نرجّع 200 عشان تيليجرام ما يعيدش المحاولة للأبد
        logger.exception("فشل في معالجة تحديث")
    return Response("ok")


@app.get("/api/cron/backup")
async def cron_backup(request: Request) -> Response:
    current = state()
    expected = current.config.cron_secret or os.environ.get("CRON_SECRET", "")
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not _header_ok(token, expected):
        return Response("unauthorized", status_code=401)
    try:
        await backup_tick(current.telegram)
    except Exception:  # noqa: BLE001
        logger.exception("النسخة الاحتياطية اليومية فشلت")
        return Response("failed", status_code=500)
    return Response("ok")
