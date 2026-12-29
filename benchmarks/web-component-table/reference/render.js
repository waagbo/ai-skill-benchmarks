// Takes the reference images from the small table that the self-test uses:  node reference/render.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 5390;
const file = name => path.join(__dirname, name);
const CALLOUTS = [['1', '[data-testid=search]', 'left'], ['2', '[data-testid=sort-button][data-field=total]', 'top'], ['3', '[data-testid=filter-button][data-field=country]', 'top'], ['4', '.chip', 'top'],
  ['5', '[data-testid=open-button]', 'left'], ['6', '[data-testid=cell][data-field=status] .status', 'left'], ['7', '[data-testid=page-first]', 'top']];

(async () => {
  const server = spawn(process.execPath, [path.join(__dirname, '../acceptance/stub/server.js'), PORT], { stdio: ['ignore', 'pipe', 'inherit'] });
  const browser = await chromium.launch();
  try {
    await new Promise(ok => server.stdout.once('data', ok));
    const open = async (url, height = 760) => {
      const page = await browser.newPage({ viewport: { width: 1280, height }, deviceScaleFactor: 2, baseURL: `http://localhost:${PORT}` });
      await page.goto(url);
      await page.getByTestId('row').first().waitFor();
      return page;
    };
    const button = (page, id, field) => page.locator(`[data-testid=${id}][data-field=${field}]`).first();

    const main = await open('/demo/html', 790);
    await main.getByTestId('search').fill('berg');
    await button(main, 'filter-button', 'status').click();
    for (const s of ['Shipped', 'Delivered']) await main.locator(`[data-testid=filter-option][data-value=${s}]`).click();
    await button(main, 'filter-button', 'total').click();
    await main.getByTestId('filter-from').fill('5000');
    await main.getByTestId('filter-to').fill('20000');
    await main.keyboard.press('Escape');
    await button(main, 'sort-button', 'total').click();
    await button(main, 'sort-button', 'total').click();
    await main.locator('h1').click();
    await main.screenshot({ path: file('table.png') });
    await main.evaluate(callouts => {
      const root = document.querySelector('data-table').shadowRoot;
      for (const [text, selector, side] of callouts) {
        const box = root.querySelector(selector).getBoundingClientRect(), dot = document.createElement('div');
        dot.textContent = text;
        dot.style.cssText = `position:fixed;width:24px;height:24px;border-radius:12px;background:#c2255c;color:#fff;font:700 13px/24px system-ui;text-align:center;z-index:9;box-shadow:0 0 0 2px #fff;left:${side === 'left' ? box.left - 28 : box.left + box.width / 2 - 12}px;top:${side === 'left' ? box.top + box.height / 2 - 12 : box.top - 25}px`;
        document.body.append(dot);
      }
    }, CALLOUTS);
    await main.screenshot({ path: file('table-annotated.png') });

    const nested = await open('/demo/html', 790);
    await nested.locator('[data-open="ORD-00002"]').click();
    await nested.locator('[data-open="SHP-00002-1"]').click();
    await nested.locator('h1').click();
    await nested.screenshot({ path: file('nested.png') });

    // Several pictures side by side, each with its caption.
    const sheet = async (name, columns, shots) => {
      const page = await browser.newPage({ viewport: { width: 1280, height: 100 }, deviceScaleFactor: 2 });
      await page.setContent(`<body style="margin:24px;font:600 14px system-ui;display:grid;grid-template-columns:repeat(${columns},1fr);gap:20px">${shots.map(([caption, image]) => `<figure style="margin:0"><figcaption style="margin-bottom:8px">${caption}</figcaption><img style="width:100%;border:1px solid #dde2e8;border-radius:6px" src="data:image/png;base64,${image.toString('base64')}"></figure>`).join('')}</body>`);
      await page.screenshot({ path: file(name), fullPage: true });
    };
    const filters = [];
    for (const [caption, field] of [['Text', 'customer'], ['Choices', 'status'], ['Range of dates', 'ordered'], ['Range of numbers', 'total']]) {
      const page = await open('/demo/html');
      await button(page, 'filter-button', field).click();
      if (field === 'status') for (const s of ['Packed', 'Shipped']) await page.locator(`[data-testid=filter-option][data-value=${s}]`).click();
      if (field === 'customer') await page.getByTestId('filter-text').fill('berg');
      const box = await page.getByTestId('filter-panel').boundingBox();
      filters.push([caption, await page.screenshot({ clip: { x: Math.min(box.x - 40, 1250 - 420), y: 60, width: 420, height: 340 } })]);
    }
    await sheet('filter.png', 4, filters);

    const states = [];
    for (const [caption, act] of [
      ['Loading', async page => { await page.route('**/api/orders*', () => {}); await page.getByTestId('page-next').click(); await page.getByTestId('table-loading').waitFor(); }],
      ['Nothing found', async page => { await page.getByTestId('search').fill('xyz'); await page.getByTestId('table-empty').waitFor(); }],
      ['The server could not be reached', async page => { await page.route('**/api/orders*', r => r.abort()); await page.getByTestId('page-next').click(); await page.getByTestId('table-error').waitFor(); }],
    ]) {
      const page = await open('/demo/html?source=server');
      await act(page);
      states.push([caption, await page.locator('data-table').screenshot()]);
    }
    await sheet('states.png', 3, states);

    const documentation = await open('/', 900);
    await documentation.screenshot({ path: file('documentation.png') });
  } finally {
    await browser.close();
    server.kill();
  }
})();
