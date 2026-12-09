"""تسجيل الـ webhook عند تيليجرام (بيتشتغل مرة واحدة بعد النشر).

    BOT_TOKEN=... WEBHOOK_URL=https://<app>.vercel.app/api/webhook \
    WEBHOOK_SECRET=<نفس القيمة اللي في Vercel> python scripts/set_webhook.py

ولإلغاؤه: زوّد --delete
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram import Bot  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="تسجيل webhook تيليجرام")
    parser.add_argument("--delete", action="store_true", help="إلغاء الـ webhook بدل تسجيله")
    args = parser.parse_args()

    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        print("مفيش BOT_TOKEN في البيئة.", file=sys.stderr)
        return 2
    bot = Bot(token)
    try:
        if args.delete:
            await bot.delete_webhook(drop_pending_updates=False)
            print("اتلغى الـ webhook.")
            return 0
        url = os.environ.get("WEBHOOK_URL", "").strip()
        secret = os.environ.get("WEBHOOK_SECRET", "").strip()
        if not url or not secret:
            print("محتاج WEBHOOK_URL و WEBHOOK_SECRET.", file=sys.stderr)
            return 2
        await bot.set_webhook(
            url=url,
            secret_token=secret,
            drop_pending_updates=True,
            allowed_updates=["message", "callback_query"],
        )
        info = await bot.get_webhook_info()
        print(f"اتسجل: {info.url}")
        print(f"تحديثات مستنية: {info.pending_update_count}")
        print(f"آخر خطأ: {info.last_error_message or 'مفيش'}")
        return 0
    finally:
        await bot.session.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
