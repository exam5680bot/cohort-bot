FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/data/bot.sqlite3 \
    STORAGE_DIR=/data/tmp

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot
COPY scripts ./scripts
COPY docs ./docs
COPY examples ./examples
COPY README.md ./
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && useradd --create-home --shell /usr/sbin/nologin botuser \
    && mkdir -p /data/tmp \
    && chown -R botuser:botuser /data /app

# بيبدأ كـ root بس علشان يظبط ملكية الـ Volume، والبوت نفسه بيشتغل بـ botuser.
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
