#!/bin/sh
# Точка входа контейнера «Мой день» (Notific).
#
# Веб-сервис (RUN_MIGRATIONS=1): применяет миграции, собирает статику, включает
# WAL для SQLite и создаёт VAPID-ключи (если их ещё нет). Планировщик
# (RUN_MIGRATIONS не задан) просто запускает свою команду.
set -e

DATA_DIR="$(dirname "${SQLITE_PATH:-/app/data/db.sqlite3}")"
mkdir -p "$DATA_DIR"

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  echo "[entrypoint] Применяю миграции..."
  python manage.py migrate --noinput

  echo "[entrypoint] Собираю статику..."
  python manage.py collectstatic --noinput --verbosity 0

  # WAL позволяет читать базу во время записи — сайт и планировщик работают
  # с одним файлом SQLite. Режим сохраняется в самом файле базы.
  python - <<'PY'
import os
import sqlite3

path = os.environ.get('SQLITE_PATH') or '/app/data/db.sqlite3'
try:
    con = sqlite3.connect(path)
    mode = con.execute('PRAGMA journal_mode=WAL;').fetchone()
    con.close()
    print(f'[entrypoint] SQLite journal_mode={mode[0] if mode else "?"}')
except sqlite3.Error as exc:
    print(f'[entrypoint] Не удалось включить WAL: {exc}')
PY

  # Ключи создаются один раз и лежат на volume рядом с базой. Если ключи заданы
  # через VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY, файл не нужен.
  if [ -z "${VAPID_PRIVATE_KEY:-}" ]; then
    echo "[entrypoint] Проверяю VAPID-ключи..."
    python manage.py generate_vapid_keys
  fi
fi

exec "$@"
