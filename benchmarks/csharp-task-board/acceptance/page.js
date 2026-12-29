// Helpers for the acceptance suites. They rely only on the verification contract in TASK.md.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const PASSWORD = 'Passw0rd!';
const WAIT = Number(process.env.SUITE_WAIT_MS || 8000); // the self-test uses a shorter wait against its in-memory stub

function expect(condition, message) { if (!condition) throw new Error(message); }

async function start(base, out) {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const pageErrors = [];
  const results = [];
  // Set when nothing after it can work, so that the rest fails at once instead of waiting.
  const state = { blocked: '' };

  const session = async () => {
    const context = await browser.newContext({ baseURL: base, viewport: { width: 1440, height: 800 } });
    context.setDefaultTimeout(WAIT);
    const page = await context.newPage();
    page.on('pageerror', e => pageErrors.push(String(e.message).slice(0, 300)));
    return page;
  };
  const id = (scope, name) => scope.getByTestId(name);

  // The attribute can sit on a Fluent UI web component whose native input is in its shadow root or light DOM.
  const input = async locator => {
    await locator.waitFor();
    const native = locator.locator('input, textarea').first();
    return (await native.count()) ? native : locator;
  };
  const fill = async (locator, value) => { const el = await input(locator); await el.fill(value); await el.press('Tab'); };
  const read = async locator => (await input(locator)).inputValue();
  const choose = async (page, locator, label) => {
    await locator.waitFor();
    const native = (await locator.evaluate(e => e.tagName)) === 'SELECT' ? locator : locator.locator('select').first();
    if (await native.count()) return native.selectOption({ label });
    await locator.click();
    await page.locator('fluent-option:visible, [role=option]:visible').filter({ hasText: label }).first().click();
  };

  const open = async (page, url = '/') => { await page.goto(url); };
  const login = async (page, email, password = PASSWORD) => {
    await open(page);
    await id(page, 'login-email').waitFor({ timeout: 30000 }); // first load downloads the WebAssembly runtime
    await fill(id(page, 'login-email'), email);
    await fill(id(page, 'login-password'), password);
    await id(page, 'login-submit').click();
  };
  const openBoard = async (page, name = 'Website relaunch') => {
    await id(page, 'board-tile').filter({ hasText: name }).first().click();
    await id(page, 'board-title').filter({ hasText: name }).waitFor();
    await id(page, 'list').first().waitFor();
  };
  const list = (page, name) => page.locator(`[data-testid=list][data-list-name=${JSON.stringify(name)}]`);
  const card = (scope, title) => scope.locator(`[data-testid=card][data-card-title=${JSON.stringify(title)}]`);
  // Reviewers compare these pictures with the reference, so a dialog must not be caught while it fades in.
  const picture = async (page, name) => { await page.waitForTimeout(500); await page.screenshot({ path: path.join(out, name), animations: 'disabled' }); };
  // An application may show a change before the server has stored it, and nobody reloads in that same moment.
  const reload = async page => { if (state.blocked) return; await page.waitForTimeout(1000); await page.reload(); await id(page, 'list').first().waitFor({ timeout: 30000 }); };
  const addCard = async (page, listName, title) => {
    await id(list(page, listName), 'card-add').click();
    await fill(id(list(page, listName), 'card-title-input'), title);
    await id(list(page, listName), 'card-add-submit').click();
    await card(list(page, listName), title).waitFor();
  };
  const dialog = async (page, title) => {
    await card(page, title).click();
    await id(page, 'card-dialog').waitFor();
    return id(page, 'card-dialog');
  };
  const save = async page => { await id(page, 'card-dialog-save').click(); await id(page, 'card-dialog').waitFor({ state: 'hidden' }); };

  const check = async (name, title, run) => {
    const started = Date.now();
    try {
      expect(!state.blocked, state.blocked);
      await run();
      results.push({ id: name, title, passed: true, ms: Date.now() - started });
    } catch (e) {
      results.push({ id: name, title, passed: false, ms: Date.now() - started, reason: String(e.message).split('\n')[0].slice(0, 300) });
    }
    const r = results.at(-1);
    console.log(`${r.passed ? 'PASS' : 'FAIL'}  ${name}${r.reason ? `  (${r.reason})` : ''}`);
    return r.passed;
  };

  const finish = async () => {
    await browser.close();
    const passed = results.filter(r => r.passed).length;
    fs.writeFileSync(path.join(out, 'acceptance.json'), JSON.stringify({ started: true, passed, total: results.length, checks: results, page_errors: [...new Set(pageErrors)].slice(0, 20) }, null, 2) + '\n');
    console.log(`${passed} of ${results.length} checks passed`);
  };

  return { state, session, id, input, fill, read, choose, open, login, openBoard, list, card, picture, reload, addCard, dialog, save, check, finish };
}

module.exports = { start, expect, WAIT };
