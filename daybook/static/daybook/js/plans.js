/* Мой день (Notific) — страница «Все планы»: фильтры, поиск, группы по датам */
(function () {
  'use strict';

  var App = window.App;
  if (!App) return;
  var config = App.config;

  var page = document.getElementById('plans-page');
  if (!page) return;

  var els = {
    search: document.getElementById('plans-search'),
    clear: document.getElementById('plans-search-clear'),
    tabs: document.getElementById('plans-tabs'),
    area: document.getElementById('plans-area')
  };

  var SCOPES = ['upcoming', 'overdue', 'done', 'all'];
  var state = {
    scope: SCOPES.indexOf(config.scope) !== -1 ? config.scope : 'upcoming',
    query: '',
    tasks: [],
    counts: {},
    requestSeq: 0,
    searchTimer: null
  };

  function plural(n, one, few, many) { return App.pluralRu(n, one, few, many); }

  function cacheKey() {
    var user = (config.user && config.user.username) || 'guest';
    return 'notiific-plans-' + user + '-' + state.scope + '-' + (state.query || '');
  }
  function cacheSave(data) {
    try { localStorage.setItem(cacheKey(), JSON.stringify({ ts: Date.now(), data: data })); } catch (e) {}
  }
  function cacheLoad() {
    try {
      var raw = localStorage.getItem(cacheKey());
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return parsed && parsed.data ? parsed.data : null;
    } catch (e) { return null; }
  }

  function updateTabs() {
    Array.prototype.forEach.call(els.tabs.querySelectorAll('[data-scope]'), function (tab) {
      var active = tab.dataset.scope === state.scope;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
      tab.tabIndex = active ? 0 : -1;
    });
    Array.prototype.forEach.call(els.tabs.querySelectorAll('[data-count]'), function (el) {
      var key = el.dataset.count;
      el.textContent = state.counts && state.counts[key] != null ? state.counts[key] : '0';
    });
  }

  function updateUrl() {
    try {
      var url = '/plans/' + (state.scope && state.scope !== 'upcoming' ? '?scope=' + encodeURIComponent(state.scope) : '');
      history.replaceState({ scope: state.scope }, '', url);
    } catch (e) {}
  }

  function skeletons() {
    els.area.innerHTML = '<div class="skeleton-card"></div><div class="skeleton-card skeleton-card--short"></div><div class="skeleton-card"></div>';
  }

  function emptyHtml() {
    var q = state.query;
    if (q) {
      return '<div class="empty-state">' +
        '<span class="empty-art">' + App.icon('search') + '</span>' +
        '<h3>Ничего не найдено</h3>' +
        '<p>По запросу «' + App.esc(q) + '» планов нет. Попробуйте изменить запрос или выбрать другой фильтр.</p>' +
        '<button type="button" class="btn btn--soft" data-clear-search>Сбросить поиск</button>' +
      '</div>';
    }
    if (state.scope === 'upcoming') {
      return '<div class="empty-state">' +
        '<span class="empty-art">' + App.icon('calendar') + '</span>' +
        '<h3>Впереди всё спокойно</h3>' +
        '<p>Предстоящих планов нет. Самое время запланировать что-то важное или приятное.</p>' +
        '<button type="button" class="btn btn--primary" data-new-task>' + App.icon('plus') + ' Новый план</button>' +
      '</div>';
    }
    if (state.scope === 'overdue') {
      return '<div class="empty-state">' +
        '<span class="empty-art">' + App.icon('check') + '</span>' +
        '<h3>Просроченных планов нет</h3>' +
        '<p>Вы всё делаете вовремя — так держать!</p>' +
      '</div>';
    }
    if (state.scope === 'done') {
      return '<div class="empty-state">' +
        '<span class="empty-art">' + App.icon('inbox') + '</span>' +
        '<h3>Пока ничего не выполнено</h3>' +
        '<p>Отмечайте выполненные планы — они появятся здесь, чтобы можно было оглянуться на сделанное.</p>' +
      '</div>';
    }
    return '<div class="empty-state">' +
      '<span class="empty-art">' + App.icon('inbox') + '</span>' +
      '<h3>Пока нет ни одного плана</h3>' +
      '<p>Создайте первый план — мы напомним заранее, вовремя и повторим, если вы ещё не начали.</p>' +
      '<button type="button" class="btn btn--primary" data-new-task>' + App.icon('plus') + ' Новый план</button>' +
    '</div>';
  }

  function renderList() {
    var tasks = state.tasks || [];
    if (!tasks.length) {
      els.area.innerHTML = emptyHtml();
      return;
    }
    var groups = [];
    var index = {};
    tasks.forEach(function (task) {
      if (!index[task.date]) {
        index[task.date] = { date: task.date, tasks: [] };
        groups.push(index[task.date]);
      }
      index[task.date].tasks.push(task);
    });

    var nowMs = App.now();
    var html = groups.map(function (group) {
      var count = group.tasks.length;
      var isPast = App.diffDays(group.date, config.today) < 0 && state.scope !== 'done';
      var countText = count + ' ' + plural(count, 'план', 'плана', 'планов');
      return '<section class="date-group' + (isPast ? ' is-past' : '') + '" data-date="' + group.date + '">' +
        '<div class="date-group-head">' +
          '<h2 class="date-group-title">' + App.esc(App.dateGroupTitle(group.date)) + '</h2>' +
          '<span class="date-group-count">' + countText + '</span>' +
        '</div>' +
        '<div class="tasks-list">' + group.tasks.map(function (task) {
          return App.renderTaskCard(task, { now: nowMs });
        }).join('') + '</div>' +
      '</section>';
    }).join('');
    els.area.innerHTML = html;
  }

  async function loadList(options) {
    options = options || {};
    var seq = ++state.requestSeq;
    updateTabs();
    updateUrl();
    if (options.skeletons) skeletons();

    var params = '?scope=' + encodeURIComponent(state.scope);
    if (state.query) params += '&q=' + encodeURIComponent(state.query);

    try {
      var data = await App.api(config.urls.tasks + params);
      if (seq !== state.requestSeq) return;
      state.tasks = data.tasks || [];
      state.counts = data.counts || {};
      App.tasks.setMany(state.tasks);
      cacheSave({ tasks: state.tasks, counts: state.counts });
    } catch (err) {
      if (seq !== state.requestSeq) return;
      if (err && err.unauthorized) return;
      var cached = cacheLoad();
      if (cached) {
        state.tasks = cached.tasks || [];
        state.counts = cached.counts || {};
        App.tasks.setMany(state.tasks);
        if (!options.silentError) App.toast('Нет соединения — показаны сохранённые данные.', 'info');
      } else if (!options.keepOnError) {
        state.tasks = [];
        if (!options.silentError) {
          els.area.innerHTML = '<div class="empty-state">' +
            '<span class="empty-art">' + App.icon('wifi-off') + '</span>' +
            '<h3>Не удалось загрузить планы</h3>' +
            '<p>Проверьте подключение к интернету и попробуйте ещё раз.</p>' +
            '<button type="button" class="btn btn--soft" data-retry-plans>Повторить</button>' +
          '</div>';
          return;
        }
      }
    }
    updateTabs();
    renderList();
  }

  function setScope(scope) {
    if (SCOPES.indexOf(scope) === -1 || scope === state.scope) return;
    state.scope = scope;
    loadList({ skeletons: true });
  }

  function setQuery(value, immediate) {
    state.query = (value || '').trim();
    if (els.clear) els.clear.hidden = !els.search.value;
    clearTimeout(state.searchTimer);
    if (immediate) {
      loadList({ skeletons: true });
    } else {
      state.searchTimer = setTimeout(function () {
        loadList({ skeletons: true });
      }, 260);
    }
  }

  els.tabs.addEventListener('click', function (event) {
    var tab = event.target.closest('[data-scope]');
    if (tab) setScope(tab.dataset.scope);
  });

  els.tabs.addEventListener('keydown', function (event) {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    var idx = SCOPES.indexOf(state.scope);
    var next = SCOPES[(idx + (event.key === 'ArrowRight' ? 1 : SCOPES.length - 1)) % SCOPES.length];
    setScope(next);
    var tab = els.tabs.querySelector('[data-scope="' + next + '"]');
    if (tab) tab.focus();
  });

  els.search.addEventListener('input', function () {
    setQuery(els.search.value, false);
  });
  els.search.addEventListener('search', function () {
    setQuery(els.search.value, false);
  });
  els.search.addEventListener('keydown', function (event) {
    if (event.key === 'Enter') {
      event.preventDefault();
      setQuery(els.search.value, true);
    }
  });
  els.clear.addEventListener('click', function () {
    els.search.value = '';
    setQuery('', true);
    els.search.focus();
  });

  els.area.addEventListener('click', function (event) {
    if (event.target.closest('[data-clear-search]')) {
      els.search.value = '';
      setQuery('', true);
      els.search.focus();
      return;
    }
    if (event.target.closest('[data-retry-plans]')) {
      loadList({ skeletons: true });
    }
  });

  App.on('tasks-changed', function () {
    loadList({ skeletons: false, silentError: true, keepOnError: true });
  });
  App.on('feed', function () {
    loadList({ skeletons: false, silentError: true, keepOnError: true });
  });

  var lastFocusRefresh = 0;
  function onVisible() {
    if (document.hidden) return;
    var t = Date.now();
    if (t - lastFocusRefresh < 2500) return;
    lastFocusRefresh = t;
    loadList({ skeletons: false, silentError: true, keepOnError: true });
  }
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('focus', onVisible);

  // Старт
  updateTabs();
  updateUrl();
  loadList({ skeletons: true });
})();
