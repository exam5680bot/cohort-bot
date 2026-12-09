#!/bin/sh
# بيبدأ كـ root، يظبط ملكية مجلد البيانات (الـ Volume بييجي ملك root)، وبعدين يشغّل البوت كمستخدم عادي.
set -e

if [ "$(id -u)" = "0" ]; then
    : "${DB_PATH:=/data/bot.sqlite3}"
    : "${STORAGE_DIR:=/data/tmp}"
    export DB_PATH STORAGE_DIR
    mkdir -p "$(dirname "$DB_PATH")" "$STORAGE_DIR"
    chown -R botuser:botuser "$(dirname "$DB_PATH")" "$STORAGE_DIR" 2>/dev/null || true
    exec su -s /bin/sh botuser -c 'exec python -m bot'
fi

exec python -m bot
