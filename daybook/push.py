"""Web Push: генерация VAPID-ключей и отправка уведомлений через pywebpush."""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    PUSH_AVAILABLE = True
except Exception as exc:  # pragma: no cover - зависит от окружения
    logger.warning('Web Push недоступен: %s', exc)
    PUSH_AVAILABLE = False

# RLock: get_vapid() вызывает generate_vapid_keys() под тем же замком
_lock = threading.RLock()
_vapid_obj = None
_public_key_b64: str | None = None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _normalize_pem(value: str) -> str:
    pem = value.replace('\\n', '\n').strip()
    if not pem.endswith('\n'):
        pem += '\n'
    return pem


def _public_from_private_pem(private_pem: str) -> str:
    private_key = serialization.load_pem_private_key(private_pem.encode('utf-8'), password=None)
    raw = private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return _b64url(raw)


def _new_keypair() -> dict:
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode('utf-8')
    raw_public = private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {'private_pem': private_pem, 'public_key': _b64url(raw_public)}


def generate_vapid_keys(force: bool = False) -> dict:
    """Создаёт (или возвращает существующие) VAPID-ключи в .vapid_keys.json."""
    global _vapid_obj, _public_key_b64
    if not PUSH_AVAILABLE:
        raise RuntimeError('Для генерации ключей нужны пакеты pywebpush, py-vapid и cryptography')
    path = Path(settings.VAPID_KEYS_FILE)
    with _lock:
        if path.exists() and not force:
            data = json.loads(path.read_text(encoding='utf-8'))
        else:
            data = _new_keypair()
            path.write_text(json.dumps(data, indent=2), encoding='utf-8')
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        _vapid_obj = None
        _public_key_b64 = None
    return data


def get_vapid() -> tuple[object, str]:
    """Возвращает (Vapid-объект для подписи, публичный ключ base64url)."""
    global _vapid_obj, _public_key_b64
    if not PUSH_AVAILABLE:
        raise RuntimeError('Web Push недоступен')
    if _vapid_obj is not None and _public_key_b64:
        return _vapid_obj, _public_key_b64
    with _lock:
        if _vapid_obj is not None and _public_key_b64:
            return _vapid_obj, _public_key_b64

        if settings.VAPID_PRIVATE_KEY:
            private_pem = _normalize_pem(settings.VAPID_PRIVATE_KEY)
            public_b64 = settings.VAPID_PUBLIC_KEY or _public_from_private_pem(private_pem)
        else:
            data = generate_vapid_keys(force=False)
            private_pem = data['private_pem']
            public_b64 = settings.VAPID_PUBLIC_KEY or data['public_key']

        _vapid_obj = Vapid.from_pem(private_pem.encode('utf-8'))
        _public_key_b64 = public_b64
    return _vapid_obj, _public_key_b64


def get_public_key() -> str:
    if not PUSH_AVAILABLE:
        return ''
    try:
        return get_vapid()[1]
    except Exception as exc:  # pragma: no cover
        logger.error('Не удалось получить VAPID-ключ: %s', exc)
        return ''


def send_web_push(subscription, payload: dict, ttl: int = 900) -> tuple[bool, int | None, str | None]:
    """Отправляет push на одну подписку. Возвращает (успех, http-статус, текст ошибки)."""
    if not PUSH_AVAILABLE:
        return False, None, 'Web Push недоступен: не установлены зависимости'
    try:
        vapid_obj, _ = get_vapid()
    except Exception as exc:
        return False, None, f'Ошибка VAPID-ключей: {exc}'

    subscription_info = {
        'endpoint': subscription.endpoint,
        'keys': {'p256dh': subscription.p256dh, 'auth': subscription.auth},
    }
    try:
        response = webpush(
            subscription_info=subscription_info,
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=vapid_obj,
            vapid_claims={'sub': settings.VAPID_SUBJECT},
            timeout=15,
            ttl=ttl,
        )
        status = getattr(response, 'status_code', 201)
        if isinstance(status, int) and 200 <= status < 300:
            return True, status, None
        return False, status if isinstance(status, int) else None, f'Неожиданный ответ push-сервиса: {status}'
    except WebPushException as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        return False, status, str(exc)
    except Exception as exc:
        return False, None, str(exc)
