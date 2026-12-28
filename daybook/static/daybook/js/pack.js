/* Мой день (Notific) — страница пачки: задания, быстрое добавление, редактирование */
(function () {
  'use strict';

  var App = window.App;
  if (!App) return;
  var config = App.config;

  var page = document.getElementById('pack-page');
  if (!page) return;

  var packId = config.pack && config.pack.id != null ? config.pack.id : null;
  if (packId == null) return;

  var els = {
    title: document.getElementById('pack-title'),
    meta: document.getElementById('pack-meta'),
    hint: document.getElementById('pack-hint'),
    edit: document.getElementById('pack-edit'),
    quickForm: document.getElementById('pack-quick-add'),
    quickInput: document.getElementById('pack-quick-input'),
    quickTime: document.getElementById('pack-quick-time'),
    quickMore: document.getElementById('pack-quick-more'),
    itemsArea: document.getElementById('pack-items')
  };

  var ITEM_SUGGESTIONS = [
    { title: 'Выпить стакан воды', time: '08:00' },
    { title: 'Зарядка 10 минут', time: '08:15' },
    { title: 'Планирование дня', time: '09:00' },
    { title: 'Прогулка', time: '18:00' }
  ];

  var state = {
    pack: null,
    requestSeq: 0,
    quickSubmitting: false,
    reloadTimer: null
  };

  function plural(n, one, few, many) { return App.pluralRu(n, one, few, many); }

  function cacheKey() {
    var user = (config.user && config.user.username) || 'guest';
    return 'notiific-pack-' + user + '-' + packId;
  }
  function cacheSave(pack) {
    try { localStorage.setItem(cacheKey(), JSON.stringify({ ts: Date.now(), pack: pack })); } catch (e) {}
  }
  function cacheLoad() {
    try {
      var raw = localStorage.getItem(cacheKey());
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return parsed && parsed.pack ? parsed.pack : null;
    } catch (e) { return null; }
  }

  function findItem(itemId) {
    if (!state.pack) return null;
    var item = null;
    (state.pack.items || []).forEach(function (it) { if (it.id === itemId) item = it; });
    return item;
  }

  // -------------------------------------------------------------------------
  // Шапка
  // -------------------------------------------------------------------------
  function renderHeader() {
    var pack = state.pack;
    if (!pack) return;
    if (els.title) els.title.textContent = pack.name;
    document.title = pack.name + ' — Мой день';
    var count = (pack.items || []).length;
    var countText = count + ' ' + plural(count, 'задание', 'задания', 'заданий');
    if (els.meta) {
      els.meta.innerHTML =
        '<span class="task-chip task-chip--series">' + App.icon('repeat') + App.esc(pack.recurrence_label) + '</span>' +
        '<span class="task-chip">' + App.icon('list') + countText + '</span>' +
        '<span class="task-chip">' + App.icon('calendar') + 'Первый день — ' + App.esc(App.dateShort(pack.start_date)) + '</span>';
    }
    if (els.hint) {
      var text = App.describeRecurrence(pack.recurrence, pack.start_date, 'Пачка');
      text = text ? text + ' Задания из неё появляются в ежедневнике и присылают напоминания.' : '';
      els.hint.textContent = text;
      els.hint.hidden = !text;
    }
  }

  // -------------------------------------------------------------------------
  // Список заданий пачки
  // -------------------------------------------------------------------------
  function itemHtml(item) {
    var timeHtml = item.time
      ? '<span class="pack-item-time-value">' + App.esc(item.time) + '</span>'
      : '<span class="pack-item-time-value is-all-day">Весь день</span>';

    var badges = '';
    if (item.priority === 'high') badges += '<span class="task-badge task-badge--high">' + App.icon('flag') + 'Важно</span>';
    if (item.priority === 'low') badges += '<span class="task-badge task-badge--low">Низкий</span>';

    var notes = item.notes ? '<p class="task-notes">' + App.esc(item.notes) + '</p>' : '';

    var chips = '';
    if (item.remind_label) chips += '<span class="task-chip">' + App.icon('bell') + App.esc(item.remind_label) + '</span>';
    if (item.repeat_label) chips += '<span class="task-chip">' + App.icon('repeat') + App.esc(item.repeat_label) + '</span>';
    if (item.next_date) {
      var nextLabel = item.next_date === config.today ? 'Ближайшее — сегодня' : 'Ближайшее — ' + App.dateShort(item.next_date);
      chips += '<span class="task-chip task-chip--next">' + App.icon('calendar') + App.esc(nextLabel) + '</span>';
    }
    var meta = chips ? '<div class="task-meta">' + chips + '</div>' : '';

    return '<article class="pack-item" data-item-id="' + item.id + '">' +
      '<div class="pack-item-time">' + timeHtml + '</div>' +
      '<div class="pack-item-body">' +
        '<div class="pack-item-title-row">' +
          '<h3 class="pack-item-title">' + App.esc(item.title) + '</h3>' + badges +
        '</div>' +
        notes + meta +
      '</div>' +
      '<div class="pack-item-actions">' +
        '<button type="button" class="icon-btn icon-btn--bordered" data-pack-item-edit="' + item.id + '" aria-label="Редактировать задание «' + App.esc(item.title) + '»" title="Редактировать">' + App.icon('edit') + '</button>' +
        '<button type="button" class="icon-btn icon-btn--bordered pack-item-delete" data-pack-item-delete="' + item.id + '" aria-label="Удалить задание «' + App.esc(item.title) + '»" title="Удалить">' + App.icon('trash') + '</button>' +
      '</div>' +
    '</article>';
  }

  function emptyItemsHtml() {
    var suggestions = ITEM_SUGGESTIONS.map(function (s) {
      return '<button type="button" class="chip" data-pack-item-suggest-title="' + App.esc(s.title) + '" data-pack-item-suggest-time="' + App.esc(s.time) + '">' +
        App.esc(s.title) + '</button>';
    }).join('');
    return '<div class="empty-state pack-empty">' +
      '<span class="empty-art">' + App.icon('pack') + '</span>' +
      '<h3>В пачке пока нет заданий</h3>' +
      '<p>Напишите в поле выше, что нужно делать, и при желании укажите время. Можно добавить сразу несколько дел — у каждого могут быть свои заметки, напоминание и приоритет.</p>' +
      '<div class="pack-suggestions">' +
        '<span class="pack-suggestions-label">Примеры заданий:</span>' +
        '<div class="quick-chips">' + suggestions + '</div>' +
      '</div>' +
    '</div>';
  }

  function renderItems() {
    if (!els.itemsArea) return;
    var items = (state.pack && state.pack.items) || [];
    if (!items.length) {
      els.itemsArea.innerHTML = emptyItemsHtml();
      return;
    }
    els.itemsArea.innerHTML = '<div class="pack-items">' + items.map(itemHtml).join('') + '</div>';
  }

  function applyPack(pack) {
    if (!pack || pack.id !== packId) return;
    state.pack = pack;
    cacheSave(pack);
    renderHeader();
    renderItems();
  }

  function renderError(notFound) {
    if (els.meta) els.meta.innerHTML = '';
    if (els.hint) els.hint.hidden = true;
    if (!els.itemsArea) return;
    if (notFound) {
      els.itemsArea.innerHTML = '<div class="empty-state">' +
        '<span class="empty-art">' + App.icon('pack') + '</span>' +
        '<h3>Пачка не найдена</h3>' +
        '<p>Возможно, она была удалена или ссылка устарела.</p>' +
        '<a class="btn btn--soft" href="' + App.esc((config.urls && config.urls.packsPage) || '/packs/') + '">Ко всем пачкам</a>' +
      '</div>';
      return;
    }
    els.itemsArea.innerHTML = '<div class="empty-state">' +
      '<span class="empty-art">' + App.icon('wifi-off') + '</span>' +
      '<h3>Не удалось загрузить пачку</h3>' +
      '<p>Проверьте подключение к интернету и попробуйте ещё раз.</p>' +
      '<button type="button" class="btn btn--soft" data-pack-retry>Повторить</button>' +
    '</div>';
  }

  // -------------------------------------------------------------------------
  // Загрузка
  // -------------------------------------------------------------------------
  async function loadPack(options) {
    options = options || {};
    var seq = ++state.requestSeq;
    try {
      var data = await App.api(App.packsUrl(packId));
      if (seq !== state.requestSeq) return;
      applyPack(data.pack);
    } catch (err) {
      if (seq !== state.requestSeq) return;
      if (err && err.unauthorized) return;
      if (err && err.status === 404) {
        renderError(true);
        return;
      }
      var cached = cacheLoad();
      if (cached) {
        applyPack(cached);
        if (!options.silentError) App.toast('Нет соединения — показаны сохранённые данные.', 'info');
      } else if (!options.keepOnError) {
        renderError(false);
      }
    }
  }

  function scheduleReload() {
    clearTimeout(state.reloadTimer);
    state.reloadTimer = setTimeout(function () {
      loadPack({ silentError: true, keepOnError: true });
    }, 180);
  }

  // -------------------------------------------------------------------------
  // Быстрое добавление задания
  // -------------------------------------------------------------------------
  if (els.quickForm) {
    els.quickForm.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (state.quickSubmitting) return;
      var title = els.quickInput ? els.quickInput.value.trim() : '';
      if (!title) {
        if (els.quickInput) els.quickInput.focus();
        App.toast('Введите название задания.', 'info');
        return;
      }
      var submitBtn = els.quickForm.querySelector('.quick-add-submit');
      var time = els.quickTime && els.quickTime.value ? els.quickTime.value : null;
      state.quickSubmitting = true;
      if (submitBtn) submitBtn.disabled = true;
      try {
        var data = await App.api(App.packsUrl(packId, 'items/'), {
          method: 'POST',
          body: { title: title, time: time }
        });
        if (data.pack) applyPack(data.pack);
        els.quickInput.value = '';
        if (els.quickTime) els.quickTime.value = '';
        App.toast('Задание добавлено в пачку.', 'success');
        App.emit('packs-changed', {
          action: 'item-created',
          packId: packId,
          pack: data.pack || null,
          item: data.item || null,
          source: 'pack-page'
        });
        els.quickInput.focus();
      } catch (err) {
        App.toast(err.message, 'error');
        if (err.errors && err.errors.title && els.quickInput) els.quickInput.focus();
        if (err.status === 404) scheduleReload();
        if (err.status === 401) return;
      } finally {
        state.quickSubmitting = false;
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  if (els.quickMore) {
    els.quickMore.addEventListener('click', function () {
      if (!state.pack) return;
      var title = els.quickInput ? els.quickInput.value.trim() : '';
      var time = els.quickTime && els.quickTime.value ? els.quickTime.value : '';
      if (els.quickInput) els.quickInput.value = '';
      if (els.quickTime) els.quickTime.value = '';
      App.openPackItemModal({ pack: state.pack, title: title, time: time });
    });
  }

  if (els.edit) {
    els.edit.addEventListener('click', function () {
      if (!state.pack || !window.PackUI) return;
      window.PackUI.open({ pack: state.pack });
    });
  }

  // -------------------------------------------------------------------------
  // Действия с заданиями
  // -------------------------------------------------------------------------
  function askDeleteItem(item) {
    if (!item) return;
    App.confirm({
      title: 'Удалить задание из пачки?',
      text: '«' + item.title + '» больше не будет появляться в пачке «' + ((state.pack && state.pack.name) || '') + '». Уже созданные напоминания этого задания тоже удалятся.',
      confirmLabel: 'Удалить',
      danger: true
    }).then(function (ok) {
      if (!ok) return;
      App.api(App.packItemsUrl(item.id), { method: 'DELETE' }).then(function (data) {
        if (data.pack) applyPack(data.pack);
        else scheduleReload();
        App.toast('Задание удалено из пачки.', 'success');
        App.emit('packs-changed', {
          action: 'item-deleted',
          packId: packId,
          pack: data.pack || null,
          item: item,
          source: 'pack-page'
        });
      }).catch(function (err) {
        App.toast(err.message, 'error');
        if (err.status === 404) scheduleReload();
      });
    });
  }

  if (els.itemsArea) {
    els.itemsArea.addEventListener('click', function (event) {
      var editBtn = event.target.closest('[data-pack-item-edit]');
      if (editBtn) {
        var item = findItem(Number(editBtn.dataset.packItemEdit));
        if (item && state.pack) App.openPackItemModal({ pack: state.pack, item: item });
        return;
      }
      var deleteBtn = event.target.closest('[data-pack-item-delete]');
      if (deleteBtn) {
        askDeleteItem(findItem(Number(deleteBtn.dataset.packItemDelete)));
        return;
      }
      var suggest = event.target.closest('[data-pack-item-suggest-title]');
      if (suggest) {
        if (els.quickInput) els.quickInput.value = suggest.dataset.packItemSuggestTitle || '';
        if (els.quickTime) els.quickTime.value = suggest.dataset.packItemSuggestTime || '';
        if (els.quickInput) els.quickInput.focus();
        return;
      }
      if (event.target.closest('[data-pack-retry]')) {
        loadPack({});
      }
    });
  }

  // -------------------------------------------------------------------------
  // Реакция на изменения
  // -------------------------------------------------------------------------
  App.on('packs-changed', function (detail) {
    if (!detail) return;
    if (detail.action === 'pack-deleted' && detail.packId === packId) {
      window.location.href = (config.urls && config.urls.packsPage) || '/packs/';
      return;
    }
    if (detail.source === 'pack-page') return;
    if (detail.pack && detail.pack.id === packId) {
      applyPack(detail.pack);
    } else if (detail.packId === packId) {
      scheduleReload();
    }
  });
  App.on('feed', scheduleReload);

  var lastFocusRefresh = 0;
  function onVisible() {
    if (document.hidden) return;
    var t = Date.now();
    if (t - lastFocusRefresh < 2500) return;
    lastFocusRefresh = t;
    loadPack({ silentError: true, keepOnError: true });
  }
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('focus', onVisible);

  loadPack({});
})();
