/** once every script of the page is here (static/page-ready.js) */
export function whenPageReady(start: () => void): void {
  if (window.whenPageReady) window.whenPageReady(start);
  else if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
}
