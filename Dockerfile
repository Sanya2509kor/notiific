# Мой день (Notific) — образ приложения (Django + gunicorn + WhiteNoise).
# Планировщик напоминаний запускается из этого же образа (см. docker-compose.yml).
#
# Сборка:  docker compose build   (или docker build -t notiific .)

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_DEBUG=False

WORKDIR /app

# Сначала только зависимости — этот слой кэшируется, пока не менялся requirements.txt.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Точка входа (снимаем возможные CRLF с Windows), права на каталог данных
# и непривилегированный пользователь.
RUN sed -i 's/\r$//' /app/docker-entrypoint.sh \
    && chmod +x /app/docker-entrypoint.sh \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /app/data /app/staticfiles \
    && chown -R app:app /app/data /app/staticfiles

USER app

# Внутри контейнера gunicorn слушает 8000; наружу в docker-compose проброшен порт 8013.
EXPOSE 8000

# Здесь хранятся база SQLite (db.sqlite3) и VAPID-ключи (.vapid_keys.json).
VOLUME ["/app/data"]

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "notiific.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "2", \
     "--threads", "4", \
     "--timeout", "60", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
