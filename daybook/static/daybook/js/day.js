/* Мой день (Notific) — страница дня: полоса недели, быстрый ввод, задачи, сводка */
(function () {
  'use strict';

  var App = window.App;
  if (!App) return;
  var config = App.config;

  var page = document.getElementById('day-page');
  if (!page) return;

  var els = {
    eyebrow: document.getElementById('day-eyebrow'),
    num: document.getElementById('day-num'),
    month: document.getElementById('day-month'),
    year: document.getElementById('day-year'),
    prev: document.getElementById('day-prev'),
    next: document.getElementById('day-next'),
    todayBtn: document.getElementById('day-today-btn'),
    jump: document.getElementById('day-jump'),
    weekStrip: document.getElementById('week-strip'),
    quickForm: document.getElementById('quick-add'),
    quickInput: document.getElementById('quick-add-input'),
    quickTime: document.getElementById('quick-add-time'),
    quickMore: document.getElementById('quick-add-more'),
    tasksArea: document.getElementById('tasks-area'),
    ring: document.getElementById('ring-value'),
    percent: document.getElementById('progress-percent'),
    summaryTitle: document.getElementById('summary-title'),
    summarySub: document.getElementById('summary-sub'),
    statPlanned: document.getElementById('stat-planned'),
    statProgress: document.getElementById('stat-progress'),
    statDone: document.getElementById('stat-done'),
    nextCard: document.getElementById('next-reminder-card'),
    nextTitle: document.getElementById('next-reminder-title'),
    nextWhen: document.getElementById('next-reminder-when')
  };

  var RING_CIRCUMFERENCE = 2 * Math.PI * 30;
  var state = {
    date: config.day.date,
    weekStart: '',
    weekTasks: {},
    dayIds: [],
    loaded: false,
    loading: false,
    highlightId: new URLSearchParams(location.search).get('task')
  };

  var SUGGESTIONS = [
    { title: 'Позвонить родителям', time: '19:00', icon: 'phone' },
    { title: 'Выпить 8 стаканов воды', time: '', icon: 'sparkles' },
    { title: 'Разобрать почту', time: '11:00', icon: 'inbox' },
    { title: 'Прогулка 30 минут', time: '18:30', icon: 'alarm' }
  ];

  function cacheKey(kind, suffix) {
    var user = (config.user && config.user.username) || 'guest';
    return 'notiific-' + kind + '-' + user + '-' + suffix;
  }
  function cacheSave(key, data) {
    try { localStorage.setItem(key, JSON.stringify({ ts: Date.now(), data: data })); } catch (e) {}
  }
  function cacheLoad(key) {
    try {
      var raw = localStorage.getItem(key);
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return parsed && parsed.data ? parsed.data : null;
    } catch (e) { return null; }
  }

  function mondayOf(iso) {
    return App.addDays(iso, -App.weekdayIndex(iso));
  }

  function plural(n, one, few, many) { return App.pluralRu(n, one, few, many); }

  // -------------------------------------------------------------------------
  // Шапка и полоса недели
  // -------------------------------------------------------------------------
  function updateHeader() {
    var iso = state.date;
    var d = App.parseISO(iso);
    var months = config.locale.monthsGenitive || [];
    var weekdays = config.locale.weekdaysFull || [];
    var delta = App.diffDays(iso, config.today);
    var prefix = delta === 0 ? 'Сегодня · ' : (delta === 1 ? 'Завтра · ' : (delta === -1 ? 'Вчера · ' : ''));

    els.eyebrow.textContent = prefix + (weekdays[App.weekdayIndex(iso)] || '');
    els.num.textContent = d.getDate();
    els.month.textContent = months[d.getMonth()] || '';
    els.year.textContent = d.getFullYear();
    els.prev.setAttribute('href', '/day/' + App.addDays(iso, -1) + '/');
    els.next.setAttribute('href', '/day/' + App.addDays(iso, 1) + '/');
    if (els.jump) els.jump.value = iso;
    if (els.todayBtn) {
      els.todayBtn.disabled = delta === 0;
      els.todayBtn.classList.toggle('is-current', delta === 0);
    }
    document.title = (delta === 0 ? 'Сегодня' : d.getDate() + ' ' + (months[d.getMonth()] || '')) + ' — Мой день';
  }

  function dotsFor(iso) {
    var list = state.weekTasks[iso] || [];
    if (!list.length) return '';
    var dots = [];
    if (list.some(function (t) { return t.status === 'in_progress'; })) dots.push('week-day-dot week-day-dot--teal');
    if (list.some(function (t) { return t.status === 'planned'; })) dots.push('week-day-dot');
    if (list.some(function (t) { return t.status === 'missed'; })) dots.push('week-day-dot week-day-dot--missed');
    if (list.some(function (t) { return t.status === 'done'; })) dots.push('week-day-dot week-day-dot--done');
    if (!dots.length) dots.push('week-day-dot');
    return dots.slice(0, 3).map(function (c) { return '<span class="' + c + '"></span>'; }).join('');
  }

  function renderWeekStrip() {
    if (!state.weekStart) state.weekStart = mondayOf(state.date);
    var days = [];
    var shortNames = config.locale.weekdaysShort || [];
    for (var i = 0; i < 7; i++) {
      var iso = App.addDays(state.weekStart, i);
      var d = App.parseISO(iso);
      var classes = ['week-day'];
      if (iso === state.date) classes.push('is-selected');
      if (iso === config.today) classes.push('is-today');
      days.push(
        '<button type="button" class="' + classes.join(' ') + '" data-date="' + iso + '" aria-pressed="' + (iso === state.date ? 'true' : 'false') + '" aria-label="' + App.dateFullTitle(iso) + '">' +
          '<span class="week-day-name">' + (shortNames[i] || '') + '</span>' +
          '<span class="week-day-num">' + d.getDate() + '</span>' +
          '<span class="week-day-dots">' + dotsFor(iso) + '</span>' +
        '</button>'
      );
    }
    els.weekStrip.innerHTML = days.join('');
  }

  function groupByDate(tasks) {
    var map = {};
    (tasks || []).forEach(function (task) {
      if (!map[task.date]) map[task.date] = [];
      map[task.date].push(task);
    });
    return map;
  }

  // -------------------------------------------------------------------------
  // Загрузка данных
  // -------------------------------------------------------------------------
  async function loadWeek() {
    var start = state.weekStart;
    var end = App.addDays(start, 6);
    var key = cacheKey('week', start);
    try {
      var data = await App.api(config.urls.tasks + '?start=' + start + '&end=' + end);
      var tasks = data.tasks || [];
      App.tasks.setMany(tasks);
      state.weekTasks = groupByDate(tasks);
      cacheSave(key, tasks);
    } catch (err) {
      var cached = cacheLoad(key);
      if (cached) {
        App.tasks.setMany(cached);
        state.weekTasks = groupByDate(cached);
      }
    }
    renderWeekStrip();
  }

  function renderSkeletons() {
    els.tasksArea.innerHTML = '<div class="skeleton-card"></div><div class="skeleton-card skeleton-card--short"></div>';
  }

  async function loadDay(options) {
    options = options || {};
    var date = state.date;
    var key = cacheKey('day', date);
    if (options.skeleton) renderSkeletons();
    state.loading = true;
    try {
      var data = await App.api(config.urls.tasks + '?start=' + date + '&end=' + date);
      if (state.date !== date) return;
      var tasks = data.tasks || [];
      App.tasks.setMany(tasks);
      state.dayIds = tasks.map(function (t) { return t.id; });
      cacheSave(key, tasks);
      state.loaded = true;
    } catch (err) {
      if (state.date !== date) return;
      if (err && err.unauthorized) return;
      var cached = cacheLoad(key);
      if (cached) {
        App.tasks.setMany(cached);
        state.dayIds = cached.map(function (t) { return t.id; });
        state.loaded = true;
        if (!options.silentError) App.toast('Нет соединения — показаны сохранённые данные.', 'info');
      } else if (!options.silentError) {
        els.tasksArea.innerHTML = '<div class="empty-state"><span class="empty-art">' + App.icon('wifi-off') + '</span><h3>Не удалось загрузить планы</h3><p>Проверьте подключение к интернету и попробуйте ещё раз.</p><button type="button" class="btn btn--soft" id="day-retry">Повторить</button></div>';
        return;
      }
    } finally {
      state.loading = false;
    }
    if (state.date !== date) return;
    renderTasks();
    renderSummary();
  }

  async function refreshAll(options) {
    state.weekStart = mondayOf(state.date);
    await Promise.all([loadWeek(), loadDay(options)]);
  }

  // -------------------------------------------------------------------------
  // Отрисовка задач
  // -------------------------------------------------------------------------
  function currentDayTasks() {
    return state.dayIds.map(function (id) { return App.tasks.get(id); }).filter(Boolean);
  }

  function emptyStateHtml() {
    var chips = SUGGESTIONS.map(function (s) {
      return '<button type="button" class="chip" data-suggest-title="' + App.esc(s.title) + '" data-suggest-time="' + App.esc(s.time) + '">' + App.icon(s.icon) + ' ' + App.esc(s.title) + '</button>';
    }).join('');
    return '<div class="empty-state">' +
      '<span class="empty-art">' + App.icon('inbox') + '</span>' +
      '<h3>На этот день пока нет планов</h3>' +
      '<p>Запишите первое дело в строке выше — мы напомним заранее, вовремя и повторим, если вы ещё не начали.</p>' +
      '<div class="empty-chips">' + chips + '</div>' +
    '</div>';
  }

  function groupHtml(title, modifier, tasks, nowMs) {
    if (!tasks.length) return '';
    return '<section class="task-group task-group--' + modifier + '" data-group="' + modifier + '">' +
      '<div class="task-group-head"><h2 class="task-group-title">' + title + '</h2><span class="task-group-count">' + tasks.length + '</span></div>' +
      '<div class="tasks-list">' + tasks.map(function (t) { return App.renderTaskCard(t, { now: nowMs }); }).join('') + '</div>' +
    '</section>';
  }

  function renderTasks() {
    var nowMs = App.now();
    var tasks = currentDayTasks();
    if (!tasks.length) {
      els.tasksArea.innerHTML = emptyStateHtml();
      return;
    }
    var inProgress = tasks.filter(function (t) { return t.status === 'in_progress'; });
    var planned = tasks.filter(function (t) { return t.status === 'planned'; });
    var missed = tasks.filter(function (t) { return t.status === 'missed'; });
    var done = tasks.filter(function (t) { return t.status === 'done'; });

    var html = groupHtml('В работе', 'in_progress', inProgress, nowMs) +
      groupHtml('Запланировано', 'planned', planned, nowMs) +
      groupHtml('Пропущено', 'missed', missed, nowMs) +
      groupHtml('Выполнено', 'done', done, nowMs);
    els.tasksArea.innerHTML = html;

    if (state.highlightId) {
      var card = els.tasksArea.querySelector('.task-card[data-task-id="' + state.highlightId + '"]');
      state.highlightId = null;
      if (card) {
        setTimeout(function () {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' });
          card.classList.add('is-highlight');
          setTimeout(function () { card.classList.remove('is-highlight'); }, 2000);
        }, 80);
      }
    }
  }

  function renderSummary() {
    var tasks = currentDayTasks();
    var total = tasks.length;
    var done = tasks.filter(function (t) { return t.status === 'done'; }).length;
    var inProgress = tasks.filter(function (t) { return t.status === 'in_progress'; }).length;
    var planned = tasks.filter(function (t) { return t.status === 'planned'; }).length;
    var missed = tasks.filter(function (t) { return t.status === 'missed'; }).length;
    var remaining = total - done - missed;
    var percent = total ? Math.round((done / total) * 100) : 0;

    if (els.ring) {
      els.ring.style.strokeDasharray = RING_CIRCUMFERENCE.toFixed(2);
      els.ring.style.strokeDashoffset = (RING_CIRCUMFERENCE * (1 - percent / 100)).toFixed(2);
    }
    if (els.percent) els.percent.textContent = percent + '%';
    if (els.statPlanned) els.statPlanned.textContent = planned;
    if (els.statProgress) els.statProgress.textContent = inProgress;
    if (els.statDone) els.statDone.textContent = done;

    if (!total) {
      els.summaryTitle.textContent = 'Пока пусто';
      els.summarySub.textContent = 'Запишите первый план на этот день.';
    } else if (done === total) {
      els.summaryTitle.textContent = 'Всё готово!';
      els.summarySub.textContent = 'Все планы на этот день выполнены. Можно отдыхать.';
    } else if (remaining === 0) {
      els.summaryTitle.textContent = 'Планы на день закрыты';
      els.summarySub.textContent = 'Выполнено: ' + done + ' · пропущено: ' + missed + '.';
    } else {
      var tail = missed > 0 ? ' · ' + missed + ' пропущено' : '';
      els.summaryTitle.textContent = 'Осталось ' + remaining + ' ' + plural(remaining, 'план', 'плана', 'планов');
      if (inProgress > 0) {
        els.summarySub.textContent = inProgress + ' в работе · ' + done + ' выполнено' + tail;
      } else if (done > 0) {
        els.summarySub.textContent = done + ' выполнено' + tail + '. Нажмите «Начинаю», когда приступите к делу.';
      } else {
        els.summarySub.textContent = 'Нажмите «Начинаю», когда приступите к делу, — повторы остановятся.';
      }
    }

    // Ближайшее напоминание среди запланированных
    var withReminder = tasks.filter(function (t) { return t.status === 'planned' && t.next_notify_ts; });
    if (withReminder.length && els.nextCard) {
      withReminder.sort(function (a, b) { return a.next_notify_ts - b.next_notify_ts; });
      var nearest = withReminder[0];
      els.nextTitle.textContent = nearest.title;
      var nowMs = App.now();
      if (nearest.next_notify_ts <= nowMs && nearest.next_notify_label) {
        els.nextWhen.textContent = 'Напоминание отправляется ' + nearest.next_notify_label + '.';
      } else {
        els.nextWhen.textContent = 'Напомним ' + (nearest.next_notify_label || 'скоро') + ' · ' + (nearest.remind_label || '');
      }
      els.nextCard.hidden = false;
    } else if (els.nextCard) {
      els.nextCard.hidden = true;
    }
  }

  // -------------------------------------------------------------------------
  // Навигация по датам
  // -------------------------------------------------------------------------
  function urlForDate(iso) {
    return iso === config.today ? '/today/' : '/day/' + iso + '/';
  }

  function navigate(iso, options) {
    options = options || {};
    if (!iso) return;
    var normalized = App.toISO(App.parseISO(iso));
    state.date = normalized;
    state.highlightId = null;
    state.loaded = false;
    var newWeekStart = mondayOf(normalized);
    if (newWeekStart !== state.weekStart) {
      state.weekStart = newWeekStart;
      state.weekTasks = {};
    }
    updateHeader();
    renderWeekStrip();
    if (!options.fromHistory) {
      try {
        if (options.replace) history.replaceState({ date: normalized }, '', urlForDate(normalized));
        else history.pushState({ date: normalized }, '', urlForDate(normalized));
      } catch (e) {}
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
    refreshAll({ skeleton: true });
  }

  // -------------------------------------------------------------------------
  // Обработчики
  // -------------------------------------------------------------------------
  els.weekStrip.addEventListener('click', function (event) {
    var btn = event.target.closest('.week-day');
    if (!btn) return;
    navigate(btn.dataset.date);
  });

  els.prev.addEventListener('click', function (event) {
    event.preventDefault();
    navigate(App.addDays(state.date, -1));
  });
  els.next.addEventListener('click', function (event) {
    event.preventDefault();
    navigate(App.addDays(state.date, 1));
  });
  els.todayBtn.addEventListener('click', function () {
    if (state.date !== config.today) navigate(config.today);
  });
  els.jump.addEventListener('change', function () {
    if (els.jump.value) navigate(els.jump.value);
  });

  window.addEventListener('popstate', function () {
    var path = location.pathname;
    var date = null;
    if (path === '/today/' || path === '/today') date = config.today;
    else {
      var match = path.match(/^\/day\/(\d{4}-\d{2}-\d{2})\/?$/);
      if (match) date = match[1];
    }
    if (!date) return;
    state.highlightId = new URLSearchParams(location.search).get('task');
    navigate(date, { fromHistory: true });
  });

  // Быстрое добавление
  els.quickForm.addEventListener('submit', async function (event) {
    event.preventDefault();
    var title = els.quickInput.value.trim();
    if (!title) {
      els.quickInput.focus();
      App.toast('Введите название плана.', 'info');
      return;
    }
    var submitBtn = els.quickForm.querySelector('.quick-add-submit');
    var time = els.quickTime.value || null;
    submitBtn.disabled = true;
    try {
      var data = await App.api(config.urls.tasks, {
        method: 'POST',
        body: { title: title, date: state.date, time: time }
      });
      App.tasks.upsert(data.task);
      els.quickInput.value = '';
      els.quickTime.value = '';
      App.toast('План добавлен.', 'success');
      App.emit('tasks-changed', { task: data.task, action: 'created', source: 'quick' });
      els.quickInput.focus();
    } catch (err) {
      App.toast(err.message, 'error');
      if (err.errors && err.errors.title) els.quickInput.focus();
    } finally {
      submitBtn.disabled = false;
    }
  });

  els.quickMore.addEventListener('click', function () {
    var title = els.quickInput.value.trim();
    var time = els.quickTime.value || null;
    els.quickInput.value = '';
    els.quickTime.value = '';
    App.openTaskModal({ date: state.date, title: title, time: time });
  });

  // Подсказки в пустом состоянии и кнопка «Повторить»
  els.tasksArea.addEventListener('click', function (event) {
    var chip = event.target.closest('[data-suggest-title]');
    if (chip) {
      els.quickInput.value = chip.dataset.suggestTitle || '';
      els.quickTime.value = chip.dataset.suggestTime || '';
      els.quickInput.focus();
      return;
    }
    if (event.target.closest('#day-retry')) {
      refreshAll({ skeleton: true });
    }
  });

  // Реакция на изменения из других частей приложения
  App.on('tasks-changed', function () {
    refreshAll();
  });
  App.on('feed', function () {
    refreshAll({ silentError: true });
  });
  App.on('tick', function () {
    if (!state.loaded) return;
    renderTasks();
    renderSummary();
  });

  var lastFocusRefresh = 0;
  function onVisible() {
    if (document.hidden) return;
    var t = Date.now();
    if (t - lastFocusRefresh < 2500) return;
    lastFocusRefresh = t;
    refreshAll({ silentError: true });
  }
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('focus', onVisible);

  // Старт
  updateHeader();
  state.weekStart = mondayOf(state.date);
  renderWeekStrip();
  refreshAll();
})();
