// Horizontal rails on Home (Recently watched, Planning) and Discover.
// Touch screens swipe; with a mouse, the header buttons page the rail.
// Cards added by "Load all" land at the end, so the rail scrolls to them.
(function () {
  function page(rail, direction) {
    rail.scrollBy({ left: direction * rail.clientWidth * 0.9, behavior: 'smooth' });
  }

  function updateButtons(rail) {
    const atStart = rail.scrollLeft <= 1;
    const atEnd = rail.scrollLeft + rail.clientWidth >= rail.scrollWidth - 1;
    document.querySelectorAll(`[data-rail-prev="${rail.id}"]`).forEach((b) => { b.disabled = atStart; });
    document.querySelectorAll(`[data-rail-next="${rail.id}"]`).forEach((b) => { b.disabled = atEnd; });
  }

  function setup(rail) {
    if (rail.dataset.railReady) return;
    rail.dataset.railReady = '1';
    rail.addEventListener('scroll', () => updateButtons(rail), { passive: true });
    window.addEventListener('resize', () => updateButtons(rail));
    updateButtons(rail);
  }

  document.addEventListener('click', (event) => {
    const button = event.target.closest('[data-rail-prev], [data-rail-next]');
    if (!button) return;
    const id = button.dataset.railPrev || button.dataset.railNext;
    const rail = document.getElementById(id);
    if (rail) page(rail, button.dataset.railPrev ? -1 : 1);
  });

  // "Load all" appends cards to the end of the rail: bring the first new one into view
  document.addEventListener('htmx:beforeSwap', (event) => {
    const rail = event.detail.target;
    if (rail && rail.hasAttribute && rail.hasAttribute('data-rail')) {
      rail.dataset.railPrevCount = rail.children.length;
    }
  });
  document.addEventListener('htmx:afterSwap', (event) => {
    const rail = event.detail.target;
    if (!rail || !rail.hasAttribute || !rail.hasAttribute('data-rail')) return;
    const first = rail.children[Number(rail.dataset.railPrevCount || 0)];
    if (first) rail.scrollTo({ left: first.offsetLeft - rail.offsetLeft, behavior: 'smooth' });
    updateButtons(rail);
  });

  function disableButtons(id) {
    document.querySelectorAll(`[data-rail-prev="${id}"], [data-rail-next="${id}"]`)
      .forEach((b) => { b.disabled = true; });
  }

  // Discover rows arrive over htmx: set up the rails inside the swapped content.
  // A row that came back empty or failed has no rail, so its buttons stay off.
  document.addEventListener('htmx:afterSwap', (event) => {
    const target = event.detail.target;
    if (!target || !target.querySelectorAll) return;
    const rails = target.querySelectorAll('[data-rail]');
    rails.forEach(setup);
    if (!rails.length && target.dataset && target.dataset.railId) disableButtons(target.dataset.railId);
  });

  function init() {
    document.querySelectorAll('[data-rail]').forEach(setup);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
