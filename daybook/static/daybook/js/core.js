/* ==========================================================================
   Мой день (Notific) — ядро приложения: API, даты, карточки задач, модалки, push, лента
   ========================================================================== */
(function () {
  'use strict';

  var configNode = document.getElementById('page-config');
  var config = {};
  try {
    config = configNode ? JSON.parse(configNode.textContent) : {};
  } catch (e) {
    config = {};
  }

  var ICON_192 = '/static/daybook/icons/icon-192.png';
  var THEME_KEY = 'notiific-theme';
  var META_COLORS = { light: '#F5F1E8', dark: '#13110E' };
  var SNOOZE_MINUTES = 10;
  var RECURRENCE_FALLBACK = [
    { value: 'none', label: 'Не повторяется' },
    { value: 'daily', label: 'Каждый день' },
    { value: 'weekdays', label: 'По будням (Пн–Пт)' },
    { value: 'weekly', label: 'Каждую неделю' },
    { value: 'monthly', label: 'Каждый месяц' }
  ];
  var WEEKDAYS_DATIVE_FALLBACK = [
    'понедельникам', 'вторникам', 'средам', 'четвергам',
    'пятницам', 'субботам', 'воскресеньям'
  ];

  var clockOffset = typeof config.nowTs === 'number' ? config.nowTs - Date.now() : 0;
  var taskMap = new Map();
  var busyTasks = new Set();

  // -------------------------------------------------------------------------
  // Базовые утилиты
  // -------------------------------------------------------------------------
  function $(selector, root) { return (root || document).querySelector(selector); }
  function $all(selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); }

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function icon(name, cls) {
    return '<svg class="icon' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function parseISO(iso) {
    var p = String(iso || '').split('-');
    return new Date(Number(p[0]) || 1970, (Number(p[1]) || 1) - 1, Number(p[2]) || 1);
  }
  function toISO(d) {
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }
  function addDays(iso, n) {
    var d = parseISO(iso);
    d.setDate(d.getDate() + n);
    return toISO(d);
  }
  function diffDays(iso, fromIso) {
    var a = parseISO(iso);
    var b = parseISO(fromIso);
    return Math.round((Date.UTC(a.getFullYear(), a.getMonth(), a.getDate()) - Date.UTC(b.getFullYear(), b.getMonth(), b.getDate())) / 86400000);
  }
  function weekdayIndex(iso) { return (parseISO(iso).getDay() + 6) % 7; }
  function daysInMonth(year, month) { return new Date(year, month, 0).getDate(); }

  function pluralRu(n, one, few, many) {
    var a = Math.abs(Math.round(n)) % 100;
    if (a >= 11 && a <= 19) return many;
    var b = a % 10;
    if (b === 1) return one;
    if (b >= 2 && b <= 4) return few;
    return many;
  }

  function formatSpan(ms) {
    var totalMin = Math.max(1, Math.round(Math.abs(ms) / 60000));
    if (totalMin < 60) {
      return totalMin + ' ' + pluralRu(totalMin, 'минуту', 'минуты', 'минут');
    }
    var hours = Math.floor(totalMin / 60);
    var mins = totalMin % 60;
    if (hours < 24) {
      var hText = hours + ' ' + pluralRu(hours, 'час', 'часа', 'часов');
      return mins ? hText + ' ' + mins + ' ' + pluralRu(mins, 'минуту', 'минуты', 'минут') : hText;
    }
    var days = Math.floor(hours / 24);
    var restHours = hours % 24;
    var dText = days + ' ' + pluralRu(days, 'день', 'дня', 'дней');
    return restHours ? dText + ' ' + restHours + ' ' + pluralRu(restHours, 'час', 'часа', 'часов') : dText;
  }

  function dateShort(iso, todayIso) {
    var d = parseISO(iso);
    var months = (config.locale && config.locale.monthsGenitive) || [];
    var text = d.getDate() + ' ' + (months[d.getMonth()] || '');
    var refYear = parseISO(todayIso || config.today || toISO(new Date())).getFullYear();
    if (d.getFullYear() !== refYear) text += ' ' + d.getFullYear();
    return text;
  }

  function dateGroupTitle(iso, todayIso) {
    var ref = todayIso || config.today || toISO(new Date());
    var delta = diffDays(iso, ref);
    var base = dateShort(iso, ref);
    if (delta === 0) return 'Сегодня, ' + base;
    if (delta === 1) return 'Завтра, ' + base;
    if (delta === -1) return 'Вчера, ' + base;
    if (delta === 2) return 'Послезавтра, ' + base;
    var full = (config.locale && config.locale.weekdaysFull) || [];
    var wd = full[weekdayIndex(iso)] || '';
    return base + (wd ? ', ' + wd.toLowerCase() : '');
  }

  function dateFullTitle(iso) {
    var d = parseISO(iso);
    var months = (config.locale && config.locale.monthsGenitive) || [];
    var full = (config.locale && config.locale.weekdaysFull) || [];
    var refYear = parseISO(config.today || toISO(new Date())).getFullYear();
    var text = d.getDate() + ' ' + (months[d.getMonth()] || '');
    if (d.getFullYear() !== refYear) text += ' ' + d.getFullYear();
    return text + ', ' + (full[weekdayIndex(iso)] || '').toLowerCase();
  }

  // -------------------------------------------------------------------------
  // События
  // -------------------------------------------------------------------------
  function emit(name, detail) {
    document.dispatchEvent(new CustomEvent('notiific:' + name, { detail: detail || {} }));
  }
  function on(name, handler) {
    document.addEventListener('notiific:' + name, function (event) { handler(event.detail || {}, event); });
  }

  // -------------------------------------------------------------------------
  // Тосты
  // -------------------------------------------------------------------------
  function toast(message, type, timeout) {
    if (!message) return;
    type = type || 'info';
    var stack = document.getElementById('toast-stack');
    if (!stack) {
      stack = document.createElement('div');
      stack.className = 'toast-stack';
      stack.id = 'toast-stack';
      stack.setAttribute('aria-live', 'polite');
      document.body.appendChild(stack);
    }
    var el = document.createElement('div');
    el.className = 'toast toast--' + type;
    el.setAttribute('role', type === 'error' ? 'alert' : 'status');
    var ico = type === 'success' ? 'check' : (type === 'error' ? 'alert' : 'bell');
    el.innerHTML = '<span class="toast-ico">' + icon(ico) + '</span><span class="toast-text">' + esc(message) + '</span>';
    stack.appendChild(el);
    var life = timeout || (type === 'error' ? 5200 : 3600);
    var timer = setTimeout(function () {
      el.classList.add('is-leaving');
      setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 240);
    }, life);
    el.addEventListener('click', function () {
      clearTimeout(timer);
      if (el.parentNode) el.parentNode.removeChild(el);
    });
  }

  function showServerMessages() {
    var box = document.getElementById('server-messages');
    if (!box) return;
    $all('span', box).forEach(function (span) {
      var level = (span.dataset.level || 'info').toLowerCase();
      var type = level.indexOf('error') !== -1 ? 'error' : (level.indexOf('success') !== -1 ? 'success' : 'info');
      toast(span.textContent.trim(), type);
    });
  }

  // -------------------------------------------------------------------------
  // API
  // -------------------------------------------------------------------------
  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content && meta.content !== 'NOTPROVIDED') return meta.content;
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  async function api(url, options) {
    options = options || {};
    var method = (options.method || 'GET').toUpperCase();
    var headers = Object.assign({ 'Accept': 'application/json' }, options.headers || {});
    var fetchOptions = {
      method: method,
      credentials: 'same-origin',
      headers: headers,
      cache: 'no-store'
    };
    if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      fetchOptions.body = JSON.stringify(options.body);
    }
    if (method !== 'GET' && method !== 'HEAD') {
      headers['X-CSRFToken'] = getCsrfToken();
    }
    if (options.keepalive) fetchOptions.keepalive = true;

    var response;
    try {
      response = await fetch(url, fetchOptions);
    } catch (networkError) {
      var netErr = new Error('Нет соединения с сервером. Проверьте интернет и попробуйте ещё раз.');
      netErr.network = true;
      throw netErr;
    }

    var data = null;
    try { data = await response.json(); } catch (e) { data = null; }

    if (data && typeof data.now_ts === 'number') {
      clockOffset = data.now_ts - Date.now();
    }

    if (response.status === 401) {
      if (location.pathname.indexOf('/login') !== 0) {
        toast('Сессия истекла. Войдите в аккаунт снова.', 'error');
        var next = encodeURIComponent(location.pathname + location.search);
        setTimeout(function () { location.href = '/login/?next=' + next; }, 700);
      }
      var authErr = new Error('Требуется вход в аккаунт.');
      authErr.status = 401;
      authErr.unauthorized = true;
      throw authErr;
    }

    if (!response.ok || !data || data.ok === false) {
      var err = new Error((data && data.error) || 'Не удалось выполнить действие. Попробуйте ещё раз.');
      err.status = response.status;
      err.errors = (data && data.errors) || {};
      err.data = data;
      throw err;
    }
    return data;
  }

  function tasksUrl(taskId, suffix) {
    var base = (config.urls && config.urls.tasks) || '/api/tasks/';
    if (!/\/$/.test(base)) base += '/';
    return base + taskId + '/' + (suffix || '');
  }

  function packsUrl(packId, suffix) {
    var base = (config.urls && config.urls.packs) || '/api/packs/';
    if (!/\/$/.test(base)) base += '/';
    if (packId == null) return base;
    return base + packId + '/' + (suffix || '');
  }

  function packItemsUrl(itemId) {
    var base = (config.urls && config.urls.packItems) || '/api/pack-items/';
    if (!/\/$/.test(base)) base += '/';
    if (itemId == null) return base;
    return base + itemId + '/';
  }

  function packPageUrl(packId) {
    var base = (config.urls && config.urls.packsPage) || '/packs/';
    if (!/\/$/.test(base)) base += '/';
    return base + packId + '/';
  }

  // -------------------------------------------------------------------------
  // Реестр задач
  // -------------------------------------------------------------------------
  function upsertTask(task) {
    if (task && task.id != null) taskMap.set(task.id, task);
    return task;
  }
  function removeTask(id) {
    taskMap.delete(id);
  }
  function getTask(id) {
    return taskMap.get(Number(id)) || taskMap.get(id) || null;
  }

  // -------------------------------------------------------------------------
  // Отрисовка карточки задачи
  // -------------------------------------------------------------------------
  function statusLineHtml(task, nowMs) {
    if (task.status === 'missed') {
      return '<div class="task-status-line is-missed">' + icon('alert') + '<span>Пропущено</span></div>';
    }
    if (task.status === 'done') {
      var doneText = task.completed_label ? ' · ' + task.completed_label : '';
      return '<div class="task-status-line is-done">' + icon('check') + '<span>Выполнено' + esc(doneText) + '</span></div>';
    }
    if (task.status === 'in_progress') {
      var startText = task.started_label ? ' · ' + task.started_label : '';
      return '<div class="task-status-line is-progress">' + icon('play') + '<span>В работе' + esc(startText) + '</span></div>';
    }
    if (task.due_ts && nowMs > task.due_ts) {
      return '<div class="task-status-line is-overdue">' + icon('alert') + '<span>Просрочено на ' + esc(formatSpan(nowMs - task.due_ts)) + '</span></div>';
    }
    if (task.next_notify_ts) {
      if (task.next_notify_ts <= nowMs) {
        return '<div class="task-status-line is-waiting">' + icon('bell') + '<span>Отправляем напоминание…</span></div>';
      }
      if (task.next_notify_label) {
        return '<div class="task-status-line is-waiting">' + icon('bell') + '<span>Напомним ' + esc(task.next_notify_label) + '</span></div>';
      }
    }
    return '';
  }

  function taskMenuHtml(task) {
    var items = '';
    items += '<button type="button" data-action="edit">' + icon('edit') + 'Редактировать</button>';
    if (task.status === 'planned') {
      items += '<button type="button" data-action="snooze">' + icon('clock') + 'Напомнить через ' + SNOOZE_MINUTES + ' мин</button>';
    }
    if (task.status === 'in_progress' || task.status === 'done') {
      items += '<button type="button" data-action="planned">' + icon('undo') + 'Вернуть в план</button>';
    }
    items += '<button type="button" data-action="delete" class="is-danger">' + icon('trash') + 'Удалить</button>';
    return items;
  }

  function renderTaskCard(task, opts) {
    opts = opts || {};
    var nowMs = typeof opts.now === 'number' ? opts.now : now();
    var classes = ['task-card', 'task-card--' + task.status, 'task-card--prio-' + (task.priority || 'normal')];
    if (task.is_all_day || !task.time) classes.push('task-card--all-day');

    var timeHtml;
    if (task.time) {
      timeHtml = '<span class="task-time-value">' + esc(task.time) + '</span>';
    } else {
      timeHtml = '<span class="task-time-value">Весь день</span>';
    }

    var checkAction = task.status === 'done' ? 'planned' : 'done';
    var checkTitle = task.status === 'done' ? 'Вернуть в план' : (task.status === 'in_progress' ? 'Завершить задачу' : 'Отметить выполненной');

    var badges = '';
    if (task.priority === 'high') badges += '<span class="task-badge task-badge--high">' + icon('flag') + 'Важно</span>';
    if (task.priority === 'low') badges += '<span class="task-badge task-badge--low">Низкий</span>';

    var notesHtml = task.notes ? '<p class="task-notes">' + esc(task.notes) + '</p>' : '';
    var statusHtml = statusLineHtml(task, nowMs);

    var chips = '';
    if (task.pack_id && task.pack_name) {
      chips += '<a class="task-chip task-chip--pack" href="' + esc(packPageUrl(task.pack_id)) + '" title="Открыть пачку">' + icon('pack') + '<span>' + esc(task.pack_name) + '</span></a>';
    }
    if (task.recurrence && task.recurrence !== 'none') {
      chips += '<span class="task-chip task-chip--series">' + icon('calendar') + esc(task.recurrence_label || 'Повторяется') + '</span>';
    }
    if (task.remind_label) chips += '<span class="task-chip">' + icon('bell') + esc(task.remind_label) + '</span>';
    if (task.repeat_label) chips += '<span class="task-chip">' + icon('repeat') + esc(task.repeat_label) + '</span>';
    var metaHtml = chips ? '<div class="task-meta">' + chips + '</div>' : '';

    var actions = '';
    if (task.status === 'planned') {
      actions += '<button type="button" class="btn btn--soft btn--sm task-start" data-action="start">' + icon('play') + '<span>Начинаю</span></button>';
    } else if (task.status === 'in_progress') {
      actions += '<button type="button" class="btn btn--primary btn--sm task-finish" data-action="done">' + icon('check') + '<span>Завершить</span></button>';
    }
    actions += '<div class="task-menu-wrap">' +
      '<button type="button" class="icon-btn task-more" data-action="menu" aria-haspopup="true" aria-expanded="false" aria-label="Действия с задачей" title="Действия">' + icon('more') + '</button>' +
      '<div class="task-menu" hidden>' + taskMenuHtml(task) + '</div>' +
      '</div>';

    return '<article class="' + classes.join(' ') + '" data-task-id="' + task.id + '" data-status="' + task.status + '" tabindex="-1">' +
      '<div class="task-time">' + timeHtml + '</div>' +
      '<button type="button" class="task-check" data-action="' + checkAction + '" aria-label="' + checkTitle + '" title="' + checkTitle + '">' + icon('check') + '</button>' +
      '<div class="task-body">' +
        '<div class="task-title-row"><h3 class="task-title">' + esc(task.title) + '</h3>' + badges + '</div>' +
        notesHtml + statusHtml + metaHtml +
      '</div>' +
      '<div class="task-actions">' + actions + '</div>' +
    '</article>';
  }

  // -------------------------------------------------------------------------
  // Меню действий в карточке
  // -------------------------------------------------------------------------
  function closeAllMenus(exceptCard) {
    $all('.task-menu').forEach(function (menu) {
      var card = menu.closest('.task-card');
      if (exceptCard && card === exceptCard) return;
      menu.hidden = true;
      if (card) card.classList.remove('task-card--menu-open');
      var btn = card && card.querySelector('[data-action="menu"]');
      if (btn) btn.setAttribute('aria-expanded', 'false');
    });
  }

  function toggleTaskMenu(card, button) {
    var menu = $('.task-menu', card);
    if (!menu) return;
    var willOpen = menu.hidden;
    closeAllMenus(card);
    menu.hidden = !willOpen;
    card.classList.toggle('task-card--menu-open', willOpen);
    button.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
  }

  // -------------------------------------------------------------------------
  // Модальные окна: блокировка фона и привязка к видимой области экрана
  // -------------------------------------------------------------------------
  function syncModalLock() {
    var root = document.documentElement;
    var anyOpen = !!document.querySelector('dialog.modal[open]');
    if (anyOpen === root.classList.contains('modal-open')) return;
    if (anyOpen) {
      var scrollbar = Math.max(0, window.innerWidth - root.clientWidth);
      root.style.setProperty('--scrollbar-width', scrollbar + 'px');
    }
    root.classList.toggle('modal-open', anyOpen);
    if (!anyOpen) root.style.removeProperty('--scrollbar-width');
  }

  function focusField(el) {
    if (!el) return;
    try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); }
    if (el.scrollIntoView) {
      try { el.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) {}
    }
  }

  // На iOS/Android экранная клавиатура не меняет layout viewport, а только
  // visualViewport. Пишем его размеры в CSS-переменные: по ним шторка
  // модального окна (app.css, @media max-width: 640px) встаёт ровно над
  // клавиатурой, и страницу не «водит» при вводе текста.
  function initViewportSync() {
    var vv = window.visualViewport;
    if (!vv) return;
    var root = document.documentElement;
    var frame = 0;
    function apply() {
      frame = 0;
      if (vv.scale && Math.abs(vv.scale - 1) > 0.01) return; // ручной зум не трогаем
      root.style.setProperty('--vv-height', vv.height + 'px');
      root.style.setProperty('--vv-top', (vv.offsetTop || 0) + 'px');
    }
    function schedule() {
      if (frame) return;
      if (window.requestAnimationFrame) frame = window.requestAnimationFrame(apply);
      else { frame = 1; setTimeout(apply, 16); }
    }
    apply();
    vv.addEventListener('resize', schedule);
    vv.addEventListener('scroll', schedule);
    window.addEventListener('resize', schedule);
    window.addEventListener('orientationchange', function () { setTimeout(apply, 250); });
  }

  // -------------------------------------------------------------------------
  // Диалог подтверждения
  // -------------------------------------------------------------------------
  var confirmDialog = null;
  var confirmResolve = null;

  function ensureConfirmDialog() {
    if (confirmDialog) return confirmDialog;
    var dlg = document.createElement('dialog');
    dlg.className = 'modal modal--confirm';
    dlg.id = 'app-confirm';
    dlg.setAttribute('aria-labelledby', 'app-confirm-title');
    dlg.innerHTML =
      '<div class="modal-card">' +
        '<header class="modal-head">' +
          '<div><p class="eyebrow">Подтвердите действие</p><h2 id="app-confirm-title"></h2></div>' +
          '<button type="button" class="icon-btn icon-btn--bordered" data-confirm-cancel aria-label="Закрыть окно">' + icon('close') + '</button>' +
        '</header>' +
        '<p class="confirm-text" id="app-confirm-text"></p>' +
        '<div class="confirm-actions">' +
          '<button type="button" class="btn btn--ghost" data-confirm-cancel>Отмена</button>' +
          '<button type="button" class="btn btn--primary" id="app-confirm-ok">Подтвердить</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(dlg);
    dlg.addEventListener('click', function (event) {
      if (event.target === dlg) finishConfirm(false);
      if (event.target.closest('[data-confirm-cancel]')) finishConfirm(false);
      if (event.target.closest('#app-confirm-ok')) finishConfirm(true);
    });
    dlg.addEventListener('cancel', function (event) {
      event.preventDefault();
      finishConfirm(false);
    });
    confirmDialog = dlg;
    return dlg;
  }

  function finishConfirm(result) {
    if (confirmDialog && confirmDialog.open) confirmDialog.close();
    syncModalLock();
    var resolve = confirmResolve;
    confirmResolve = null;
    if (resolve) resolve(result);
  }

  function confirmDialogOpen(options) {
    options = options || {};
    var dlg = ensureConfirmDialog();
    if (dlg.open) finishConfirm(false);
    $('#app-confirm-title').textContent = options.title || 'Вы уверены?';
    $('#app-confirm-text').textContent = options.text || '';
    var okBtn = $('#app-confirm-ok');
    okBtn.textContent = options.confirmLabel || 'Подтвердить';
    okBtn.className = 'btn ' + (options.danger ? 'btn--danger-ghost' : 'btn--primary');
    return new Promise(function (resolve) {
      confirmResolve = resolve;
      if (typeof dlg.showModal === 'function') {
        dlg.showModal();
        syncModalLock();
      } else {
        resolve(window.confirm((options.title || '') + '\n' + (options.text || '')));
      }
    });
  }

  // -------------------------------------------------------------------------
  // Диалог выбора действия (например, что удалить у повторяющегося плана)
  // -------------------------------------------------------------------------
  var choiceDialog = null;
  var choiceResolve = null;

  function ensureChoiceDialog() {
    if (choiceDialog) return choiceDialog;
    var dlg = document.createElement('dialog');
    dlg.className = 'modal modal--confirm';
    dlg.id = 'app-choice';
    dlg.setAttribute('aria-labelledby', 'app-choice-title');
    dlg.innerHTML =
      '<div class="modal-card">' +
        '<header class="modal-head">' +
          '<div><p class="eyebrow">Выберите действие</p><h2 id="app-choice-title"></h2></div>' +
          '<button type="button" class="icon-btn icon-btn--bordered" data-choice-cancel aria-label="Закрыть окно">' + icon('close') + '</button>' +
        '</header>' +
        '<p class="confirm-text" id="app-choice-text"></p>' +
        '<div class="confirm-actions confirm-actions--stack" id="app-choice-actions"></div>' +
      '</div>';
    document.body.appendChild(dlg);
    dlg.addEventListener('click', function (event) {
      if (event.target === dlg) finishChoice(null);
      if (event.target.closest('[data-choice-cancel]')) finishChoice(null);
      var choiceBtn = event.target.closest('[data-choice-value]');
      if (choiceBtn) finishChoice(choiceBtn.dataset.choiceValue);
    });
    dlg.addEventListener('cancel', function (event) {
      event.preventDefault();
      finishChoice(null);
    });
    choiceDialog = dlg;
    return dlg;
  }

  function finishChoice(result) {
    if (choiceDialog && choiceDialog.open) choiceDialog.close();
    syncModalLock();
    var resolve = choiceResolve;
    choiceResolve = null;
    if (resolve) resolve(result);
  }

  function choiceDialogOpen(options) {
    options = options || {};
    var dlg = ensureChoiceDialog();
    if (dlg.open) finishChoice(null);
    $('#app-choice-title').textContent = options.title || 'Выберите действие';
    $('#app-choice-text').textContent = options.text || '';
    var actions = $('#app-choice-actions');
    actions.innerHTML = '';
    (options.choices || []).forEach(function (choice) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = choice.btnClass || 'btn btn--soft';
      btn.dataset.choiceValue = choice.value;
      btn.textContent = choice.label;
      actions.appendChild(btn);
    });
    var cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn btn--ghost';
    cancel.dataset.choiceCancel = '';
    cancel.textContent = options.cancelLabel || 'Отмена';
    actions.appendChild(cancel);
    return new Promise(function (resolve) {
      if (typeof dlg.showModal !== 'function') {
        resolve(null);
        return;
      }
      choiceResolve = resolve;
      dlg.showModal();
      syncModalLock();
    });
  }

  // -------------------------------------------------------------------------
  // Действия с задачей
  // -------------------------------------------------------------------------
  function setCardBusy(card, busy) {
    if (!card) return;
    card.classList.toggle('is-busy', !!busy);
    $all('button', card).forEach(function (btn) { btn.disabled = !!busy; });
  }

  async function changeTaskStatus(card, task, status, okMessage) {
    setCardBusy(card, true);
    try {
      var data = await api(tasksUrl(task.id, 'status/'), { method: 'POST', body: { status: status } });
      upsertTask(data.task);
      closeAllMenus();
      toast(okMessage, 'success');
      emit('tasks-changed', { task: data.task, action: 'status', source: 'action' });
    } catch (err) {
      toast(err.message, 'error');
      setCardBusy(card, false);
      if (err.status === 404) emit('tasks-changed', { task: null, action: 'refresh', source: 'action' });
    }
  }

  async function snoozeTaskAction(card, task) {
    setCardBusy(card, true);
    try {
      var data = await api(tasksUrl(task.id, 'snooze/'), { method: 'POST', body: { minutes: SNOOZE_MINUTES } });
      upsertTask(data.task);
      closeAllMenus();
      toast('Напомним снова через ' + data.task.snoozed_minutes + ' минут.', 'success');
      emit('tasks-changed', { task: data.task, action: 'snoozed', source: 'action' });
    } catch (err) {
      toast(err.message, 'error');
      setCardBusy(card, false);
      if (err.status === 404 || err.status === 400) emit('tasks-changed', { task: null, action: 'refresh', source: 'action' });
    }
  }

  function removeSeriesFromMap(seriesId) {
    if (!seriesId) return;
    var ids = [];
    taskMap.forEach(function (t, id) {
      if (t && t.series_id === seriesId) ids.push(id);
    });
    ids.forEach(function (id) { taskMap.delete(id); });
  }

  async function performTaskDelete(task, opts) {
    opts = opts || {};
    var scope = 'single';
    if (task.series_id) {
      var choice = await choiceDialogOpen({
        title: 'Удалить повторяющийся план?',
        text: '«' + task.title + '» — ' + (task.recurrence_label || 'повторяется').toLowerCase() + '. Что удалить?',
        choices: [
          { value: 'single', label: 'Только ' + dateShort(task.date), btnClass: 'btn btn--soft' },
          { value: 'series', label: 'Все повторения', btnClass: 'btn btn--danger-ghost' }
        ]
      });
      if (!choice) return false;
      scope = choice;
    }
    try {
      if (scope === 'series') {
        await api(tasksUrl(task.id) + '?scope=series', { method: 'DELETE' });
        removeSeriesFromMap(task.series_id);
        removeTask(task.id);
        toast('Повторяющийся план удалён.', 'success');
      } else {
        await api(tasksUrl(task.id), { method: 'DELETE' });
        removeTask(task.id);
        toast(task.series_id ? 'План на этот день удалён.' : 'План удалён.', 'success');
      }
      emit('tasks-changed', { task: task, action: 'deleted', source: opts.source || 'action', scope: scope });
      return true;
    } catch (err) {
      toast(err.message, 'error');
      if (err.status === 404) emit('tasks-changed', { task: null, action: 'refresh', source: opts.source || 'action' });
      return false;
    }
  }

  async function deleteTaskAction(card, task) {
    if (!task.series_id) {
      var confirmed = await confirmDialogOpen({
        title: 'Удалить план?',
        text: '«' + task.title + '» будет удалён вместе с напоминаниями. Это действие нельзя отменить.',
        confirmLabel: 'Удалить',
        danger: true
      });
      if (!confirmed) return;
    }
    if (card) setCardBusy(card, true);
    var deleted = await performTaskDelete(task, { source: 'action' });
    if (deleted) {
      closeAllMenus();
      return;
    }
    if (card && document.body.contains(card)) setCardBusy(card, false);
  }

  // -------------------------------------------------------------------------
  // Модальное окно задачи
  // -------------------------------------------------------------------------
  var modal = null;
  var modalState = { mode: 'create', task: null, context: null, priority: 'normal', submitting: false };
  var modalReady = false;

  function setModalLayout(isPackItem) {
    if (!modal) return;
    var dateField = $('#task-date-field', modal);
    var recurrenceField = $('#task-recurrence-field', modal);
    var row = $('#task-datetime-row', modal);
    if (dateField) dateField.hidden = !!isPackItem;
    if (recurrenceField) recurrenceField.hidden = !!isPackItem;
    if (row) row.classList.toggle('is-single', !!isPackItem);
  }

  function focusModalTitle() {
    // На сенсорных устройствах не фокусируем поле программно: иначе iOS/Android
    // сами поднимают клавиатуру и прокручивают экран ещё до того, как пользователь
    // коснулся поля. На компьютере фокус в заголовке удобен — оставляем.
    var coarsePointer = false;
    try { coarsePointer = window.matchMedia('(pointer: coarse)').matches; } catch (e) {}
    if (coarsePointer) return;
    setTimeout(function () {
      if (!modal || !modal.open) return;
      var titleInput = $('#task-title');
      if (!titleInput) return;
      try { titleInput.focus({ preventScroll: true }); } catch (e) { titleInput.focus(); }
      try { titleInput.setSelectionRange(titleInput.value.length, titleInput.value.length); } catch (e) {}
    }, 40);
  }

  function fieldErrorEl(key) {
    if (!modal) return null;
    return modal.querySelector('[data-error-for="' + key + '"]');
  }

  function clearModalErrors() {
    if (!modal) return;
    $all('[data-error-for]', modal).forEach(function (el) { el.hidden = true; el.textContent = ''; });
    var formError = $('#task-form-error');
    if (formError) { formError.hidden = true; formError.textContent = ''; }
  }

  var FIELD_FOCUS = {
    title: '#task-title', notes: '#task-notes', date: '#task-date', time: '#task-time',
    remind_before: '#task-remind', repeat_interval: '#task-repeat', priority: '#task-priority button',
    recurrence: '#task-recurrence'
  };

  function showModalErrors(err, fallbackMessage) {
    var errors = (err && err.errors) || {};
    var firstKey = null;
    Object.keys(errors).forEach(function (key) {
      var el = fieldErrorEl(key);
      if (el) {
        el.textContent = errors[key];
        el.hidden = false;
        if (!firstKey) firstKey = key;
      }
    });
    var general = $('#task-form-error');
    if (general) {
      if (!firstKey) {
        general.textContent = (err && err.message) || fallbackMessage || 'Не удалось сохранить план.';
        general.hidden = false;
      } else if (err && err.message && Object.keys(errors).length > 1) {
        general.textContent = err.message;
        general.hidden = false;
      }
    }
    if (firstKey) {
      var target = modal && modal.querySelector(FIELD_FOCUS[firstKey] || '');
      focusField(target);
    }
  }

  function sameOptionValue(a, b) {
    var na = Number(a);
    var nb = Number(b);
    if (!isNaN(na) && !isNaN(nb)) return na === nb;
    return String(a) === String(b);
  }

  function fillSelect(select, presets, value, fallbackLabel) {
    if (!select) return;
    select.innerHTML = '';
    var found = false;
    var valueStr = value == null ? '' : String(value);
    (presets || []).forEach(function (preset) {
      var option = document.createElement('option');
      option.value = String(preset.value);
      option.textContent = preset.label;
      if (sameOptionValue(preset.value, valueStr)) found = true;
      select.appendChild(option);
    });
    if (!found && valueStr) {
      var extra = document.createElement('option');
      extra.value = valueStr;
      extra.textContent = fallbackLabel || valueStr;
      select.appendChild(extra);
    }
    select.value = valueStr;
  }

  function setPriority(value) {
    modalState.priority = value || 'normal';
    if (!modal) return;
    $all('#task-priority button', modal).forEach(function (btn) {
      var active = btn.dataset.value === modalState.priority;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
  }

  function updateTimeHint() {
    var timeInput = $('#task-time');
    var hint = $('#task-time-hint');
    var clearBtn = $('#task-time-clear');
    if (!timeInput || !hint) return;
    var value = timeInput.value;
    if (value) {
      hint.textContent = 'Начало в ' + value + '. Напомним заранее и вовремя.';
      if (clearBtn) clearBtn.classList.remove('is-inactive');
    } else {
      var allDay = (config.defaults && config.defaults.allDayTime) || '09:00';
      hint.textContent = 'Без времени — напомним в ' + allDay + '.';
      if (clearBtn) clearBtn.classList.add('is-inactive');
    }
  }

  function updateDateChips() {
    var dateInput = $('#task-date');
    if (!dateInput) return;
    var today = config.today || toISO(new Date());
    $all('#task-date-chips [data-date-preset]', modal).forEach(function (chip) {
      var offset = Number(chip.dataset.datePreset);
      chip.classList.toggle('is-active', dateInput.value === addDays(today, offset));
    });
  }

  function recurrenceOptions(includeNone) {
    var presets = config.defaults && config.defaults.recurrencePresets;
    var list = (presets && presets.length) ? presets : RECURRENCE_FALLBACK;
    if (includeNone === false) {
      list = list.filter(function (preset) { return preset.value !== 'none'; });
    }
    return list;
  }

  function nextWeekdayIso(iso) {
    var idx = weekdayIndex(iso);
    if (idx === 5) return addDays(iso, 2);
    if (idx === 6) return addDays(iso, 1);
    return iso;
  }

  function describeRecurrence(recurrence, dateIso, subject) {
    if (!recurrence || recurrence === 'none') return '';
    var dateValue = dateIso || config.today || toISO(new Date());
    var who = subject || 'План';
    var short = dateShort(dateValue);
    if (recurrence === 'daily') {
      return who + ' будет повторяться каждый день начиная с ' + short + '.';
    }
    if (recurrence === 'weekdays') {
      var text = who + ' будет повторяться по будням (Пн–Пт) начиная с ' + short + '.';
      if (weekdayIndex(dateValue) >= 5) {
        text += ' Первый повтор — в понедельник, ' + dateShort(nextWeekdayIso(dateValue)) + '.';
      }
      return text;
    }
    if (recurrence === 'weekly') {
      var dative = (config.locale && config.locale.weekdaysDative) || WEEKDAYS_DATIVE_FALLBACK;
      return who + ' будет повторяться каждую неделю по ' + (dative[weekdayIndex(dateValue)] || '') + ' начиная с ' + short + '.';
    }
    if (recurrence === 'monthly') {
      var dayNum = parseISO(dateValue).getDate();
      var monthly = who + ' будет повторяться каждый месяц ' + dayNum + '-го числа начиная с ' + short + '.';
      if (dayNum > 28) {
        monthly += ' В коротких месяцах — в последний день.';
      }
      return monthly;
    }
    return '';
  }

  function updateRecurrenceHint() {
    var select = $('#task-recurrence');
    var dateInput = $('#task-date');
    var hint = $('#task-recurrence-hint');
    var seriesNote = $('#task-series-note');
    if (modalState.mode === 'pack-item') {
      if (hint) hint.hidden = true;
      if (seriesNote) seriesNote.hidden = true;
      return;
    }
    if (!select || !hint) return;
    var recurrence = select.value || 'none';
    var dateValue = (dateInput && dateInput.value) || config.today || toISO(new Date());
    var text = describeRecurrence(recurrence, dateValue, 'План');
    hint.textContent = text;
    hint.hidden = !text;
    if (seriesNote) {
      var task = modalState.task;
      var isSeries = modalState.mode === 'edit' && task && task.series_id;
      var isPackSeries = isSeries && task.pack_id;
      var showNote = false;
      var noteText = 'Изменения применятся ко всем повторениям этого плана. Чтобы остановить повторы, выберите «Не повторяется».';
      if (isPackSeries) {
        showNote = true;
        if (recurrence !== 'none') {
          noteText = 'Повторение и первый день — общие для всей пачки: их изменение пересчитает расписание всех её заданий. Остальные поля изменятся только у этого задания. Чтобы убрать это задание из пачки, выберите «Не повторяется».';
        } else {
          noteText = 'Если выбрать «Не повторяется», это задание перестанет повторяться и выйдет из пачки. Остальные задания пачки не изменятся.';
        }
      } else if (isSeries && recurrence !== 'none') {
        showNote = true;
      }
      seriesNote.textContent = noteText;
      seriesNote.hidden = !showNote;
    }
  }

  function initTaskModal() {
    modal = document.getElementById('task-modal');
    if (!modal || modalReady) return;
    modalReady = true;
    var form = $('#task-form', modal);

    modal.addEventListener('click', function (event) {
      if (event.target === modal) { modal.close(); return; }
      if (event.target.closest('[data-modal-close]')) { modal.close(); return; }
      var preset = event.target.closest('[data-date-preset]');
      if (preset) {
        $('#task-date').value = addDays(config.today || toISO(new Date()), Number(preset.dataset.datePreset));
        updateDateChips();
        updateRecurrenceHint();
        return;
      }
      var prioBtn = event.target.closest('#task-priority button');
      if (prioBtn) { setPriority(prioBtn.dataset.value); return; }
      if (event.target.closest('#task-time-clear')) {
        $('#task-time').value = '';
        updateTimeHint();
        return;
      }
      if (event.target.closest('#task-delete')) {
        if (modalState.mode === 'pack-item' && modalState.context && modalState.context.item) {
          askAndDeletePackItem(modalState.context);
          return;
        }
        var task = modalState.task;
        if (!task) return;
        askAndDeleteModalTask(task);
      }
    });

    function onDateChanged() {
      updateDateChips();
      updateRecurrenceHint();
    }
    $('#task-date', modal).addEventListener('input', onDateChanged);
    $('#task-date', modal).addEventListener('change', onDateChanged);
    $('#task-recurrence', modal).addEventListener('change', updateRecurrenceHint);
    $('#task-time', modal).addEventListener('input', updateTimeHint);
    $('#task-time', modal).addEventListener('change', updateTimeHint);

    modal.addEventListener('close', function () {
      syncModalLock();
      clearModalErrors();
      modalState.submitting = false;
      var submit = $('#task-submit');
      if (submit) { submit.disabled = false; submit.textContent = 'Сохранить'; }
    });

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (modalState.submitting) return;
      clearModalErrors();

      var title = $('#task-title').value.trim();
      var notes = $('#task-notes').value.trim();
      var timeValue = $('#task-time').value;
      var remindValue = Number($('#task-remind').value);
      var repeatValue = Number($('#task-repeat').value);
      var submitBtn = $('#task-submit');

      if (!title) {
        showModalErrors({ errors: { title: 'Введите название задачи.' }, message: '' });
        return;
      }

      if (modalState.mode === 'pack-item' && modalState.context) {
        var itemCtx = modalState.context;
        var itemPayload = {
          title: title,
          notes: notes,
          time: timeValue || null,
          priority: modalState.priority || 'normal',
          remind_before: remindValue,
          repeat_interval: repeatValue
        };
        modalState.submitting = true;
        submitBtn.disabled = true;
        submitBtn.textContent = itemCtx.item ? 'Сохраняем…' : 'Добавляем…';
        try {
          var itemData;
          if (itemCtx.item) {
            itemData = await api(packItemsUrl(itemCtx.item.id), { method: 'PATCH', body: itemPayload });
            toast('Задание пачки сохранено.', 'success');
          } else {
            itemData = await api(packsUrl(itemCtx.packId, 'items/'), { method: 'POST', body: itemPayload });
            toast('Задание добавлено в пачку.', 'success');
          }
          modal.close();
          emit('packs-changed', {
            action: itemCtx.item ? 'item-updated' : 'item-created',
            packId: itemCtx.packId,
            pack: itemData.pack || null,
            item: itemData.item || null
          });
          emit('tasks-changed', { task: null, action: 'refresh', source: 'pack-item' });
        } catch (err) {
          showModalErrors(err);
          modalState.submitting = false;
          submitBtn.disabled = false;
          submitBtn.textContent = itemCtx.item ? 'Сохранить' : 'Добавить задание';
        }
        return;
      }

      var dateValue = $('#task-date').value;
      if (!dateValue) {
        showModalErrors({ errors: { date: 'Укажите дату.' }, message: '' });
        return;
      }

      var recurrenceValue = $('#task-recurrence') ? $('#task-recurrence').value : 'none';
      var payload = {
        title: title,
        notes: notes,
        date: dateValue,
        time: timeValue || null,
        priority: modalState.priority || 'normal',
        remind_before: remindValue,
        repeat_interval: repeatValue,
        recurrence: recurrenceValue || 'none'
      };

      modalState.submitting = true;
      submitBtn.disabled = true;
      submitBtn.textContent = 'Сохраняем…';

      try {
        var isEdit = modalState.mode === 'edit' && modalState.task;
        var data;
        if (isEdit) {
          data = await api(tasksUrl(modalState.task.id), { method: 'PATCH', body: payload });
          var updated = data.task || null;
          if (updated) upsertTask(updated);
          modal.close();
          toast('Изменения сохранены.', 'success');
          emit('tasks-changed', { task: updated, action: 'updated', source: 'modal', rescheduled: data.rescheduled });
        } else {
          data = await api((config.urls && config.urls.tasks) || '/api/tasks/', { method: 'POST', body: payload });
          var created = data.task || null;
          if (created) upsertTask(created);
          modal.close();
          toast(created ? 'План добавлен.' : 'Повторяющийся план создан.', 'success');
          if (created && created.recurrence && created.recurrence !== 'none' && created.date !== dateValue) {
            toast('Первый повтор — ' + dateShort(created.date) + '.', 'info');
          }
          emit('tasks-changed', { task: created, action: 'created', source: 'modal' });
        }
      } catch (err) {
        showModalErrors(err);
        modalState.submitting = false;
        submitBtn.disabled = false;
        submitBtn.textContent = modalState.mode === 'edit' ? 'Сохранить' : 'Добавить план';
      }
    });
  }

  function askAndDeleteModalTask(task) {
    if (!task.series_id) {
      confirmDialogOpen({
        title: 'Удалить план?',
        text: '«' + task.title + '» будет удалён вместе с напоминаниями. Это действие нельзя отменить.',
        confirmLabel: 'Удалить',
        danger: true
      }).then(function (ok) {
        if (!ok) return;
        performTaskDelete(task, { source: 'modal' }).then(function (deleted) {
          if (deleted && modal && modal.open) modal.close();
        });
      });
      return;
    }
    performTaskDelete(task, { source: 'modal' }).then(function (deleted) {
      if (deleted && modal && modal.open) modal.close();
    });
  }

  function askAndDeletePackItem(ctx) {
    var item = ctx.item;
    confirmDialogOpen({
      title: 'Удалить задание из пачки?',
      text: '«' + item.title + '» больше не будет появляться в пачке «' + (ctx.packName || '') + '». Уже созданные напоминания этого задания тоже удалятся.',
      confirmLabel: 'Удалить',
      danger: true
    }).then(function (ok) {
      if (!ok) return;
      api(packItemsUrl(item.id), { method: 'DELETE' }).then(function (data) {
        if (modal && modal.open) modal.close();
        toast('Задание удалено из пачки.', 'success');
        emit('packs-changed', { action: 'item-deleted', packId: ctx.packId, pack: data.pack || null, item: item });
        emit('tasks-changed', { task: null, action: 'refresh', source: 'pack-item' });
      }).catch(function (err) {
        toast(err.message, 'error');
      });
    });
  }

  function openTaskModal(options) {
    options = options || {};
    initTaskModal();
    if (!modal) return;
    if (modal.open) modal.close();
    clearModalErrors();
    setModalLayout(false);

    var task = options.task || null;
    var defaults = config.defaults || {};
    var today = config.today || toISO(new Date());
    modalState.context = null;

    if (task) {
      modalState.mode = 'edit';
      modalState.task = task;
      var isSeries = !!task.series_id;
      var isPackSeries = !!(task.pack_id && task.pack_name);
      if (isPackSeries) {
        $('#task-modal-eyebrow').textContent = 'Пачка «' + task.pack_name + '»';
        $('#task-modal-title').textContent = 'Редактировать задание';
        $('#task-date-label').textContent = 'Первый день пачки';
      } else {
        $('#task-modal-eyebrow').textContent = isSeries ? 'Повторяющийся план' : 'Редактирование';
        $('#task-modal-title').textContent = 'Редактировать план';
        $('#task-date-label').textContent = isSeries ? 'Первый день' : 'Дата';
      }
      $('#task-submit').textContent = 'Сохранить';
      $('#task-delete').hidden = false;
      $('#task-id').value = task.id;
      $('#task-title').value = task.title || '';
      $('#task-notes').value = task.notes || '';
      $('#task-date').value = task.series_start || task.date || today;
      $('#task-time').value = task.time || '';
      fillSelect($('#task-remind'), defaults.remindPresets, task.remind_before, task.remind_label);
      fillSelect($('#task-repeat'), defaults.repeatPresets, task.repeat_interval, task.repeat_label);
      fillSelect($('#task-recurrence'), recurrenceOptions(), task.recurrence || 'none', task.recurrence_label);
      setPriority(task.priority || 'normal');
    } else {
      modalState.mode = 'create';
      modalState.task = null;
      $('#task-modal-eyebrow').textContent = 'Новый план';
      $('#task-modal-title').textContent = 'Что нужно сделать?';
      $('#task-date-label').textContent = 'Дата';
      $('#task-submit').textContent = 'Добавить план';
      $('#task-delete').hidden = true;
      $('#task-id').value = '';
      $('#task-title').value = options.title || '';
      $('#task-notes').value = '';
      $('#task-date').value = options.date || today;
      $('#task-time').value = options.time || '';
      fillSelect($('#task-remind'), defaults.remindPresets, defaults.remindBefore != null ? defaults.remindBefore : 15, 'За 15 минут');
      fillSelect($('#task-repeat'), defaults.repeatPresets, defaults.repeatInterval != null ? defaults.repeatInterval : 10, 'Каждые 10 минут');
      fillSelect($('#task-recurrence'), recurrenceOptions(), 'none');
      setPriority('normal');
    }

    updateTimeHint();
    updateDateChips();
    updateRecurrenceHint();
    if (typeof modal.showModal === 'function') modal.showModal();
    else modal.setAttribute('open', 'open');
    syncModalLock();
    focusModalTitle();
  }

  function openPackItemModal(options) {
    options = options || {};
    var pack = options.pack || null;
    var item = options.item || null;
    var packId = pack ? pack.id : options.packId;
    var packName = pack ? (pack.name || '') : (options.packName || '');
    if (packId == null) return;
    initTaskModal();
    if (!modal) return;
    if (modal.open) modal.close();
    clearModalErrors();

    var defaults = config.defaults || {};
    var today = config.today || toISO(new Date());

    modalState.mode = 'pack-item';
    modalState.task = null;
    modalState.context = { type: 'pack-item', packId: packId, packName: packName, item: item };

    setModalLayout(true);
    $('#task-modal-eyebrow').textContent = packName ? 'Пачка «' + packName + '»' : 'Задание пачки';
    $('#task-modal-title').textContent = item ? 'Редактировать задание' : 'Новое задание в пачке';
    $('#task-date-label').textContent = 'Дата';
    $('#task-submit').textContent = item ? 'Сохранить' : 'Добавить задание';
    $('#task-delete').hidden = !item;
    $('#task-id').value = item ? item.id : '';
    $('#task-title').value = item ? (item.title || '') : (options.title || '');
    $('#task-notes').value = item ? (item.notes || '') : '';
    $('#task-date').value = today;
    $('#task-time').value = item ? (item.time || '') : (options.time || '');
    if (item) {
      fillSelect($('#task-remind'), defaults.remindPresets, item.remind_before, item.remind_label);
      fillSelect($('#task-repeat'), defaults.repeatPresets, item.repeat_interval, item.repeat_label);
      fillSelect($('#task-recurrence'), recurrenceOptions(false), item.recurrence || 'daily', item.recurrence_label);
      setPriority(item.priority || 'normal');
    } else {
      fillSelect($('#task-remind'), defaults.remindPresets, defaults.remindBefore != null ? defaults.remindBefore : 15, 'За 15 минут');
      fillSelect($('#task-repeat'), defaults.repeatPresets, defaults.repeatInterval != null ? defaults.repeatInterval : 10, 'Каждые 10 минут');
      fillSelect($('#task-recurrence'), recurrenceOptions(false), 'daily');
      setPriority('normal');
    }

    updateTimeHint();
    updateDateChips();
    updateRecurrenceHint();
    if (typeof modal.showModal === 'function') modal.showModal();
    else modal.setAttribute('open', 'open');
    syncModalLock();
    focusModalTitle();
  }

  // -------------------------------------------------------------------------
  // Глобальные обработчики кликов (меню, действия, «Новый план»)
  // -------------------------------------------------------------------------
  document.addEventListener('click', function (event) {
    var newBtn = event.target.closest('[data-new-task]');
    if (newBtn) {
      event.preventDefault();
      openTaskModal({ date: newBtn.dataset.date || config.today });
      return;
    }

    var actionEl = event.target.closest('.task-card [data-action]');
    if (actionEl) {
      var card = actionEl.closest('.task-card');
      var action = actionEl.dataset.action;
      var task = getTask(card.dataset.taskId);
      if (!task) return;
      if (action === 'menu') {
        toggleTaskMenu(card, actionEl);
        return;
      }
      closeAllMenus();
      if (action === 'edit') {
        openTaskModal({ task: task });
      } else if (action === 'start') {
        changeTaskStatus(card, task, 'in_progress', 'Задача взята в работу. Напоминания остановлены.');
      } else if (action === 'done') {
        if (task.status !== 'done') changeTaskStatus(card, task, 'done', 'Отлично! Задача выполнена.');
      } else if (action === 'planned') {
        changeTaskStatus(card, task, 'planned', 'Задача возвращена в план.');
      } else if (action === 'snooze') {
        snoozeTaskAction(card, task);
      } else if (action === 'delete') {
        deleteTaskAction(card, task);
      }
      return;
    }

    if (!event.target.closest('.task-menu-wrap')) closeAllMenus();
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeAllMenus();
  });

  // -------------------------------------------------------------------------
  // Тема
  // -------------------------------------------------------------------------
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    var meta = document.getElementById('meta-theme-color');
    if (meta) meta.setAttribute('content', META_COLORS[theme] || META_COLORS.light);
  }
  document.addEventListener('click', function (event) {
    var toggle = event.target.closest('[data-theme-toggle]');
    if (!toggle) return;
    var next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    applyTheme(next);
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
  });

  // -------------------------------------------------------------------------
  // Установка приложения (PWA)
  // -------------------------------------------------------------------------
  var deferredInstallPrompt = null;

  function isIOS() {
    return /iphone|ipad|ipod/i.test(navigator.userAgent) ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  }
  function isStandalone() {
    try {
      if (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) return true;
    } catch (e) {}
    return window.navigator.standalone === true;
  }

  function updateInstallUI() {
    var standalone = isStandalone();
    $all('[data-install-app]').forEach(function (btn) {
      btn.hidden = !deferredInstallPrompt || standalone;
    });
    $all('[data-install-hint]').forEach(function (el) {
      if (standalone) el.textContent = 'Приложение уже установлено — вы открываете его в отдельном окне.';
      else if (deferredInstallPrompt) el.textContent = 'Нажмите «Установить приложение» — браузер добавит «Мой день» на устройство.';
      else if (isIOS()) el.textContent = 'В Safari нажмите «Поделиться» → «На экран “Домой”», чтобы установить приложение.';
      else el.textContent = 'Откройте меню браузера и выберите «Установить приложение» или «На экран “Домой”».';
    });
  }

  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferredInstallPrompt = event;
    updateInstallUI();
  });
  window.addEventListener('appinstalled', function () {
    deferredInstallPrompt = null;
    updateInstallUI();
    toast('Приложение установлено. Открывайте «Мой день» с иконки на устройстве!', 'success');
  });
  document.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-install-app]');
    if (!btn) return;
    if (!deferredInstallPrompt) {
      if (isIOS()) toast('В Safari нажмите «Поделиться» → «На экран “Домой”».', 'info');
      else toast('Откройте меню браузера и выберите «Установить приложение».', 'info');
      return;
    }
    deferredInstallPrompt.prompt();
    var promptEvent = deferredInstallPrompt;
    deferredInstallPrompt = null;
    promptEvent.userChoice.then(function (choice) {
      if (choice && choice.outcome === 'accepted') toast('Устанавливаем приложение…', 'success');
      updateInstallUI();
    }).catch(function () { updateInstallUI(); });
  });

  // -------------------------------------------------------------------------
  // Push-уведомления
  // -------------------------------------------------------------------------
  var pushState = {
    supported: false,
    permission: (typeof Notification !== 'undefined' ? Notification.permission : 'unsupported'),
    subscribed: false,
    busy: false
  };
  var swRegistration = null;
  var swRegisterPromise = null;

  function urlBase64ToUint8Array(base64String) {
    var padding = '='.repeat((4 - (base64String.length % 4)) % 4);
    var base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
    var raw = atob(base64);
    var output = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) output[i] = raw.charCodeAt(i);
    return output;
  }

  function browserSupportsPush() {
    return ('serviceWorker' in navigator) && ('PushManager' in window) && ('Notification' in window) && window.isSecureContext;
  }

  function serverSupportsPush() {
    return !!(config.push && (config.push.publicKey || config.push.supported));
  }

  function ensureSwRegistration() {
    if (swRegistration) return Promise.resolve(swRegistration);
    if (!('serviceWorker' in navigator)) return Promise.reject(new Error('Service worker не поддерживается.'));
    if (swRegisterPromise) return swRegisterPromise;
    swRegisterPromise = (async function () {
      var reg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
      try {
        var ready = await navigator.serviceWorker.ready;
        if (ready) reg = ready;
      } catch (e) {}
      swRegistration = reg;
      return reg;
    })().catch(function (err) {
      swRegisterPromise = null;
      throw err;
    });
    return swRegisterPromise;
  }

  async function readPermission() {
    try {
      if (typeof Notification !== 'undefined' && Notification.permission) pushState.permission = Notification.permission;
    } catch (e) {}
  }

  function describePush() {
    var apiOk = serverSupportsPush();
    var browserOk = browserSupportsPush();
    var permission = pushState.permission;
    var subscribed = pushState.subscribed;

    if (!apiOk) {
      return {
        dot: 'is-off',
        title: 'Push-сервер не настроен',
        sub: 'Работают уведомления на странице',
        hint: 'Сервер Web Push не настроен: не установлены библиотеки pywebpush / py-vapid / cryptography или не сгенерированы VAPID-ключи. Пока приложение открыто, напоминания всё равно показываются на странице.',
        hintWarn: true,
        canEnable: false, canTest: false, canDisable: false
      };
    }
    if (isIOS() && !isStandalone()) {
      return {
        dot: 'is-warn',
        title: 'Установите на экран «Домой»',
        sub: 'Так push работают на iPhone и iPad',
        hint: 'В Safari нажмите «Поделиться» → «На экран “Домой”», затем откройте «Мой день» с иконки. Пока приложение открыто в браузере, напоминания приходят на страницу.',
        hintWarn: false,
        canEnable: false, canTest: false, canDisable: false
      };
    }
    if (!browserOk) {
      return {
        dot: 'is-warn',
        title: 'Push недоступны в браузере',
        sub: 'Напоминания придут, пока сайт открыт',
        hint: 'Для push-уведомлений откройте сайт по HTTPS или на localhost в современном браузере (Chrome, Edge, Firefox, Safari). Пока страница открыта, напоминания показываются на ней.',
        hintWarn: false,
        canEnable: false, canTest: false, canDisable: false
      };
    }
    if (permission === 'denied') {
      return {
        dot: 'is-off',
        title: 'Уведомления запрещены',
        sub: 'Разрешите их в настройках браузера',
        hint: 'Откройте настройки сайта в браузере (значок слева от адреса) и разрешите уведомления, затем обновите страницу.',
        hintWarn: true,
        canEnable: false, canTest: false, canDisable: false
      };
    }
    if (subscribed && permission === 'granted') {
      return {
        dot: 'is-on',
        title: 'Уведомления включены',
        sub: 'Это устройство получает напоминания',
        hint: 'Если уведомления не приходят, проверьте, что они не отключены в настройках системы и режим «Не беспокоить» выключен.',
        hintWarn: false,
        canEnable: false, canTest: true, canDisable: true
      };
    }
    if (permission === 'granted') {
      return {
        dot: 'is-warn',
        title: 'Почти готово',
        sub: 'Подключите это устройство',
        hint: 'Разрешение уже выдано — осталось создать подписку на этом устройстве.',
        hintWarn: false,
        canEnable: true, canTest: false, canDisable: false
      };
    }
    return {
      dot: 'is-off',
      title: 'Уведомления выключены',
      sub: 'Включите, чтобы не пропускать планы',
      hint: 'Напомним заранее, вовремя и повторим, если задача не начата. Можно нажать «Начинаю» или «Готово» прямо в уведомлении.',
      hintWarn: false,
      canEnable: true, canTest: false, canDisable: false
    };
  }

  function renderPushUI() {
    var view = describePush();
    $all('[data-push-box]').forEach(function (box) {
      var dot = box.querySelector('[data-push-dot]');
      if (dot) {
        dot.classList.remove('is-on', 'is-off', 'is-warn');
        dot.classList.add(view.dot);
      }
      var title = box.querySelector('[data-push-title]');
      if (title) title.textContent = view.title;
      var sub = box.querySelector('[data-push-sub]');
      if (sub) sub.textContent = view.sub;
      var hint = box.querySelector('[data-push-hint]');
      if (hint) {
        if (view.hint) {
          hint.textContent = view.hint;
          hint.hidden = false;
          hint.classList.toggle('is-warn', !!view.hintWarn);
        } else {
          hint.hidden = true;
        }
      }
      var enableBtn = box.querySelector('[data-push-enable]');
      if (enableBtn) {
        enableBtn.hidden = !view.canEnable;
        enableBtn.disabled = pushState.busy;
      }
      var testBtn = box.querySelector('[data-push-test]');
      if (testBtn) {
        testBtn.hidden = !view.canTest;
        testBtn.disabled = pushState.busy;
      }
      var disableBtn = box.querySelector('[data-push-disable]');
      if (disableBtn) {
        disableBtn.hidden = !view.canDisable;
        disableBtn.disabled = pushState.busy;
      }
    });
  }

  async function syncSubscription(subscription) {
    var subJson = subscription.toJSON ? subscription.toJSON() : {
      endpoint: subscription.endpoint,
      keys: { p256dh: subscription.getKey ? '' : '', auth: '' }
    };
    await api(config.urls.pushSubscribe, {
      method: 'POST',
      body: { subscription: subJson, user_agent: navigator.userAgent }
    });
  }

  async function initPush() {
    pushState.supported = browserSupportsPush() && serverSupportsPush();
    await readPermission();
    if (pushState.supported) {
      try {
        var reg = await ensureSwRegistration();
        var existing = await reg.pushManager.getSubscription();
        if (existing) {
          pushState.subscribed = true;
          await readPermission();
          try { await syncSubscription(existing); } catch (e) {}
        } else {
          pushState.subscribed = false;
        }
      } catch (e) {
        pushState.subscribed = false;
      }
    }
    renderPushUI();
    emit('push-state', getPushSnapshot());
  }

  function getPushSnapshot() {
    return {
      supported: pushState.supported,
      permission: pushState.permission,
      subscribed: pushState.subscribed,
      busy: pushState.busy
    };
  }

  async function enablePush() {
    if (pushState.busy) return;
    await readPermission();
    if (isIOS() && !isStandalone()) {
      renderPushUI();
      toast('На iPhone и iPad уведомления работают после установки на экран «Домой».', 'info');
      return;
    }
    if (!browserSupportsPush()) {
      renderPushUI();
      toast('Этот браузер не поддерживает push-уведомления. Напоминания будут приходить, пока сайт открыт.', 'error');
      return;
    }
    if (!serverSupportsPush()) {
      renderPushUI();
      toast('Push-сервер не настроен.', 'error');
      return;
    }
    pushState.busy = true;
    renderPushUI();
    try {
      var permission = Notification.permission;
      if (permission === 'default') {
        permission = await Notification.requestPermission();
      }
      pushState.permission = permission;
      if (permission !== 'granted') {
        toast(permission === 'denied'
          ? 'Уведомления запрещены в настройках браузера. Разрешите их для сайта и попробуйте снова.'
          : 'Без разрешения браузера уведомления отправлять нельзя.', 'error');
        return;
      }
      var reg = await ensureSwRegistration();
      var existing = await reg.pushManager.getSubscription();
      if (existing) {
        await syncSubscription(existing);
        pushState.subscribed = true;
        toast('Уведомления уже включены на этом устройстве.', 'success');
        return;
      }
      var publicKey = (config.push && config.push.publicKey) || '';
      if (!publicKey) {
        var keyData = await api(config.urls.pushKey);
        publicKey = keyData.public_key || '';
      }
      if (!publicKey) throw new Error('Сервер не передал ключ для push-уведомлений.');
      var subscription = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(publicKey)
      });
      await syncSubscription(subscription);
      pushState.subscribed = true;
      toast('Уведомления включены на этом устройстве 🎉', 'success');
    } catch (err) {
      var message = 'Не удалось включить уведомления.';
      if (err && err.name === 'NotAllowedError') message = 'Браузер не дал разрешение на уведомления.';
      else if (err && err.name === 'AbortError') message = 'Не удалось создать подписку. Проверьте, что сайт открыт по HTTPS или на localhost.';
      else if (err && err.message) message = err.message;
      toast(message, 'error');
    } finally {
      pushState.busy = false;
      renderPushUI();
      emit('push-state', getPushSnapshot());
    }
  }

  async function disablePush() {
    if (pushState.busy) return;
    pushState.busy = true;
    renderPushUI();
    try {
      var reg = await ensureSwRegistration();
      var subscription = await reg.pushManager.getSubscription();
      if (subscription) {
        var endpoint = subscription.endpoint;
        try { await subscription.unsubscribe(); } catch (e) {}
        try {
          await api(config.urls.pushUnsubscribe, { method: 'POST', body: { endpoint: endpoint } });
        } catch (e) {
          await api(config.urls.pushUnsubscribe, { method: 'POST', body: {} }).catch(function () {});
        }
      } else {
        await api(config.urls.pushUnsubscribe, { method: 'POST', body: {} }).catch(function () {});
      }
      pushState.subscribed = false;
      toast('Уведомления отключены на этом устройстве.', 'success');
    } catch (err) {
      toast(err.message || 'Не удалось отключить уведомления.', 'error');
    } finally {
      pushState.busy = false;
      renderPushUI();
      emit('push-state', getPushSnapshot());
    }
  }

  async function testPush() {
    if (pushState.busy) return;
    pushState.busy = true;
    renderPushUI();
    try {
      var data = await api(config.urls.pushTest, { method: 'POST', body: {} });
      if (data.delivered) {
        toast('Тестовое уведомление отправлено (' + data.delivered_count + ' из ' + data.total + ').', 'success');
      } else if (!data.total) {
        toast('Сначала включите уведомления на этом устройстве.', 'error');
      } else {
        toast('Не удалось доставить уведомление. Проверьте разрешения браузера и настройки ОС.', 'error');
      }
    } catch (err) {
      toast(err.message || 'Не удалось отправить тестовое уведомление.', 'error');
    } finally {
      pushState.busy = false;
      renderPushUI();
      emit('push-state', getPushSnapshot());
    }
  }

  document.addEventListener('click', function (event) {
    if (event.target.closest('[data-push-enable]')) { event.preventDefault(); enablePush(); return; }
    if (event.target.closest('[data-push-test]')) { event.preventDefault(); testPush(); return; }
    if (event.target.closest('[data-push-disable]')) { event.preventDefault(); disablePush(); return; }
    var sidePush = event.target.closest('.side-push');
    if (sidePush && !event.target.closest('button')) {
      location.href = '/settings/';
    }
  });

  // Выход: отписать это устройство от push и удалить подписку на сервере
  document.addEventListener('submit', async function (event) {
    var form = event.target.closest('.js-logout-form');
    if (!form || form.dataset.bypass === '1') return;
    event.preventDefault();
    try {
      if ('serviceWorker' in navigator) {
        var reg = swRegistration || (await navigator.serviceWorker.getRegistration('/'));
        if (reg && reg.pushManager) {
          var subscription = await reg.pushManager.getSubscription();
          if (subscription) {
            var endpoint = subscription.endpoint;
            try { await subscription.unsubscribe(); } catch (e) {}
            try {
              await fetch(config.urls.pushUnsubscribe, {
                method: 'POST',
                credentials: 'same-origin',
                keepalive: true,
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
                body: JSON.stringify({ endpoint: endpoint })
              });
            } catch (e) {}
          }
        }
      }
    } catch (e) {}
    form.dataset.bypass = '1';
    form.submit();
  });

  // -------------------------------------------------------------------------
  // Лента уведомлений: локальные напоминания и live-обновления
  // -------------------------------------------------------------------------
  var lastFeedId = Number(config.feedLatestId) || 0;
  var feedPolling = false;

  async function showLocalNotification(log) {
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return;
    var isTaskLog = !!log.task_id;
    var options = {
      body: log.body || '',
      icon: ICON_192,
      badge: ICON_192,
      tag: 'notiific-task-' + (log.task_id || 0) + '-' + log.id,
      renotify: true,
      requireInteraction: log.kind === 'due' || log.kind === 'repeat',
      vibrate: [180, 80, 180],
      data: {
        task_id: log.task_id,
        action_token: (config.user && config.user.actionToken) || '',
        url: log.url || '/today/',
        kind: log.kind,
        log_id: log.id,
        local: true
      }
    };
    if (isTaskLog) {
      options.actions = [{ action: 'start', title: 'Начинаю' }, { action: 'done', title: 'Готово' }];
    }
    try {
      var reg = await navigator.serviceWorker.getRegistration('/');
      if (reg && reg.showNotification) {
        await reg.showNotification(log.title, options);
        return;
      }
    } catch (e) {}
    try { new Notification(log.title, options); } catch (e) {}
  }

  async function handleFeedLogs(logs) {
    if (!logs || !logs.length) return;
    var hasLocalPush = pushState.subscribed && pushState.permission === 'granted';
    for (var i = 0; i < logs.length; i++) {
      var log = logs[i];
      if (!log || log.kind === 'test') continue;
      if (!hasLocalPush || !log.push_sent) {
        await showLocalNotification(log);
      }
    }
  }

  async function pollFeed() {
    if (feedPolling || !config.urls || !config.urls.feed) return;
    feedPolling = true;
    try {
      var data = await api(config.urls.feed + '?after=' + encodeURIComponent(lastFeedId));
      var logs = data.logs || [];
      var newest = Number(data.latest_id) || 0;
      if (logs.length) {
        logs.forEach(function (log) { if (Number(log.id) > lastFeedId) lastFeedId = Number(log.id); });
      }
      if (newest > lastFeedId) lastFeedId = newest;
      if (logs.length) {
        await handleFeedLogs(logs);
        emit('feed', { logs: logs });
      }
    } catch (e) {
      // тихо: сеть может быть недоступна
    } finally {
      feedPolling = false;
    }
  }

  function initFeed() {
    if (!config.urls || !config.urls.feed) return;
    setInterval(pollFeed, 20000);
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) pollFeed();
    });
    window.addEventListener('focus', pollFeed);
    window.addEventListener('online', pollFeed);
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.addEventListener('message', function (event) {
        var msg = event.data || {};
        if (msg.type === 'task-action' && msg.task) {
          upsertTask(msg.task);
          emit('tasks-changed', { task: msg.task, action: 'remote', source: 'push' });
          pollFeed();
        } else if (msg.type === 'refresh') {
          emit('tasks-changed', { task: null, action: 'refresh', source: 'push' });
          pollFeed();
        }
      });
    }
  }

  // -------------------------------------------------------------------------
  // Офлайн-баннер
  // -------------------------------------------------------------------------
  function updateOnlineBar() {
    var bar = document.getElementById('offline-bar');
    if (navigator.onLine) {
      if (bar) bar.remove();
      return;
    }
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'offline-bar';
      bar.className = 'offline-bar';
      bar.innerHTML = icon('wifi-off') + '<span>Нет подключения к интернету. Показаны сохранённые данные.</span>';
      var host = document.querySelector('.app-main') || document.body;
      host.insertBefore(bar, host.firstChild);
    }
  }
  window.addEventListener('online', function () {
    updateOnlineBar();
    toast('Соединение восстановлено.', 'success');
  });
  window.addEventListener('offline', updateOnlineBar);

  // -------------------------------------------------------------------------
  // Публичный интерфейс
  // -------------------------------------------------------------------------
  function now() { return Date.now() + clockOffset; }

  window.App = {
    config: config,
    now: now,
    esc: esc,
    icon: icon,
    api: api,
    toast: toast,
    on: on,
    emit: emit,
    tasksUrl: tasksUrl,
    packsUrl: packsUrl,
    packItemsUrl: packItemsUrl,
    packPageUrl: packPageUrl,
    recurrenceOptions: recurrenceOptions,
    describeRecurrence: describeRecurrence,
    fillSelect: fillSelect,
    tasks: {
      upsert: upsertTask,
      remove: removeTask,
      get: getTask,
      setMany: function (list) { (list || []).forEach(upsertTask); },
      map: taskMap
    },
    renderTaskCard: renderTaskCard,
    openTaskModal: openTaskModal,
    openPackItemModal: openPackItemModal,
    confirm: confirmDialogOpen,
    choice: choiceDialogOpen,
    push: {
      enable: enablePush,
      disable: disablePush,
      test: testPush,
      state: getPushSnapshot,
      render: renderPushUI
    },
    pollFeed: pollFeed,
    // Даты и форматирование
    parseISO: parseISO,
    toISO: toISO,
    addDays: addDays,
    diffDays: diffDays,
    weekdayIndex: weekdayIndex,
    daysInMonth: daysInMonth,
    pluralRu: pluralRu,
    formatSpan: formatSpan,
    dateShort: dateShort,
    dateGroupTitle: dateGroupTitle,
    dateFullTitle: dateFullTitle,
    isStandalone: isStandalone,
    isIOS: isIOS
  };

  // -------------------------------------------------------------------------
  // Инициализация
  // -------------------------------------------------------------------------
  function initCore() {
    initViewportSync();
    syncModalLock();
    document.addEventListener('toggle', syncModalLock, true);
    initTaskModal();
    showServerMessages();
    updateInstallUI();
    updateOnlineBar();
    initFeed();
    initPush();
    setInterval(function () { emit('tick', { now: now() }); }, 30000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initCore);
  } else {
    initCore();
  }
})();
