// The demo site with the small table:  node server.js <port> [fault]
const http = require('http');
const fs = require('fs');
const path = require('path');

const [port, fault = ''] = process.argv.slice(2);
const script = name => fs.readFileSync(path.join(__dirname, name), 'utf8').replace('%FAULT%', fault);
const page = kind => `<!doctype html><html lang="en"><meta charset="utf-8"><title>Orders</title>
<style>body{margin:32px auto;max-width:1180px;padding:0 24px;font:15px/1.5 system-ui,"Segoe UI",sans-serif;color-scheme:light dark;background:light-dark(#fff,#0f1318)}h1{font-size:22px;margin:0 0 16px}</style>
<h1>Orders</h1><data-table data-kind="${kind}"></data-table><script type="module">import { show } from '/orders.js'; show(document.querySelector('data-table'), new URLSearchParams(location.search).get('source'));</script></html>`;

(async () => {
  const orders = (await import('../../data/generate.mjs')).orders();
  // The same rules as in the browser. The module needs these two names to load outside a browser.
  globalThis.HTMLElement = class {}; globalThis.customElements = { define() {} };
  const { select } = await import(`data:text/javascript,${encodeURIComponent(script('data-table.js'))}`);
  const { COLUMNS, DETAIL } = await import(`data:text/javascript,${encodeURIComponent(script('orders.js').replace(/^import .*$/m, ''))}`);
  const ordinal = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

  http.createServer((request, response) => {
    const url = new URL(request.url, 'http://localhost');
    const send = (type, body) => { response.writeHead(200, { 'content-type': type }); response.end(body); };
    if (url.pathname === '/') return send('text/html', fault === 'no-docs' ? '<h1>Data table</h1>' : fs.readFileSync(path.join(__dirname, 'documentation.html')));
    if (/^\/demo\/(html|react|blazor)$/.test(url.pathname)) return send('text/html', page(url.pathname.slice(6)));
    if (/^\/(data-table|orders)\.js$/.test(url.pathname)) return send('text/javascript', script(url.pathname.slice(1)));
    if (url.pathname === '/api/all') return send('application/json', JSON.stringify(orders));
    if (url.pathname === '/api/orders') {
      const { page: n, size, ...choices } = JSON.parse(url.searchParams.get('choices'));
      let rows = select(orders, COLUMNS, choices, DETAIL);
      if (fault === 'other-order' && choices.sort[0]?.field === 'customer') rows = [...rows].sort((a, b) => ordinal(a.customer, b.customer));
      const some = size === 'all' ? rows : rows.slice((n - 1) * size, n * size);
      return send('application/json', JSON.stringify({ rows: some, total: rows.length, ...(fault === 'loads-all' && { everything: orders.map(o => o.id) }) }));
    }
    response.writeHead(404).end();
  }).listen(Number(port), () => console.log(`listening on ${port}`));
})();
