"""إعدادات البوت من متغيرات البيئة."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: str | Path = ".env") -> None:
    """يقرا ملف .env لو موجود، من غير مكتبات زيادة. مش بيغطي متغيرات البيئة الحقيقية."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _parse_admin_ids(raw: str) -> tuple[int, ...]:
    ids = []
    for chunk in raw.replace(";", ",").replace(" ", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if not chunk.lstrip("-").isdigit():
            raise ValueError(f"ADMIN_IDS فيه قيمة مش رقم: {chunk!r}")
        ids.append(int(chunk))
    return tuple(ids)


@dataclass
class Config:
    token: str = ""
    admin_ids: tuple[int, ...] = ()
    db_path: str = "data/bot.sqlite3"
    db_url: str = ""
    db_token: str = ""
    mode: str = "polling"
    webhook_secret: str = ""
    cron_secret: str = ""
    storage_dir: str = "data/tmp"
    timezone: str = "Africa/Cairo"
    health_port: int | None = None
    log_level: str = "INFO"
    backup_interval_minutes: int = 60
    backup_keep: int = 5

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Config":
        if env is None:
            load_dotenv()
        env = os.environ if env is None else env
        port = env.get("PORT", "").strip()
        interval = env.get("BACKUP_INTERVAL_MINUTES", "").strip()
        keep = env.get("BACKUP_KEEP", "").strip()
        return cls(
            token=env.get("BOT_TOKEN", "").strip(),
            admin_ids=_parse_admin_ids(env.get("ADMIN_IDS", "")),
            db_path=env.get("DB_PATH", "data/bot.sqlite3").strip(),
            db_url=env.get("DB_URL", "").strip(),
            db_token=env.get("DB_TOKEN", "").strip(),
            mode=(env.get("BOT_MODE", "polling").strip().lower() or "polling"),
            webhook_secret=env.get("WEBHOOK_SECRET", "").strip(),
            cron_secret=env.get("CRON_SECRET", "").strip(),
            storage_dir=env.get("STORAGE_DIR", "data/tmp").strip(),
            timezone=env.get("BOT_TIMEZONE", "Africa/Cairo").strip() or "Africa/Cairo",
            health_port=int(port) if port.isdigit() else None,
            log_level=env.get("LOG_LEVEL", "INFO").strip() or "INFO",
            backup_interval_minutes=max(5, int(interval)) if interval.isdigit() else 60,
            backup_keep=max(1, int(keep)) if keep.isdigit() else 5,
        )

    def require_token(self) -> str:
        if not self.token:
            raise SystemExit(
                "مفيش توكن. حط BOT_TOKEN في متغيرات البيئة (شوف README)."
            )
        if not self.admin_ids:
            # مش خطأ: أول واحد يكلّم البوت بيبقى مشرف تلقائياً (شوف README).
            import logging

            logging.getLogger(__name__).warning(
                "ADMIN_IDS فاضي: أول واحد يبعت رسالة للبوت هيبقى مشرف تلقائياً. "
                "بعد ما تعرف رقمك من /id حطه في ADMIN_IDS عشان تثبّت المشرفين."
            )
        return self.token
