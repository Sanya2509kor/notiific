# Мой день (Notific) — ежедневник с PWA и push-напоминаниями

Веб-приложение на Django: записывайте планы на любой день, получайте push-уведомления
заранее и в срок, а если задача ещё не начата — приложение будет напоминать о ней
снова и снова (по умолчанию каждые 10 минут), пока вы не нажмёте «Начинаю» или «Готово».

## Возможности

- **Мой день** — список задач на выбранный день (сегодня или любой другой), быстрая
  добавка, отметка «Начинаю» / «Готово» / «Вернуть в план», перенос и отложить напоминание.
- **Гибкие напоминания** для каждой задачи:
  - заранее — за 5/10/15/30 минут, 1/2 часа, 1 день (или без раннего напоминания);
  - в срок («Пора выполнять»);
  - повтор каждые N минут (5/10/15/20/30/60 или своё значение), пока задача не взята в работу;
  - «Отложить на 10 минут» — разово перенести ближайшее напоминание.
- **Повторяющиеся планы** — каждый день, по будням (Пн–Пт), раз в неделю или раз в месяц.
  Каждое повторение — обычный план на свой день: его можно отдельно выполнить, перенести
  или удалить (только этот день или все повторения). Невыполненные вчерашние повторения
  помечаются как «Пропущено» и больше не напоминают о себе.
- **Пачки дел** — отдельный раздел для именованных списков повторяющихся заданий
  («Утренняя рутина», «Планы на работу» и т. п.). У пачки общее повторение и первый день,
  а у каждого задания внутри — своё название, время, заметка, приоритет и напоминания.
  В выбранном ритме задания пачки появляются в ежедневнике и присылают push-уведомления;
  в пачке можно добавлять, редактировать и удалять задания, менять повторение всей пачки
  (расписание пересчитается, выполненные и начатые дела сохранятся) или убрать отдельное
  задание из пачки через «Не повторяется». Отдельные повторяющиеся планы, созданные вне
  пачек, показаны на странице «Пачки» в блоке «Отдельные повторяющиеся планы».
- **Задачи на весь день** (без времени) — напоминание в заданное в настройках время (по умолчанию 09:00).
- **Тихие часы** (по умолчанию 23:00–08:00) — повторные напоминания, попавшие на ночь,
  переносятся на утро; первое «в срок» уведомление приходит как обычно.
- **Календарь** — месяц целиком, точки и события по дням, переход к любому дню.
- **Все планы** — вкладки «Впереди», «Просроченные», «Выполненные», «Все», поиск по названию и заметкам.
- **PWA**: устанавливается на телефон и компьютер (Android, iOS, Windows, macOS),
  работает офлайн-оболочка, тёмная и светлая темы, адаптивная вёрстка.
- **Push-уведомления** с кнопками «Начинаю» и «Готово» прямо из уведомления
  (Web Push + VAPID, работает без сторонних сервисов). Если push недоступен
  (например, сайт открыт по HTTP не на localhost), приложение показывает
  уведомления внутри открытой вкладки.
- Регистрация по логину или email, настройки по умолчанию, демо-аккаунт.

## Быстрый старт (Windows)

Требуется Python 3.10+.

```bat
cd "D:\проекты сайты\notiific"
python -m pip install -r requirements.txt
python -X utf8 manage.py migrate
python -X utf8 manage.py seed_demo
start.bat
```

`start.bat` открывает два окна и браузер:

1. **Сайт** — `python manage.py runserver 127.0.0.1:8000` → http://127.0.0.1:8000/
2. **Планировщик напоминаний** — `python manage.py run_reminders --interval 15`

> Важно: сайт и планировщик — два отдельных процесса. Без запущенного планировщика
> сайт работает, но уведомления не отправляются. Для проверки без постоянного процесса
> можно один раз выполнить `python -X utf8 manage.py process_reminders`.

Демо-аккаунт: логин **demo**, пароль **demo12345**
(пересоздать примеры планов: `python -X utf8 manage.py seed_demo --reset`).

## Как это работает

1. При создании задачи рассчитывается первое уведомление:
   - если время «заранее» ещё впереди — сначала придёт уведомление «Через 15 минут: …»;
   - если «заранее» уже прошло, а срок нет — уведомление «Пора выполнять: …» в срок;
   - если срок уже прошёл — напоминание придёт сразу же.
2. После каждого уведомления планировщик (`run_reminders`) назначает следующее:
   - после «заранее» → «в срок»;
   - после «в срок» / повтора / отложенного → снова повтор через `repeat_interval` минут
     от момента отправки (с учётом тихих часов).
3. Как только задача переведена в «Начинаю» или «Готово» (на сайте или кнопкой в push),
   повторы прекращаются. Возврат в «Запланировано» запускает расписание заново.
4. Push отправляется на все активные подписки браузеров пользователя. Если push-сервис
   отвечает 404/410 (подписка отозвана), она удаляется; после 8 ошибок подряд — отключается.

### Команды управления

| Команда | Назначение |
| --- | --- |
| `python -X utf8 manage.py run_reminders [--interval 15] [--once]` | Фоновый планировщик (цикл) |
| `python -X utf8 manage.py process_reminders` | Один проход отправки напоминаний (для cron) |
| `python -X utf8 manage.py generate_vapid_keys [--force]` | Создать/пересоздать VAPID-ключи в `.vapid_keys.json` |
| `python -X utf8 manage.py seed_demo [--reset]` | Демо-аккаунт с примерами |
| `python -X utf8 manage.py test daybook` | Тесты (199 тестов) |

## Push-уведомления: требования

- **HTTPS обязателен** для настоящего Web Push, кроме `http://localhost` и `http://127.0.0.1` —
  на этих адресах всё работает сразу, без настройки сертификатов.
- Уведомления приходят с кнопками **«Начинаю»** и **«Готово»**; нажатие обрабатывается
  сервис-воркером (`/sw.js`) через `POST /api/push/action/` с персональным токеном.
- **Android (Chrome/Edge/Firefox)**: разрешите уведомления в настройках сайта — push работает
  и без установки, а после установки PWA («Установить приложение») тем более.
- **iPhone/iPad (iOS 16.4+)**: push работают **только для установленной PWA** —
  Safari → «Поделиться» → «На экран „Домой“», затем откройте приложение с иконки
  и включите уведомления в «Настройках».
- **Windows/macOS (Chrome, Edge, Firefox)**: работает в браузере и в установленном приложении.
- Проверить доставку можно кнопкой «Отправить тестовое уведомление» в настройках.
- Если push недоступен, сайт не молчит: пока вкладка открыта, уведомления показываются
  локально (опрос `/api/feed/` каждые 20 секунд).

VAPID-ключи создаются автоматически при первом запуске (`.vapid_keys.json`) или командой
`generate_vapid_keys`. Публичный ключ раздаётся клиенту, приватный — секрет; в продакшене
задайте оба через переменные окружения `VAPID_PUBLIC_KEY` и `VAPID_PRIVATE_KEY`.

## Настройки (.env)

Скопируйте `.env.example` в `.env` и поправьте под себя. Основные переменные:
`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`,
`DJANGO_SECURE_COOKIES`, `TIME_ZONE`, `VAPID_SUBJECT`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`,
`REMINDER_TICK_SECONDS`, а для Docker ещё `APP_PORT` и `APP_BIND`.

## Деплой на сервер (Docker)

Проект собирается в один образ, а `docker-compose.yml` запускает из него два сервиса:

| Сервис | Назначение |
| --- | --- |
| `web` | gunicorn + WhiteNoise, сайт на порту **8013** (внутри контейнера 8000) |
| `scheduler` | `python manage.py run_reminders` — фоновый планировщик напоминаний (**один экземпляр**) |

База SQLite (`db.sqlite3`) и VAPID-ключи (`.vapid_keys.json`) лежат в именованном volume
`notiific_data` (каталог `/app/data` внутри контейнера) и сохраняются при пересборке,
обновлении и перезапуске контейнеров. Исходники, `.env`, локальная база и ключи в образ
не попадают (`.dockerignore`).

### Первый запуск на сервере

Нужен Docker с плагином Compose (`docker compose version`). Скопируйте каталог проекта на
сервер (без `venv/`, `db.sqlite3`, `.env`, `.vapid_keys.json`, `staticfiles/`), затем в
каталоге проекта:

```bash
cp .env.example .env
nano .env
```

Для сервера в `.env` обязательно поменяйте:

```dotenv
# python3 -c "import secrets; print(secrets.token_urlsafe(50))"
DJANGO_SECRET_KEY=<длинная случайная строка>
DJANGO_DEBUG=False
# домен и/или IP сервера через запятую
DJANGO_ALLOWED_HOSTS=notific.example.ru,85.12.34.56
# если сайт открывается по HTTPS
DJANGO_CSRF_TRUSTED_ORIGINS=https://notific.example.ru
TIME_ZONE=Europe/Moscow
APP_PORT=8013
APP_BIND=0.0.0.0
```

Запуск:

```bash
docker compose up -d --build
docker compose ps
```

Сайт откроется по адресу `http://<IP сервера>:8013/`. При первом старте сервис `web` сам
применит миграции, соберёт статику, включит WAL для SQLite и создаст VAPID-ключи; после
этого стартует планировщик. Зарегистрируйтесь на сайте (или создайте пользователя командами
ниже).

- Порт **8013** должен быть свободен и открыт в фаерволе сервера. Compose создаёт собственную
  сеть `notiific_default` и не конфликтует с уже запущенными на сервере сайтами и контейнерами.
- Если на сервере уже есть nginx, проксирующий другие сайты, он может проксировать и «Мой день»
  на `http://127.0.0.1:8013`; тогда в `.env` удобно поставить `APP_BIND=127.0.0.1`, чтобы порт
  не был доступен снаружи напрямую.
- Планировщик `scheduler` не масштабируйте (`--scale` не нужен) — он должен работать в одном
  экземпляре.

Полезные команды:

```bash
docker compose logs -f web scheduler          # логи обоих сервисов
docker compose restart web                    # перезапуск
docker compose up -d --build                  # обновление после изменений кода
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py seed_demo            # демо-аккаунт demo / demo12345
docker compose exec web python manage.py generate_vapid_keys --force   # пересоздать ключи
docker compose logs --tail=100 web            # последние 100 строк логов
```

> `generate_vapid_keys --force` создаст новую пару ключей — уже сделанные push-подписки
> перестанут работать, их нужно будет оформить заново в настройках сайта.

Резервная копия базы (volume `notiific_data`):

```bash
# согласованная копия SQLite через встроенный backup API
docker compose exec web python -c "import sqlite3; s=sqlite3.connect('/app/data/db.sqlite3'); d=sqlite3.connect('/app/data/backup.sqlite3'); s.backup(d); d.close(); s.close()"
docker compose cp web:/app/data/backup.sqlite3 ./backup-$(date +%F).sqlite3
docker compose exec web rm /app/data/backup.sqlite3
```

Восстановление из копии (файл заливается в контейнер от имени пользователя приложения,
чтобы база осталась доступна для записи; `cp` напрямую сюда не подходит — файл стал бы
принадлежать root):

```bash
docker compose stop scheduler web
docker compose run --rm --no-deps -T -e RUN_MIGRATIONS=0 web sh -c 'rm -f /app/data/db.sqlite3-wal /app/data/db.sqlite3-shm && cat > /app/data/db.sqlite3' < ./backup-2026-01-01.sqlite3
docker compose start web scheduler
```

VAPID-ключи отдельно копировать не нужно: они лежат в том же volume
(`/app/data/.vapid_keys.json`) и переживают пересборку. Если ключи заданы через
`VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` в `.env`, бэкап файла не требуется.

При желании перенести на сервер текущую локальную базу: после первого запуска выполните
`docker compose stop scheduler web`, затем ту же команду восстановления с файлом `./db.sqlite3`
вместо бэкапа, и `docker compose start web scheduler` (учтите, что push-подписки, сделанные
на localhost, на домене не заработают — подпишитесь заново).

### HTTPS и push-уведомления на сервере

Браузеры разрешают Web Push только на HTTPS-адресах (исключение — `localhost`). Если открывать
сайт как `http://<IP>:8013`, сам сайт и напоминания внутри открытой вкладки работают, но
системные push-уведомления браузер не включит. Для полноценных push поставьте перед контейнером
HTTPS-прокси (nginx + Let's Encrypt, Caddy или Traefik), проксирующий на `127.0.0.1:8013`,
и укажите в `.env`:

```dotenv
DJANGO_ALLOWED_HOSTS=notific.example.ru
DJANGO_CSRF_TRUSTED_ORIGINS=https://notific.example.ru
DJANGO_SECURE_COOKIES=True
APP_BIND=127.0.0.1
```

Пример для nginx (сертификаты — любым привычным способом, например certbot):

```nginx
server {
    listen 443 ssl;
    server_name notific.example.ru;

    location / {
        proxy_pass http://127.0.0.1:8013;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
```

`X-Forwarded-Proto` важен: по нему Django понимает, что запрос пришёл по HTTPS
(`SECURE_PROXY_SSL_HEADER` уже настроен в `settings.py`).

### Продакшен без Docker — кратко

1. `DJANGO_DEBUG=False`, свой `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, HTTPS-домен в
   `DJANGO_CSRF_TRUSTED_ORIGINS`.
2. `python manage.py migrate` и `python manage.py collectstatic` (статика раздаётся WhiteNoise).
3. WSGI-сервер (gunicorn) за HTTPS-прокси (nginx/Caddy).
4. Планировщик — отдельный постоянный процесс `python manage.py run_reminders --interval 15`
   (systemd, supervisor) **в одном экземпляре**; либо `process_reminders` по cron раз в минуту.
5. Для большой нагрузки с несколькими серверами SQLite не подойдёт — нужна PostgreSQL.

## Структура проекта

```
notiific/            настройки Django
daybook/
  models.py          Profile, Task, TaskSeries, TaskPack, PushSubscription, NotificationLog
  services.py        расписание напоминаний, тексты, рассылка push, пачки дел
  api.py             JSON API (/api/tasks/, /api/packs/*, /api/push/*, /api/feed/, /api/push/action/)
  views.py           страницы, manifest, service worker
  forms.py           вход, регистрация, настройки
  push.py            VAPID-ключи и отправка через pywebpush
  tests.py           тесты
  management/commands/  run_reminders, process_reminders, generate_vapid_keys, seed_demo
  static/daybook/    css (tokens/app/site), js (core/day/calendar/plans/packs/pack/settings/site/sw), шрифты, иконки
  templates/daybook/ шаблоны страниц
scripts/make_icons.py  генератор иконок PWA
start.bat            запуск сайта и планировщика в Windows
Dockerfile           образ приложения (python:3.12-slim, gunicorn)
docker-compose.yml   сервисы web (порт 8013) и scheduler + volume notiific_data
docker-entrypoint.sh миграции, collectstatic, WAL, VAPID-ключи при старте
.dockerignore        что не попадает в образ (база, .env, ключи, venv, staticfiles)
.env.example         пример настроек (для локального запуска и для Docker)
```
