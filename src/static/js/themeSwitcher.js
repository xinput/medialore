(function () {
  var STORAGE_KEY = 'medialore-theme';
  var META_COLORS = { light: '#F5F7FA', dark: '#0B0F14' };

  function systemIsDark() {
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  }

  function effectiveTheme(pref) {
    if (pref === 'light' || pref === 'dark') return pref;
    return systemIsDark() ? 'dark' : 'light';
  }

  function applyTheme(pref) {
    var root = document.documentElement;
    if (pref === 'light' || pref === 'dark') {
      root.setAttribute('data-theme', pref);
      root.style.colorScheme = pref;
    } else {
      root.removeAttribute('data-theme');
      root.style.colorScheme = 'light dark';
    }
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      // A page can pin the colour (the always-dark Wrapped story does)
      var pinned = root.dataset.themeColor;
      meta.setAttribute('content', pinned || META_COLORS[effectiveTheme(pref)]);
    }
  }

  // Storage can throw (Safari private mode, blocked site data): the theme
  // then only lasts for the page view.
  function readStored() {
    try {
      return localStorage.getItem(STORAGE_KEY);
    } catch (e) {
      return null;
    }
  }

  function setTheme(pref) {
    try {
      localStorage.setItem(STORAGE_KEY, pref);
    } catch (e) {
      // not persisted
    }
    applyTheme(pref);
  }

  function getTheme() {
    var stored = readStored();
    return stored === 'light' || stored === 'dark' ? stored : 'system';
  }

  applyTheme(readStored());

  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () {
    if (getTheme() === 'system') applyTheme('system');
  });

  window.MedialoreTheme = { get: getTheme, set: setTheme };
})();
