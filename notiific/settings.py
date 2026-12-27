"""
Настройки проекта «Мой день» (Notific) — ежедневник с PWA и push-уведомлениями.
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


def env_list(name: str) -> list[str]:
    raw = os.getenv(name, '')
    return [item.strip() for item in raw.split(',') if item.strip()]


SECRET_KEY = os.getenv('DJANGO_SECRET_KEY') or (
    'django-insecure-local-dev-only-change-me-7f3c1a9e2b6d4f8a0c5e7b9d1f3a5c7e'
)

DEBUG = env_bool('DJANGO_DEBUG', True)

_default_hosts = '*' if DEBUG else 'localhost,127.0.0.1'
ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS') or [h.strip() for h in _default_hosts.split(',')]
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')
if DEBUG and not CSRF_TRUSTED_ORIGINS:
    # Удобно для проверки с телефона в локальной сети (http://192.168.x.x:8000).
    CSRF_TRUSTED_ORIGINS = ['http://localhost:8000', 'http://127.0.0.1:8000']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'daybook.apps.DaybookConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'notiific.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'daybook.context_processors.site_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'notiific.wsgi.application'

# Путь к базе SQLite можно переопределить (в Docker это /app/data/db.sqlite3 на volume).
SQLITE_PATH = os.getenv('SQLITE_PATH') or str(BASE_DIR / 'db.sqlite3')

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': SQLITE_PATH,
        # Ждём освобождения блокировки, а не падаем с "database is locked":
        # базу одновременно используют сайт (gunicorn) и планировщик.
        'OPTIONS': {'timeout': 20},
    }
}

# За HTTPS-прокси (nginx/Caddy/Traefik) Django должен понимать, что запрос пришёл по https.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
if env_bool('DJANGO_SECURE_COOKIES', False):
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTHENTICATION_BACKENDS = [
    'daybook.auth_backends.EmailOrUsernameBackend',
]

LANGUAGE_CODE = 'ru-ru'
TIME_ZONE = os.getenv('TIME_ZONE', 'Europe/Moscow')
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'},
}

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/today/'
LOGOUT_REDIRECT_URL = '/'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# --- Web Push (VAPID) ---
# Ключи можно задать через .env или они автоматически создадутся в .vapid_keys.json
# при первом обращении (команда `python manage.py generate_vapid_keys`).
VAPID_SUBJECT = os.getenv('VAPID_SUBJECT', 'mailto:hello@notific.app')
VAPID_PUBLIC_KEY = os.getenv('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY = os.getenv('VAPID_PRIVATE_KEY', '')
VAPID_KEYS_FILE = Path(os.getenv('VAPID_KEYS_FILE') or (BASE_DIR / '.vapid_keys.json'))

# Как часто фоновый планировщик проверяет задачи (в секундах).
REMINDER_TICK_SECONDS = int(os.getenv('REMINDER_TICK_SECONDS', '15'))

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler'},
    },
    'root': {
        'handlers': ['console'],
        'level': os.getenv('DJANGO_LOG_LEVEL', 'INFO'),
    },
    'loggers': {
        'daybook': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'pywebpush': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
    },
}


# В тестах не тратим время на медленное хеширование паролей (PBKDF2).
if 'test' in sys.argv:
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
