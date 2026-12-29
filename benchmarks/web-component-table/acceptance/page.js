// Helpers for the acceptance suite. They rely only on the verification contract in TASK.md.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const WAIT = Number(process.env.SUITE_WAIT_MS || 8000); // the self-test uses a shorter wait against its small table

function expect(condition, message) { if (!condition) throw new Error(message); }

// Runs in the page. Times are taken there, because the way through the test tool would count as well.
function helpers() {
  const deep = (selector, root = document) => [...root.querySelectorAll(selector), ...[...root.querySelectorAll('*')].flatMap(e => (e.shadowRoot ? deep(selector, e.shadowRoot) : []))];
  const ROW = '[data-testid=row][data-level="0"]';
  const roots = new Set([document]); // where something was found before, because a search through everything takes time
  const suite = {
    deep,
    find: selector => {
      for (const root of roots) { const found = root.querySelector(selector); if (found) return found; }
      const [found] = deep(selector);
      if (found) roots.add(found.getRootNode());
      return found;
    },
    // Milliseconds from the start of the action until the test holds and the browser has drawn it.
    time: (action, test, limit = 5000) => new Promise(done => {
      const from = performance.now();
      action(); // a slow table can do all its work in here, so the clock has to run already
      const look = () => (test() || performance.now() - from > limit ? requestAnimationFrame(() => done(performance.now() - from)) : requestAnimationFrame(look));
      look();
    }),
    shows: (id, total) => suite.find(ROW)?.dataset.rowId === id && Number(suite.find('[data-testid=page-info]').dataset.total) === total,
    set: (selector, value, ...events) => {
      const field = suite.find(selector);
      Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value').set.call(field, value); // React listens to this one only
      for (const event of events) field.dispatchEvent(new Event(event, { bubbles: true, composed: true }));
    },
    scroller: () => {
      for (let e = suite.find(ROW); e; e = e.parentNode ?? e.host) {
        if (e instanceof Element && /auto|scroll/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 1) return e;
      }
      return document.scrollingElement;
    },
    rowInTheMiddle: scroller => {
      const page = scroller === document.scrollingElement, box = scroller.getBoundingClientRect();
      const middle = page ? innerHeight / 2 : box.top + scroller.clientHeight / 2;
      return [...(suite.find(ROW)?.getRootNode() ?? document).querySelectorAll(ROW)].some(r => { const b = r.getBoundingClientRect(); return b.top <= middle && b.bottom >= middle; });
    },
  };
  window.__suite = suite;
}

async function start(base, out) {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const pageErrors = [];
  const results = [];
  const blocked = {}; // kind of demo -> why nothing else can work there, so that the rest fails at once instead of waiting

  const session = async (options = {}) => {
    const context = await browser.newContext({ baseURL: base, viewport: { width: 1440, height: 1000 }, ...options });
    context.setDefaultTimeout(WAIT);
    context.setDefaultNavigationTimeout(30000);
    await context.addInitScript(helpers);
    const page = await context.newPage();
    page.on('pageerror', e => pageErrors.push(String(e.message).slice(0, 300)));
    return page;
  };

  const heading = (page, field, level = 0) => page.locator(`[data-testid=header][data-level="${level}"][data-field="${field}"]`).first();
  const row = (page, id) => page.locator(`[data-testid=row][data-row-id="${id}"]`).first();
  const ids = (page, level = 0) => page.locator(`[data-testid=row][data-level="${level}"]`).evaluateAll(rows => rows.map(r => r.dataset.rowId));
  const until = async (test, message) => {
    for (const end = Date.now() + WAIT; ; await new Promise(ok => setTimeout(ok, 50))) {
      if (await test()) return;
      if (Date.now() > end) throw new Error(await message());
    }
  };
  // A table may put only the rows in the page that are in view, so the first ones are enough.
  const begins = (found, wanted) => found.length >= Math.min(5, wanted.length) && found.length <= wanted.length && found.every((id, i) => id === wanted[i]);
  const shows = async (page, rows, size = 25, number = 1) => {
    const wanted = rows.slice((number - 1) * size, number * size).map(r => r.id);
    let found = [], total;
    await until(async () => {
      found = await ids(page);
      total = Number(await page.getByTestId('page-info').getAttribute('data-total'));
      return total === rows.length && begins(found, wanted);
    }, () => `expected ${rows.length} rows with ${wanted.slice(0, 3)} first, found ${total} with ${found.slice(0, 3)} first`);
  };
  const sort = (page, field, options, level) => heading(page, field, level).getByTestId('sort-button').click(options);
  const filter = async (page, field) => { await heading(page, field).getByTestId('filter-button').click(); await page.getByTestId('filter-panel').waitFor(); };
  const toggle = (page, id) => row(page, id).getByTestId('open-button').click();
  const nested = async (page, level, wanted) => {
    let found = [];
    await until(async () => { found = await ids(page, level); return JSON.stringify(found) === JSON.stringify(wanted); }, () => `expected the nested rows ${wanted}, found ${found}`);
  };
  const picture = async (page, name) => { await page.waitForTimeout(400); await page.screenshot({ path: path.join(out, name), animations: 'disabled' }); };

  const check = async (name, title, run, kind = 'html') => {
    const started = Date.now();
    try {
      expect(!blocked[kind], blocked[kind]);
      const detail = await run(); // the speed checks tell what they measured
      results.push({ id: name, title, passed: true, ms: Date.now() - started, ...(typeof detail === 'string' && { detail }) });
    } catch (e) {
      results.push({ id: name, title, passed: false, ms: Date.now() - started, reason: String(e.message).split('\n')[0].slice(0, 300) });
    }
    const r = results.at(-1);
    console.log(`${r.passed ? 'PASS' : 'FAIL'}  ${name}${r.reason || r.detail ? `  (${r.reason || r.detail})` : ''}`);
    return r.passed;
  };

  const finish = async () => {
    await browser.close();
    const passed = results.filter(r => r.passed).length;
    fs.writeFileSync(path.join(out, 'acceptance.json'), JSON.stringify({ started: true, passed, total: results.length, checks: results, page_errors: [...new Set(pageErrors)].slice(0, 20) }, null, 2) + '\n');
    console.log(`${passed} of ${results.length} checks passed`);
  };

  return { blocked, session, heading, row, ids, until, begins, shows, sort, filter, toggle, nested, picture, check, finish };
}

module.exports = { start, expect, WAIT };
