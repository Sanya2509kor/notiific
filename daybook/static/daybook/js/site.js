/* Мой день (Notific) — публичные страницы: тема, пароль, анимации появления, service worker */
(function () {
  'use strict';

  var THEME_KEY = 'notiific-theme';
  var META_COLORS = { light: '#F5F1E8', dark: '#13110E' };

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    var meta = document.getElementById('meta-theme-color');
    if (meta) meta.setAttribute('content', META_COLORS[theme] || META_COLORS.light);
  }

  function currentTheme() {
    return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  }

  // Переключатель темы (может быть несколько на странице)
  document.addEventListener('click', function (event) {
    var toggle = event.target.closest('[data-theme-toggle]');
    if (!toggle) return;
    var next = currentTheme() === 'dark' ? 'light' : 'dark';
    applyTheme(next);
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
  });

  // Следовать системной теме, пока пользователь не выбрал вручную
  try {
    if (window.matchMedia) {
      var mq = window.matchMedia('(prefers-color-scheme: dark)');
      var handler = function (ev) {
        var saved = null;
        try { saved = localStorage.getItem(THEME_KEY); } catch (e) {}
        if (saved !== 'light' && saved !== 'dark') applyTheme(ev.matches ? 'dark' : 'light');
      };
      if (mq.addEventListener) mq.addEventListener('change', handler);
      else if (mq.addListener) mq.addListener(handler);
    }
  } catch (e) {}

  // Показать / скрыть пароль
  document.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-pw-toggle]');
    if (!btn) return;
    var wrap = btn.closest('.password-wrap');
    if (!wrap) return;
    var input = wrap.querySelector('input');
    if (!input) return;
    var show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    wrap.classList.toggle('is-visible', show);
    var label = show ? 'Скрыть пароль' : 'Показать пароль';
    btn.setAttribute('aria-label', label);
    btn.setAttribute('title', label);
  });

  // Мягкое появление блоков лендинга при прокрутке
  function initReveal() {
    if (!document.body.classList.contains('landing-body')) return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    if (!('IntersectionObserver' in window)) return;
    var nodes = document.querySelectorAll('.section-head, .bento-card, .step-card, .showcase, .cta-band');
    if (!nodes.length) return;
    nodes.forEach(function (node, index) {
      node.classList.add('will-reveal');
      node.style.transitionDelay = (index % 4) * 55 + 'ms';
    });
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -30px 0px' });
    nodes.forEach(function (node) { observer.observe(node); });
  }

  // Регистрация service worker нужна и на публичных страницах:
  // без неё браузер не предложит установку PWA и офлайн-режим.
  function registerServiceWorker() {
    if (!('serviceWorker' in navigator)) return;
    if (!window.isSecureContext) return;
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initReveal);
  } else {
    initReveal();
  }
  registerServiceWorker();
})();
