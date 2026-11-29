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
  }

  document.addEventListener('htmx:responseError', showRetry);
  document.addEventListener('htmx:sendError', showRetry);
})();
