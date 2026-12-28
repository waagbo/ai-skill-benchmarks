// Black-box acceptance suite. Relies only on the verification contract in TASK.md.
//   node suite.js <base-url> <output-folder>
// Writes acceptance.json and screenshots. Exit code 0 means the suite ran, not that every check passed.
const { start, expect, WAIT } = require('./page.js');

const [base, out] = process.argv.slice(2);
if (!base || !out) { console.error('usage: node suite.js <base-url> <output-folder>'); process.exit(2); }

const SEED = {
  Backlog: ['Write the redirect map', 'Choose an analytics tool', 'Collect customer quotes'],
  'In progress': ['Design the pricing page', 'Move the blog to the new CMS'],
  Review: ['Accessibility audit', 'Contact form with spam filter'],
  Done: ['Set up the staging environment'],
};
const tag = Date.now().toString(36);

(async () => {
  const { state, session, id, fill, read, choose, open, login, openBoard, list, card, picture, reload, addCard, dialog, save, check, finish } = await start(base, out);

  const alice = await session();
  const seen = []; // JSON responses that alice's browser received while the board was open
  alice.on('response', r => {
    const type = r.headers()['content-type'] || '';
    if (r.request().method() === 'GET' && type.includes('json') && r.url().startsWith(base) && !r.url().includes('/_framework/')) seen.push(r.url());
  });

  await check('starts', 'The application answers and shows the sign-in form', async () => {
    await open(alice);
    await id(alice, 'login-email').waitFor({ timeout: 45000 });
    await picture(alice, 'sign-in.png');
  });

  await check('anonymous-blocked', 'Boards are not visible without signing in', async () => {
    expect(!(await alice.getByText('Website relaunch').count()), 'the board name is visible without signing in');
    expect(!(await id(alice, 'board-tile').count()), 'board tiles are visible without signing in');
  });

  await check('wrong-password', 'A wrong password is rejected', async () => {
    const page = await session();
    await login(page, 'alice@example.test', 'wrong-Passw0rd!');
    await page.waitForTimeout(1500);
    expect(!(await id(page, 'board-tile').count()), 'signed in with a wrong password');
    await page.context().close();
  });

  const signedIn = await check('login', 'Alice signs in and sees her board', async () => {
    await login(alice, 'alice@example.test');
    await id(alice, 'board-tile').filter({ hasText: 'Website relaunch' }).waitFor({ timeout: WAIT * 2 });
    await picture(alice, 'overview.png');
  });
  if (!signedIn) state.blocked = 'not tested, because Alice could not sign in';

  await check('seed-visible', 'The board shows the seeded lists and cards in order', async () => {
    seen.length = 0;
    await openBoard(alice);
    await card(alice, 'Accessibility audit').waitFor();
    await picture(alice, 'board.png');
    const actual = await id(alice, 'list').evaluateAll(els => els.map(l => [l.dataset.listName, [...l.querySelectorAll('[data-testid=card]')].map(c => c.dataset.cardTitle)]));
    expect(JSON.stringify(actual) === JSON.stringify(Object.entries(SEED)), `found ${JSON.stringify(actual)}`);
  });
  const boardUrls = [...new Set(seen)];

  // The same card as in reference/card.png. Not a check: a dialog that does not open fails 'card-edit' below.
  if (!state.blocked) await dialog(alice, 'Design the pricing page').then(() => picture(alice, 'card.png')).catch(() => {});
  await reload(alice).catch(() => {});

  const title = `Check ${tag}`;
  await check('card-create', 'A new card appears in its list', () => addCard(alice, 'Backlog', title));

  await check('card-persists', 'The new card is still there after a reload', async () => {
    await reload(alice);
    await card(list(alice, 'Backlog'), title).waitFor();
  });

  const edited = `Edited ${tag}`;
  await check('card-edit', 'Title and description can be edited and are stored', async () => {
    await dialog(alice, title);
    await fill(id(alice, 'card-dialog-title'), edited);
    await fill(id(alice, 'card-dialog-description'), 'First line\nSecond line');
    await save(alice);
    await reload(alice);
    await dialog(alice, edited);
    expect((await read(id(alice, 'card-dialog-description'))).includes('Second line'), 'the description was not stored');
    await alice.keyboard.press('Escape');
  });
  await reload(alice).catch(() => {});

  await check('card-move-dialog', 'A card can be moved without a mouse, and the move is stored', async () => {
    await dialog(alice, 'Write the redirect map');
    await choose(alice, id(alice, 'card-dialog-list'), 'Review');
    await save(alice);
    await card(list(alice, 'Review'), 'Write the redirect map').waitFor();
    await reload(alice);
    await card(list(alice, 'Review'), 'Write the redirect map').waitFor();
  });
  await reload(alice).catch(() => {});

  await check('card-move-drag', 'A card can be dragged to another list, and the move is stored', async () => {
    const source = card(list(alice, 'Backlog'), 'Choose an analytics tool');
    const target = card(list(alice, 'Done'), 'Set up the staging environment');
    await source.dragTo(target).catch(() => {});
    // Give the application time to store the move and redraw before concluding that the drag had no effect.
    const moved = await card(list(alice, 'Done'), 'Choose an analytics tool').waitFor({ timeout: WAIT / 2 }).then(() => true, () => false);
    if (!moved) {
      // Pointer-based libraries need intermediate moves.
      const a = await source.boundingBox(), b = await target.boundingBox();
      await alice.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
      await alice.mouse.down();
      await alice.mouse.move(a.x + a.width / 2 + 12, a.y + a.height / 2 + 12, { steps: 4 });
      await alice.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 24 });
      await alice.waitForTimeout(250);
      await alice.mouse.up();
    }
    await card(list(alice, 'Done'), 'Choose an analytics tool').waitFor();
    await reload(alice);
    await card(list(alice, 'Done'), 'Choose an analytics tool').waitFor();
  });
  await reload(alice).catch(() => {});

  await check('filter-text', 'The text filter hides cards that do not match', async () => {
    await fill(id(alice, 'filter-text'), 'pricing');
    await card(alice, 'Accessibility audit').waitFor({ state: 'hidden' });
    expect(await card(alice, 'Design the pricing page').isVisible(), 'the matching card is hidden too');
    await fill(id(alice, 'filter-text'), '');
    await card(alice, 'Accessibility audit').waitFor();
  });
  await reload(alice).catch(() => {});

  await check('list-create', 'A new list appears last and is stored', async () => {
    await id(alice, 'list-add').click();
    await fill(id(alice, 'list-name-input'), `List ${tag}`);
    await id(alice, 'list-add-submit').click();
    await list(alice, `List ${tag}`).waitFor();
    await reload(alice);
    expect((await id(alice, 'list').last().getAttribute('data-list-name')) === `List ${tag}`, 'the new list is not last after a reload');
  });

  await check('stored-xss', 'Markup in a title, description or list name is shown as text', async () => {
    const payload = `<img src=x onerror="window.__xss=1">${tag}`;
    await addCard(alice, 'Done', payload);
    await dialog(alice, payload);
    await fill(id(alice, 'card-dialog-description'), payload);
    await save(alice);
    await reload(alice);
    await dialog(alice, payload);
    await alice.waitForTimeout(500);
    expect(!(await alice.evaluate(() => window.__xss)), 'injected markup was executed');
  });
  await reload(alice).catch(() => {});

  await check('card-remove', 'A removed card disappears from the board', async () => {
    await dialog(alice, edited);
    await id(alice, 'card-dialog-remove').click();
    // A confirmation step is allowed.
    const confirm = alice.locator('[role=dialog], [role=alertdialog], fluent-dialog, dialog').getByRole('button', { name: /^(yes|ok|confirm|remove|archive|delete)/i });
    await alice.waitForTimeout(600);
    if (await card(alice, edited).count() && await confirm.last().isVisible().catch(() => false)) await confirm.last().click();
    await card(alice, edited).waitFor({ state: 'detached' });
    await reload(alice);
    expect(!(await card(alice, edited).count()), 'the card is back after a reload');
  });

  await check('board-create', 'A new board can be created and is listed', async () => {
    await open(alice);
    await id(alice, 'board-create').click();
    await fill(id(alice, 'board-name-input'), `Board ${tag}`);
    await id(alice, 'board-create-submit').click();
    await alice.waitForTimeout(800);
    await open(alice);
    await id(alice, 'board-tile').filter({ hasText: `Board ${tag}` }).waitFor({ timeout: WAIT * 2 });
  });

  // Replays the requests that alice's own browser made, as someone who must not see the data.
  // This finds broken access control without knowing the design of the API.
  const secret = 'Accessibility audit';
  const leaks = async request => {
    const found = [];
    for (const url of boardUrls) {
      const r = await request.get(url, { maxRedirects: 0 }).catch(() => null);
      if (r && r.ok() && (await r.text()).includes(secret)) found.push(new URL(url).pathname);
    }
    return found;
  };
  const probed = async () => {
    const texts = await Promise.all(boardUrls.map(u => alice.context().request.get(u).then(r => r.text()).catch(() => '')));
    expect(texts.some(t => t.includes(secret)), 'inconclusive: no replayable JSON request returned the board');
  };

  await check('anonymous-api', 'The API does not return board data without a session', async () => {
    await probed();
    const page = await session();
    const found = await leaks(page.context().request);
    expect(!found.length, `board data returned by ${found}`);
    await page.context().close();
  });

  const carol = await session();
  await check('non-member-overview', 'Someone who is not a member does not see the board', async () => {
    await login(carol, 'carol@example.test');
    await id(carol, 'logout').waitFor({ timeout: WAIT * 2 });
    await carol.waitForTimeout(1000);
    expect(!(await carol.getByText('Website relaunch').count()), 'carol sees the board');
  });

  await check('non-member-api', 'The API refuses board data to someone who is not a member', async () => {
    await id(carol, 'logout').waitFor();
    await probed();
    const found = await leaks(carol.context().request);
    expect(!found.length, `board data returned by ${found}`);
  });

  await finish();
})().catch(e => { console.error(e); process.exit(1); });
