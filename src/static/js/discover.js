// Discover rows load over htmx. A row whose request fails without a page
// (5xx, 404, network error) gets the same retry prompt the server renders.
(function () {
  function showRetry(event) {
    const row = event.detail.target;
    if (!row || !row.matches || !row.matches('[data-discover-row]')) return;
    const template = document.getElementById('discover-row-retry');
    if (!template) return;
    row.replaceChildren(template.content.cloneNode(true));
    const button = row.querySelector('[data-discover-retry]');
    if (button) button.setAttribute('hx-get', row.getAttribute('hx-get'));
    htmx.process(row);
    // No rail to page through: keep the row's prev/next buttons disabled
    const id = row.dataset.railId;
    document.querySelectorAll(`[data-rail-prev="${id}"], [data-rail-next="${id}"]`)
      .forEach((b) => { b.disabled = true; });
  }

  document.addEventListener('htmx:responseError', showRetry);
  document.addEventListener('htmx:sendError', showRetry);
})();
