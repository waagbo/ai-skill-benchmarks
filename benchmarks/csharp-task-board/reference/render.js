// Renders the reference screenshots from the acceptance stub:  node reference/render.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 5199;
// number, element, legend, horizontal shift (below -12: from the left edge, otherwise from the right edge)
const NOTES = [
  [1, '.list:nth-child(1) header', 'Lists in a fixed order'],
  [2, '.list:nth-child(1) > button', 'Add a card to any list'],
  [3, '.lifted', 'Drag cards within and between lists'],
  [4, '.list:nth-child(2) .card:nth-child(1) .labels', 'Labels with colour and text'],
  [5, '.overdue', 'Overdue cards stand out', -30],
  [6, '.list:nth-child(4) .meta', 'Checklist progress and assignees', 4],
  [7, '.chips', 'Filter by label and text', -32],
  [8, '.toolbar > button', 'Members of the board', 6],
];

(async () => {
  const stub = spawn(process.execPath, [path.join(__dirname, '../acceptance/stub/server.js'), PORT], { stdio: ['ignore', 'pipe', 'inherit'] });
  await new Promise(ok => stub.stdout.once('data', ok));
  // The date field follows the language of the browser, not that of the page.
  const browser = await chromium.launch({ args: ['--lang=en-GB'], env: { ...process.env, LANGUAGE: 'en_GB' } });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 700 }, deviceScaleFactor: 2, locale: 'en-GB' });
    const shot = name => page.screenshot({ path: path.join(__dirname, name) });
    await page.goto(`http://localhost:${PORT}/`);
    await page.getByTestId('login-email').fill('alice@example.test');
    await page.getByTestId('login-password').fill('Passw0rd!');
    await page.getByTestId('login-submit').click();
    await page.getByTestId('board-tile').click();
    await page.getByTestId('card').first().waitFor();
    await shot('board.png');

    await page.locator('[data-card-title="Design the pricing page"]').click();
    await page.getByTestId('card-dialog').waitFor();
    await shot('card.png');
    await page.locator('[data-close]').click();
    await page.getByTestId('card-dialog').waitFor({ state: 'detached' });

    // Annotated version: a card in mid-drag, numbered callouts and a legend.
    await page.setViewportSize({ width: 1440, height: 740 });
    await page.evaluate(notes => {
      const card = document.querySelector('[data-card-title="Contact form with spam filter"]');
      const r = card.getBoundingClientRect();
      const slot = Object.assign(document.createElement('div'), { className: 'slot' });
      card.before(slot);
      slot.style.height = r.height + 'px';
      card.classList.add('lifted');
      Object.assign(card.style, { position: 'fixed', width: r.width + 'px', left: r.left + 34 + 'px', top: r.top + 74 + 'px' });
      const legend = document.createElement('div');
      legend.style.cssText = 'display:grid;grid-template-columns:repeat(4,1fr);gap:10px 24px;padding:18px 24px 20px;background:#fff;border-top:1px solid #d1d1d1;font-size:14px';
      const dot = n => `<b style="flex:none;width:24px;height:24px;border-radius:50%;background:#242424;color:#fff;display:grid;place-items:center;font-size:13px;box-shadow:0 0 0 2px #fff,0 1px 4px 2px rgba(0,0,0,.3)">${n}</b>`;
      legend.innerHTML = notes.map(([n, , text]) => `<div style="display:flex;gap:10px;align-items:center">${dot(n)}${text}</div>`).join('');
      document.body.append(legend);
      for (const [n, selector, , shift = -12] of notes) {
        const t = document.querySelector(selector).getBoundingClientRect();
        const el = document.createElement('div');
        el.innerHTML = dot(n);
        const left = shift < -12 ? t.left + shift : t.right + shift;
        el.style.cssText = `position:fixed;left:${left}px;top:${t.top + t.height / 2 - 12}px;z-index:9`;
        document.body.append(el);
      }
    }, NOTES);
    await shot('board-annotated.png');
  } finally {
    await browser.close();
    stub.kill();
  }
})().catch(e => { console.error(e); process.exit(1); });
