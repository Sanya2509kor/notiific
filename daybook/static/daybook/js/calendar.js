/* Мой день (Notific) — календарь на месяц */
(function () {
  'use strict';

  var App = window.App;
  if (!App) return;
  var config = App.config;

  var page = document.getElementById('cal-page');
  if (!page) return;

  var els = {
    month: document.getElementById('cal-month'),
    grid: document.getElementById('cal-grid'),
    loading: document.getElementById('cal-loading'),
    prev: document.getElementById('cal-prev'),
    next: document.getElementById('cal-next'),
    today: document.getElementById('cal-today')
  };

  var state = {
    year: config.calendar.year,
    month: config.calendar.month,
    tasksByDate: {},
    requestSeq: 0
  };

  // Восстановить месяц из ссылки (?y=2027&m=3)
  (function restoreFromUrl() {
    var params = new URLSearchParams(location.search);
    var y = Number(params.get('y'));
    var m = Number(params.get('m'));
    if (y >= 2000 && y <= 2100 && m >= 1 && m <= 12) {
      state.year = y;
      state.month = m;
    }
  })();

  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function isoOf(d) { return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }

  function cacheKey() {
    var user = (config.user && config.user.username) || 'guest';
    return 'notiific-cal-' + user + '-' + state.year + '-' + pad2(state.month);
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

  function monthLabel() {
    var months = config.locale.months || [];
    return (months[state.month] || '') + ' ' + state.year;
  }

  function gridStartDate() {
    var first = new Date(state.year, state.month - 1, 1);
    var offset = (first.getDay() + 6) % 7;
    return new Date(state.year, state.month - 1, 1 - offset);
  }

  function rangeIso() {
    var start = gridStartDate();
    var end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 41);
    return { start: isoOf(start), end: isoOf(end) };
  }

  function groupByDate(tasks) {
    var map = {};
    (tasks || []).forEach(function (task) {
      if (!map[task.date]) map[task.date] = [];
      map[task.date].push(task);
    });
    return map;
  }

  function eventVariant(task) {
    if (task.status === 'done') return 'done';
    if (task.status === 'in_progress') return 'in_progress';
    if (task.status === 'missed') return 'missed';
    if (task.priority === 'high') return 'high';
    return '';
  }

  function eventsHtml(list) {
    var shown = list.slice(0, 3);
    var html = shown.map(function (task) {
      var variant = eventVariant(task);
      var cls = 'cal-event' + (variant ? ' cal-event--' + variant : '');
      var timeText = task.time ? App.esc(task.time) : 'Весь';
      var tooltip = App.esc((task.time ? task.time + ' · ' : 'Весь день · ') + task.title);
      return '<span class="' + cls + '" title="' + tooltip + '">' +
        '<span class="cal-event-time">' + timeText + '</span>' +
        '<span class="cal-event-title">' + App.esc(task.title) + '</span>' +
      '</span>';
    }).join('');
    if (list.length > shown.length) {
      html += '<span class="cal-more">+' + (list.length - shown.length) + ' ещё</span>';
    }
    return html;
  }

  function dotsHtml(list) {
    var dots = list.slice(0, 4).map(function (task) {
      var variant = eventVariant(task);
      var cls = 'cal-dot' + (variant ? ' cal-dot--' + variant : '');
      return '<span class="' + cls + '"></span>';
    }).join('');
    return '<span class="cal-dots" aria-hidden="true">' + dots + '</span>';
  }

  function renderGrid() {
    var start = gridStartDate();
    var today = config.today;
    var cells = [];
    for (var i = 0; i < 42; i++) {
      var d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
      var iso = isoOf(d);
      var isOther = d.getMonth() !== state.month - 1 || d.getFullYear() !== state.year;
      var isToday = iso === today;
      var weekday = (d.getDay() + 6) % 7;
      var classes = ['cal-cell'];
      if (isOther) classes.push('is-other-month');
      if (isToday) classes.push('is-today');
      if (weekday >= 5) classes.push('is-weekend');

      var list = state.tasksByDate[iso] || [];
      var href = isToday ? '/today/' : '/day/' + iso + '/';
      var label = App.dateFullTitle(iso) + (isToday ? ' (сегодня)' : '');

      cells.push(
        '<div class="' + classes.join(' ') + '" data-date="' + iso + '">' +
          '<a class="cal-cell-main" href="' + href + '" aria-label="' + App.esc(label) + ', планов: ' + list.length + '">' +
            '<span class="cal-daynum">' + d.getDate() + '</span>' +
            '<span class="cal-events">' + eventsHtml(list) + '</span>' +
            dotsHtml(list) +
          '</a>' +
          '<button type="button" class="cal-cell-add" data-add-date="' + iso + '" aria-label="Добавить план на ' + App.esc(App.dateShort(iso)) + '" title="Добавить план">' + App.icon('plus') + '</button>' +
        '</div>'
      );
    }
    els.grid.innerHTML = cells.join('');
  }

  function updateChrome() {
    els.month.textContent = monthLabel();
    try {
      var url = '/calendar/?y=' + state.year + '&m=' + state.month;
      history.replaceState({ year: state.year, month: state.month }, '', url);
    } catch (e) {}
  }

  function applyTasks(tasks) {
    App.tasks.setMany(tasks);
    state.tasksByDate = groupByDate(tasks);
    renderGrid();
  }

  async function loadMonth(options) {
    options = options || {};
    var seq = ++state.requestSeq;
    var range = rangeIso();
    updateChrome();

    if (options.useCache !== false) {
      var cachedBefore = cacheLoad();
      if (cachedBefore) {
        applyTasks(cachedBefore);
      } else {
        state.tasksByDate = {};
        renderGrid();
      }
    }
    if (options.showLoading !== false) els.loading.hidden = false;

    try {
      var data = await App.api(config.urls.tasks + '?start=' + range.start + '&end=' + range.end);
      if (seq !== state.requestSeq) return;
      var tasks = data.tasks || [];
      cacheSave(tasks);
      applyTasks(tasks);
    } catch (err) {
      if (seq !== state.requestSeq) return;
      if (err && err.unauthorized) return;
      var cached = cacheLoad();
      if (cached) {
        applyTasks(cached);
        if (!options.silentError) App.toast('Нет соединения — показаны сохранённые данные.', 'info');
      } else {
        applyTasks([]);
        if (!options.silentError) App.toast('Не удалось загрузить календарь. Проверьте соединение.', 'error');
      }
    } finally {
      if (seq === state.requestSeq) els.loading.hidden = true;
    }
  }

  function shiftMonth(delta) {
    var d = new Date(state.year, state.month - 1 + delta, 1);
    state.year = d.getFullYear();
    state.month = d.getMonth() + 1;
    loadMonth();
  }

  els.prev.addEventListener('click', function () { shiftMonth(-1); });
  els.next.addEventListener('click', function () { shiftMonth(1); });
  els.today.addEventListener('click', function () {
    var today = App.parseISO(config.today);
    state.year = today.getFullYear();
    state.month = today.getMonth() + 1;
    loadMonth();
  });

  els.grid.addEventListener('click', function (event) {
    var addBtn = event.target.closest('.cal-cell-add');
    if (addBtn) {
      event.preventDefault();
      event.stopPropagation();
      App.openTaskModal({ date: addBtn.dataset.addDate });
      return;
    }
    var link = event.target.closest('.cal-cell-main');
    if (link) return; // обычный переход по ссылке
    var cell = event.target.closest('.cal-cell');
    if (cell) {
      var anchor = cell.querySelector('.cal-cell-main');
      if (anchor) location.href = anchor.getAttribute('href');
    }
  });

  App.on('tasks-changed', function () { loadMonth({ showLoading: false }); });
  App.on('feed', function () { loadMonth({ showLoading: false, silentError: true }); });

  var lastFocusRefresh = 0;
  function onVisible() {
    if (document.hidden) return;
    var t = Date.now();
    if (t - lastFocusRefresh < 2500) return;
    lastFocusRefresh = t;
    loadMonth({ showLoading: false, silentError: true });
  }
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('focus', onVisible);

  // Старт
  updateChrome();
  loadMonth();
})();
