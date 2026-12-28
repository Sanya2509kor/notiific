/* Мой день (Notific) — раздел «Пачки»: список пачек и общее окно пачки */
(function () {
  'use strict';

  var App = window.App;
  if (!App) return;
  var config = App.config;

  // -------------------------------------------------------------------------
  // Общее окно создания/редактирования пачки (используется и на странице пачки)
  // -------------------------------------------------------------------------
  var modal = null;
  var form = null;
  var modalReady = false;
  var modalState = { pack: null, submitting: false };

  function fieldErrorEl(key) {
    return modal ? modal.querySelector('[data-pack-error-for="' + key + '"]') : null;
  }

  function clearModalErrors() {
    if (!modal) return;
    Array.prototype.forEach.call(modal.querySelectorAll('[data-pack-error-for]'), function (el) {
      el.hidden = true;
      el.textContent = '';
    });
    var general = document.getElementById('pack-form-error');
    if (general) { general.hidden = true; general.textContent = ''; }
  }

  var FIELD_FOCUS = {
    name: '#pack-name',
    recurrence: '#pack-recurrence',
    start_date: '#pack-start-date'
  };

  function showModalErrors(err, fallback) {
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
    var general = document.getElementById('pack-form-error');
    if (general) {
      if (!firstKey) {
        general.textContent = (err && err.message) || fallback || 'Не удалось сохранить пачку.';
        general.hidden = false;
      } else if (err && err.message && Object.keys(errors).length > 1) {
        general.textContent = err.message;
        general.hidden = false;
      }
    }
    if (firstKey && modal) {
      var target = modal.querySelector(FIELD_FOCUS[firstKey] || '');
      if (target) {
        try { target.focus({ preventScroll: true }); } catch (e) { target.focus(); }
      }
    }
  }

  function updateDateChips() {
    var dateInput = document.getElementById('pack-start-date');
    if (!dateInput) return;
    var today = config.today || App.toISO(new Date());
    Array.prototype.forEach.call(document.querySelectorAll('#pack-date-chips [data-pack-date-preset]'), function (chip) {
      var offset = Number(chip.dataset.packDatePreset);
      chip.classList.toggle('is-active', dateInput.value === App.addDays(today, offset));
    });
  }

  function updateRecurrenceHint() {
    var select = document.getElementById('pack-recurrence');
    var dateInput = document.getElementById('pack-start-date');
    var hint = document.getElementById('pack-recurrence-hint');
    if (!select || !hint) return;
    var text = App.describeRecurrence(select.value, dateInput ? dateInput.value : config.today, 'Пачка');
    hint.textContent = text;
    hint.hidden = !text;
  }

  function initModal() {
    if (modalReady) return;
    modal = document.getElementById('pack-modal');
    if (!modal) return;
    modalReady = true;
    form = document.getElementById('pack-form');

    modal.addEventListener('click', function (event) {
      if (event.target === modal) { modal.close(); return; }
      if (event.target.closest('[data-pack-modal-close]')) { modal.close(); return; }
      var preset = event.target.closest('[data-pack-date-preset]');
      if (preset) {
        var dateInput = document.getElementById('pack-start-date');
        dateInput.value = App.addDays(config.today || App.toISO(new Date()), Number(preset.dataset.packDatePreset));
        updateDateChips();
        updateRecurrenceHint();
        return;
      }
      if (event.target.closest('#pack-delete') && modalState.pack) {
        askDelete(modalState.pack);
      }
    });

    var dateInput = document.getElementById('pack-start-date');
    if (dateInput) {
      dateInput.addEventListener('input', function () { updateDateChips(); updateRecurrenceHint(); });
      dateInput.addEventListener('change', function () { updateDateChips(); updateRecurrenceHint(); });
    }
    var recSelect = document.getElementById('pack-recurrence');
    if (recSelect) recSelect.addEventListener('change', updateRecurrenceHint);

    modal.addEventListener('close', function () {
      clearModalErrors();
      modalState.submitting = false;
      var submit = document.getElementById('pack-submit');
      if (submit) { submit.disabled = false; }
    });

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (modalState.submitting) return;
      clearModalErrors();

      var nameInput = document.getElementById('pack-name');
      var dateInput = document.getElementById('pack-start-date');
      var recSelect = document.getElementById('pack-recurrence');
      var name = nameInput ? nameInput.value.trim() : '';
      var recurrence = recSelect ? recSelect.value : 'daily';
      var startDate = dateInput ? dateInput.value : '';

      if (!name) {
        showModalErrors({ errors: { name: 'Введите название пачки.' }, message: '' });
        return;
      }
      if (!startDate) {
        showModalErrors({ errors: { start_date: 'Укажите дату.' }, message: '' });
        return;
      }

      var payload = { name: name, recurrence: recurrence, start_date: startDate };
      var submit = document.getElementById('pack-submit');
      var isEdit = !!(modalState.pack && modalState.pack.id);
      modalState.submitting = true;
      if (submit) { submit.disabled = true; submit.textContent = 'Сохраняем…'; }

      try {
        if (isEdit) {
          var packId = modalState.pack.id;
          var data = await App.api(App.packsUrl(packId), { method: 'PATCH', body: payload });
          modal.close();
          App.toast(data.rescheduled ? 'Пачка обновлена, расписание пересчитано.' : 'Пачка обновлена.', 'success');
          App.emit('packs-changed', {
            action: 'pack-updated',
            packId: packId,
            pack: data.pack || null,
            rescheduled: !!data.rescheduled
          });
        } else {
          var created = await App.api(App.packsUrl(), { method: 'POST', body: payload });
          modal.close();
          if (created.pack && created.pack.id != null) {
            window.location.href = App.packPageUrl(created.pack.id);
          }
        }
      } catch (err) {
        showModalErrors(err);
        modalState.submitting = false;
        if (submit) {
          submit.disabled = false;
          submit.textContent = isEdit ? 'Сохранить' : 'Создать пачку';
        }
      }
    });
  }

  function askDelete(pack) {
    App.confirm({
      title: 'Удалить пачку?',
      text: 'Пачка «' + pack.name + '» и все её задания с напоминаниями будут удалены. Это действие нельзя отменить.',
      confirmLabel: 'Удалить',
      danger: true
    }).then(function (ok) {
      if (!ok) return;
      App.api(App.packsUrl(pack.id), { method: 'DELETE' }).then(function (data) {
        if (modal && modal.open) modal.close();
        App.toast('Пачка удалена.', 'success');
        App.emit('packs-changed', {
          action: 'pack-deleted',
          packId: pack.id,
          pack: null,
          deletedSeries: data.deleted_series,
          deletedCount: data.deleted_count
        });
      }).catch(function (err) {
        App.toast(err.message, 'error');
      });
    });
  }

  function openModal(options) {
    options = options || {};
    initModal();
    if (!modal) return;
    if (modal.open) modal.close();
    clearModalErrors();

    var pack = options.pack || null;
    var isEdit = !!(pack && pack.id);
    var today = config.today || App.toISO(new Date());
    modalState.pack = pack;

    App.fillSelect(
      document.getElementById('pack-recurrence'),
      App.recurrenceOptions(false),
      isEdit ? (pack.recurrence || 'daily') : (options.recurrence || 'daily')
    );
    document.getElementById('pack-start-date').value = isEdit ? (pack.start_date || today) : (options.start_date || today);
    document.getElementById('pack-name').value = isEdit ? (pack.name || '') : (options.name || '');
    document.getElementById('pack-id').value = isEdit ? pack.id : '';
    document.getElementById('pack-modal-eyebrow').textContent = isEdit ? 'Настройки пачки' : 'Новый список дел';
    document.getElementById('pack-modal-title').textContent = isEdit ? 'Изменить пачку' : 'Новая пачка';
    document.getElementById('pack-submit').textContent = isEdit ? 'Сохранить' : 'Создать пачку';
    document.getElementById('pack-delete').hidden = !isEdit;
    document.getElementById('pack-edit-note').hidden = !isEdit;

    updateDateChips();
    updateRecurrenceHint();
    if (typeof modal.showModal === 'function') modal.showModal();
    else modal.setAttribute('open', 'open');

    if (!isEdit) {
      var coarsePointer = false;
      try { coarsePointer = window.matchMedia('(pointer: coarse)').matches; } catch (e) {}
      if (!coarsePointer) {
        setTimeout(function () {
          if (!modal || !modal.open) return;
          var nameInput = document.getElementById('pack-name');
          if (!nameInput) return;
          try { nameInput.focus({ preventScroll: true }); } catch (e) { nameInput.focus(); }
          try { nameInput.setSelectionRange(nameInput.value.length, nameInput.value.length); } catch (e) {}
        }, 40);
      }
    }
  }

  window.PackUI = { open: openModal };

  document.addEventListener('click', function (event) {
    if (event.target.closest('[data-new-pack]')) {
      event.preventDefault();
      openModal({});
    }
  });

  // -------------------------------------------------------------------------
  // Страница списка пачек
  // -------------------------------------------------------------------------
  var page = document.getElementById('packs-page');
  if (!page) return;

  var area = document.getElementById('packs-area');
  var PACK_SUGGESTIONS = ['Утренняя рутина', 'Планы на работу', 'Вечерние дела', 'Уход за собой'];
  var state = {
    packs: [],
    standalone: [],
    requestSeq: 0,
    reloadTimer: null
  };

  function cacheKey() {
    var user = (config.user && config.user.username) || 'guest';
    return 'notiific-packs-' + user;
  }
  function cacheSave(packs, standalone) {
    try { localStorage.setItem(cacheKey(), JSON.stringify({ ts: Date.now(), packs: packs, standalone: standalone })); } catch (e) {}
  }
  function cacheLoad() {
    try {
      var raw = localStorage.getItem(cacheKey());
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      if (!parsed) return null;
      return { packs: parsed.packs || [], standalone: parsed.standalone || [] };
    } catch (e) { return null; }
  }

  function skeletons() {
    area.innerHTML = '<div class="skeleton-card"></div><div class="skeleton-card skeleton-card--short"></div><div class="skeleton-card"></div>';
  }

  function packCardHtml(pack) {
    var items = pack.items || [];
    var preview = items.slice(0, 4).map(function (item) {
      return '<li class="pack-card-item">' +
        '<span class="pack-card-time">' + (item.time ? App.esc(item.time) : 'Весь день') + '</span>' +
        '<span class="pack-card-item-title">' + App.esc(item.title) + '</span>' +
      '</li>';
    }).join('');
    var more = items.length > 4 ? '<li class="pack-card-more">и ещё ' + (items.length - 4) + '…</li>' : '';
    var countText = items.length + ' ' + App.pluralRu(items.length, 'задание', 'задания', 'заданий');
    var href = App.packPageUrl(pack.id);
    return '<article class="pack-card" data-pack-id="' + pack.id + '">' +
      '<div class="pack-card-top">' +
        '<span class="pack-card-icon" aria-hidden="true">' + App.icon('pack') + '</span>' +
        '<div class="pack-card-heading">' +
          '<h2 class="pack-card-title"><a class="pack-card-link" href="' + App.esc(href) + '">' + App.esc(pack.name) + '</a></h2>' +
          '<div class="pack-card-meta">' +
            '<span class="task-chip task-chip--series">' + App.icon('repeat') + App.esc(pack.recurrence_label) + '</span>' +
            '<span class="task-chip">' + App.icon('list') + countText + '</span>' +
            '<span class="task-chip">' + App.icon('calendar') + 'с ' + App.esc(App.dateShort(pack.start_date)) + '</span>' +
          '</div>' +
        '</div>' +
        '<button type="button" class="icon-btn icon-btn--bordered pack-card-edit" data-pack-edit="' + pack.id + '" aria-label="Изменить пачку «' + App.esc(pack.name) + '»" title="Изменить пачку">' + App.icon('edit') + '</button>' +
      '</div>' +
      (preview
        ? '<ul class="pack-card-items">' + preview + more + '</ul>'
        : '<p class="pack-card-empty">Пока пусто — откройте пачку и добавьте задания.</p>') +
      '<div class="pack-card-foot">' +
        '<a class="btn btn--soft btn--sm" href="' + App.esc(href) + '">Открыть пачку' + App.icon('arrow-right') + '</a>' +
      '</div>' +
    '</article>';
  }

  function standaloneCardHtml(item) {
    var chips = '<span class="task-chip task-chip--series">' + App.icon('repeat') + App.esc(item.recurrence_label) + '</span>';
    if (item.next_date) {
      var when = item.next_date === config.today ? 'Сегодня' : App.dateShort(item.next_date);
      chips += '<span class="task-chip">' + App.icon('calendar') + App.esc(when) + '</span>';
    }
    if (item.time) {
      chips += '<span class="task-chip">' + App.icon('clock') + App.esc(item.time) + '</span>';
    }
    return '<article class="standalone-card" data-standalone-id="' + item.id + '">' +
      '<div class="standalone-card-body">' +
        '<h3 class="standalone-card-title">' + App.esc(item.title) + '</h3>' +
        '<div class="standalone-card-meta">' + chips + '</div>' +
      '</div>' +
      '<button type="button" class="icon-btn icon-btn--bordered" data-standalone-edit="' + item.id + '" aria-label="Редактировать «' + App.esc(item.title) + '»" title="Редактировать">' + App.icon('edit') + '</button>' +
    '</article>';
  }

  function emptyHtml() {
    var suggestions = PACK_SUGGESTIONS.map(function (name) {
      return '<button type="button" class="chip" data-pack-suggest="' + App.esc(name) + '">' + App.esc(name) + '</button>';
    }).join('');
    return '<div class="empty-state packs-empty">' +
      '<span class="empty-art">' + App.icon('pack') + '</span>' +
      '<h3>Пока нет ни одной пачки</h3>' +
      '<p>Пачка — это список дел с общим повторением: например, каждое утро или по будням. Создайте пачку, добавьте в неё задания со временем, и они будут появляться в ежедневнике и присылать напоминания.</p>' +
      '<button type="button" class="btn btn--primary" data-new-pack>' + App.icon('plus') + ' Создать первую пачку</button>' +
      '<div class="pack-suggestions">' +
        '<span class="pack-suggestions-label">Или начните с готовой идеи:</span>' +
        '<div class="quick-chips">' + suggestions + '</div>' +
      '</div>' +
    '</div>';
  }

  function render() {
    var html = '';
    if (!state.packs.length) {
      html += emptyHtml();
    } else {
      html += '<div class="packs-grid">' + state.packs.map(packCardHtml).join('') + '</div>';
    }
    if (state.standalone.length) {
      html += '<section class="standalone-section">' +
        '<div class="section-head">' +
          '<div>' +
            '<p class="eyebrow">Не в пачках</p>' +
            '<h2 class="section-title">Отдельные повторяющиеся планы</h2>' +
          '</div>' +
        '</div>' +
        '<p class="section-lead">Эти планы повторяются сами по себе. Их можно отредактировать здесь или начать собирать в пачки.</p>' +
        '<div class="standalone-list">' + state.standalone.map(standaloneCardHtml).join('') + '</div>' +
      '</section>';
    }
    area.innerHTML = html;
  }

  async function loadList(options) {
    options = options || {};
    var seq = ++state.requestSeq;
    if (options.skeletons) skeletons();
    try {
      var data = await App.api(config.urls.packs);
      if (seq !== state.requestSeq) return;
      state.packs = data.packs || [];
      state.standalone = data.standalone || [];
      cacheSave(state.packs, state.standalone);
    } catch (err) {
      if (seq !== state.requestSeq) return;
      if (err && err.unauthorized) return;
      var cached = cacheLoad();
      if (cached) {
        state.packs = cached.packs;
        state.standalone = cached.standalone;
        if (!options.silentError) App.toast('Нет соединения — показаны сохранённые данные.', 'info');
      } else if (!options.keepOnError) {
        state.packs = [];
        state.standalone = [];
        area.innerHTML = '<div class="empty-state">' +
          '<span class="empty-art">' + App.icon('wifi-off') + '</span>' +
          '<h3>Не удалось загрузить пачки</h3>' +
          '<p>Проверьте подключение к интернету и попробуйте ещё раз.</p>' +
          '<button type="button" class="btn btn--soft" data-retry-packs>Повторить</button>' +
        '</div>';
        return;
      }
    }
    render();
  }

  function scheduleReload() {
    clearTimeout(state.reloadTimer);
    state.reloadTimer = setTimeout(function () {
      loadList({ silentError: true, keepOnError: true });
    }, 180);
  }

  area.addEventListener('click', function (event) {
    var editBtn = event.target.closest('[data-pack-edit]');
    if (editBtn) {
      var packId = Number(editBtn.dataset.packEdit);
      var pack = null;
      state.packs.forEach(function (p) { if (p.id === packId) pack = p; });
      if (pack) openModal({ pack: pack });
      return;
    }
    var suggestBtn = event.target.closest('[data-pack-suggest]');
    if (suggestBtn) {
      openModal({ name: suggestBtn.dataset.packSuggest });
      return;
    }
    var standaloneBtn = event.target.closest('[data-standalone-edit]');
    if (standaloneBtn) {
      var standaloneId = Number(standaloneBtn.dataset.standaloneEdit);
      var item = null;
      state.standalone.forEach(function (s) { if (s.id === standaloneId) item = s; });
      if (!item) return;
      if (item.task) {
        App.openTaskModal({ task: item.task });
      } else {
        App.toast('Не удалось открыть план для редактирования.', 'error');
      }
      return;
    }
    if (event.target.closest('[data-retry-packs]')) {
      loadList({ skeletons: true });
    }
  });

  App.on('packs-changed', scheduleReload);
  App.on('tasks-changed', scheduleReload);
  App.on('feed', scheduleReload);

  var lastFocusRefresh = 0;
  function onVisible() {
    if (document.hidden) return;
    var t = Date.now();
    if (t - lastFocusRefresh < 2500) return;
    lastFocusRefresh = t;
    loadList({ silentError: true, keepOnError: true });
  }
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('focus', onVisible);

  initModal();
  loadList({ skeletons: true });
})();
