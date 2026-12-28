/* ==========================================================================
   Мой день (Notific) — Service Worker: офлайн-кэш, push-уведомления, действия из push
   ========================================================================== */
'use strict';

const CACHE_PREFIX = 'notiific-';
const CACHE_NAME = 'notiific-v7';
const OFFLINE_URL = '/offline/';
const ICON_192 = '/static/daybook/icons/icon-192.png';

const PRECACHE_ASSETS = [
  OFFLINE_URL,
  '/static/daybook/css/tokens.css',
  '/static/daybook/css/app.css',
  '/static/daybook/css/site.css',
  '/static/daybook/js/site.js',
  '/static/daybook/js/core.js',
  '/static/daybook/js/day.js',
  '/static/daybook/js/calendar.js',
  '/static/daybook/js/plans.js',
  '/static/daybook/js/packs.js',
  '/static/daybook/js/pack.js',
  '/static/daybook/js/settings.js',
  '/static/daybook/fonts/manrope-cyrillic.woff2',
  '/static/daybook/fonts/manrope-latin.woff2',
  '/static/daybook/fonts/unbounded-cyrillic.woff2',
  '/static/daybook/fonts/unbounded-latin.woff2',
  '/static/daybook/icons/icon-192.png',
  '/static/daybook/icons/icon-512.png',
  '/static/daybook/icons/favicon.svg',
  '/static/daybook/icons/favicon-32.png'
];

// ---------------------------------------------------------------------------
// Установка и активация
// ---------------------------------------------------------------------------
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      // cache: 'reload' — чтобы новый кэш гарантированно получил свежие
      // css/js, даже если браузер держит старые файлы в HTTP-кэше.
      .then((cache) => cache.addAll(PRECACHE_ASSETS.map((url) => new Request(url, { cache: 'reload' }))))
      .catch(() => {})
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type === 'SKIP_WAITING') self.skipWaiting();
});

// ---------------------------------------------------------------------------
// Кэширование запросов
// ---------------------------------------------------------------------------
function isStaticAsset(url) {
  return url.pathname.startsWith('/static/');
}

async function handleNavigation(request) {
  try {
    const response = await fetch(request);
    return response;
  } catch (error) {
    const offline = await caches.match(OFFLINE_URL);
    if (offline) return offline;
    return new Response(
      '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Нет соединения — Мой день</title><body style="font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;background:#F5F1E8;color:#1E1A15;text-align:center;padding:24px"><div><h1>Нет соединения</h1><p>Проверьте интернет и попробуйте открыть страницу снова.</p><button onclick="location.reload()" style="padding:12px 20px;border:0;border-radius:12px;background:#F0521C;color:#fff;font-weight:700">Обновить</button></div></body></html>',
      { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
    );
  }
}

async function handleStatic(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request, { ignoreSearch: true });
  if (cached) return cached;
  try {
    const response = await fetch(request);
    if (response && response.ok) cache.put(request, response.clone()).catch(() => {});
    return response;
  } catch (error) {
    const fallback = await caches.match(request, { ignoreSearch: true });
    if (fallback) return fallback;
    throw error;
  }
}

async function handleOtherGet(request) {
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone()).catch(() => {});
    }
    return response;
  } catch (error) {
    const cached = await caches.match(request, { ignoreSearch: true });
    if (cached) return cached;
    throw error;
  }
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  let url;
  try { url = new URL(request.url); } catch (e) { return; }
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/admin') || url.pathname === '/sw.js') return;

  if (request.mode === 'navigate') {
    event.respondWith(handleNavigation(request));
    return;
  }
  if (isStaticAsset(url)) {
    event.respondWith(handleStatic(request));
    return;
  }
  event.respondWith(handleOtherGet(request));
});

// ---------------------------------------------------------------------------
// Push-уведомления
// ---------------------------------------------------------------------------
self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (e) {
    payload = { title: 'Мой день', body: event.data ? event.data.text() : 'Новое напоминание' };
  }

  const title = payload.title || 'Мой день';
  const isTask = !!payload.task_id;
  const actions = Array.isArray(payload.actions) ? payload.actions : [];
  const options = {
    body: payload.body || '',
    icon: ICON_192,
    badge: ICON_192,
    tag: payload.tag || ('notiific-' + (payload.log_id || Date.now())),
    renotify: true,
    requireInteraction: !!payload.require_interaction,
    vibrate: [200, 90, 200],
    actions: actions,
    data: {
      task_id: payload.task_id || null,
      action_token: payload.action_token || '',
      url: payload.url || '/today/',
      kind: payload.kind || (payload.type === 'test' ? 'test' : ''),
      log_id: payload.log_id || null
    }
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

// ---------------------------------------------------------------------------
// Клик по уведомлению и кнопкам действий
// ---------------------------------------------------------------------------
async function postPushAction(data, action) {
  try {
    const response = await fetch('/api/push/action/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        token: data.action_token,
        task_id: data.task_id,
        action: action
      })
    });
    const json = await response.json().catch(() => null);
    if (response.ok && json && json.task) {
      await notifyClients({ type: 'task-action', task: json.task });
    } else {
      await notifyClients({ type: 'refresh' });
    }
  } catch (e) {
    // например, нет сети — приложение обновится само, когда появится соединение
  }
}

async function notifyClients(message) {
  const clientList = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  clientList.forEach((client) => {
    try { client.postMessage(message); } catch (e) {}
  });
}

async function focusOrOpen(targetUrl) {
  const url = targetUrl || '/today/';
  const clientList = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  for (const client of clientList) {
    if (!('focus' in client)) continue;
    try {
      if ('navigate' in client) {
        try {
          const activeUrl = new URL(client.url);
          if (activeUrl.pathname + activeUrl.search !== url) {
            await client.navigate(url);
          }
        } catch (e) {}
      }
      return await client.focus();
    } catch (e) {}
  }
  if (self.clients.openWindow) {
    return self.clients.openWindow(url);
  }
  return undefined;
}

self.addEventListener('notificationclick', (event) => {
  const notification = event.notification;
  const data = notification.data || {};
  const action = event.action || '';
  notification.close();

  event.waitUntil((async () => {
    if ((action === 'start' || action === 'done' || action === 'snooze') && data.task_id && data.action_token) {
      await postPushAction(data, action);
      await focusOrOpen(data.url || '/today/');
    } else {
      await focusOrOpen(data.url || '/today/');
    }
  })());
});

// ---------------------------------------------------------------------------
// Переподписка, если браузер обновил push-подписку
// ---------------------------------------------------------------------------
function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(base64);
  const output = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) output[i] = raw.charCodeAt(i);
  return output;
}

async function readCsrfToken() {
  try {
    if (self.cookieStore && self.cookieStore.get) {
      const cookie = await self.cookieStore.get('csrftoken');
      return cookie ? cookie.value : '';
    }
  } catch (e) {}
  return '';
}

self.addEventListener('pushsubscriptionchange', (event) => {
  event.waitUntil((async () => {
    try {
      const keyResponse = await fetch('/api/push/key/', { credentials: 'same-origin' });
      const keyData = await keyResponse.json();
      if (!keyData || !keyData.public_key) return;
      const subscription = await self.registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(keyData.public_key)
      });
      const token = await readCsrfToken();
      await fetch('/api/push/subscribe/', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': token
        },
        body: JSON.stringify({ subscription: subscription.toJSON() })
      });
    } catch (e) {}
  })());
});
