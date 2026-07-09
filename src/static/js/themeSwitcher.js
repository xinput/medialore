(function () {
  var STORAGE_KEY = 'almanac-theme';
  var META_COLORS = { light: '#f7f7f9', dark: '#14131c' };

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
      meta.setAttribute('content', META_COLORS[effectiveTheme(pref)]);
    }
  }

  function setTheme(pref) {
    localStorage.setItem(STORAGE_KEY, pref);
    applyTheme(pref);
  }

  function getTheme() {
    var stored = localStorage.getItem(STORAGE_KEY);
    return stored === 'light' || stored === 'dark' ? stored : 'system';
  }

  applyTheme(localStorage.getItem(STORAGE_KEY));

  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () {
    if (getTheme() === 'system') applyTheme('system');
  });

  window.AlmanacTheme = { get: getTheme, set: setTheme };
})();
