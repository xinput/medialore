// "Install Medialore" card on Home.
// Chromium (Android, desktop) fires beforeinstallprompt: show an Install
// button that opens the browser's install dialog. iOS Safari has no install
// API, so it gets "Share, then Add to Home Screen" instructions instead.
// Hidden when already installed, and for 30 days after it is dismissed.
(function () {
  var DISMISS_KEY = 'almanac-install-dismissed';
  var DISMISS_DAYS = 30;
  var deferredPrompt = null;

  function isStandalone() {
    return (
      window.matchMedia('(display-mode: standalone)').matches ||
      window.navigator.standalone === true
    );
  }

  function isIosSafari() {
    var ua = window.navigator.userAgent;
    var isIos = /iPad|iPhone|iPod/.test(ua) ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    // In-app browsers and other iOS browsers cannot add to the home screen
    return isIos && /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS|GSA/.test(ua);
  }

  function wasDismissed() {
    try {
      var at = Number(localStorage.getItem(DISMISS_KEY));
      return at && Date.now() - at < DISMISS_DAYS * 24 * 60 * 60 * 1000;
    } catch (e) {
      return false;
    }
  }

  function show(mode) {
    var card = document.getElementById('install-prompt');
    if (!card || isStandalone() || wasDismissed()) return;
    card.querySelectorAll('[data-install-mode]').forEach(function (el) {
      el.hidden = el.getAttribute('data-install-mode') !== mode;
    });
    card.hidden = false;
  }

  function hide() {
    var card = document.getElementById('install-prompt');
    if (card) card.hidden = true;
  }

  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferredPrompt = event;
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () { show('prompt'); });
    } else {
      show('prompt');
    }
  });

  window.addEventListener('appinstalled', hide);

  document.addEventListener('DOMContentLoaded', function () {
    var card = document.getElementById('install-prompt');
    if (!card) return;

    if (isIosSafari()) show('ios');

    var installButton = card.querySelector('[data-install-action="install"]');
    if (installButton) {
      installButton.addEventListener('click', function () {
        if (!deferredPrompt) return;
        deferredPrompt.prompt();
        deferredPrompt.userChoice.finally(function () {
          deferredPrompt = null;
          hide();
        });
      });
    }

    var dismissButton = card.querySelector('[data-install-action="dismiss"]');
    if (dismissButton) {
      dismissButton.addEventListener('click', function () {
        try {
          localStorage.setItem(DISMISS_KEY, String(Date.now()));
        } catch (e) {
          // private mode: just hide it for this page view
        }
        hide();
      });
    }
  });
})();
