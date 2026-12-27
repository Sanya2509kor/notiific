/* Мой день (Notific) — страница настроек: тихие часы */
(function () {
  'use strict';

  function init() {
    var form = document.getElementById('settings-form');
    if (!form) return;
    var toggle = form.querySelector('.switch-input');
    var times = document.getElementById('quiet-times');
    if (!toggle || !times) return;

    function sync() {
      var on = !!toggle.checked;
      times.classList.toggle('is-disabled', !on);
      times.setAttribute('aria-disabled', on ? 'false' : 'true');
      Array.prototype.forEach.call(times.querySelectorAll('input'), function (input) {
        input.tabIndex = on ? 0 : -1;
      });
    }

    toggle.addEventListener('change', sync);
    sync();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
