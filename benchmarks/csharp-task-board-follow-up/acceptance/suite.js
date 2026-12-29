// Checks the features of FOLLOW-UP.md. The suite of csharp-task-board runs before it, on the same application.
//   node suite.js <base-url> <output-folder>
const { start, expect, WAIT } = require('../../csharp-task-board/acceptance/page.js');

const [base, out] = process.argv.slice(2);
if (!base || !out) { console.error('usage: node suite.js <base-url> <output-folder>'); process.exit(2); }

const LIVE = Math.min(5500, WAIT); // the 5 seconds from FOLLOW-UP.md, and half a second for the check itself
const tag = Date.now().toString(36);
const PRICING = 'Design the pricing page';

(async () => {
  const { state, session, id, fill, read, choose, login, openBoard, list, card, picture, reload, addCard, dialog, save, check, finish } = await start(base, out);

  const enter = async (page, email) => { await login(page, email); await id(page, 'board-tile').filter({ hasText: 'Website relaunch' }).waitFor({ timeout: WAIT * 2 }); await openBoard(page); };
  const comment = async (page, text) => {
    await fill(id(page, 'comment-input'), text);
    await id(page, 'comment-submit').click();
    await id(page, 'comment').filter({ hasText: text }).waitFor();
  };
  const usable = async locator => {
    const first = locator.first();
    if (!(await first.count()) || !(await first.isVisible())) return false;
    return first.evaluate(e => { const off = x => x.disabled || x.readOnly || x.hasAttribute('disabled') || x.hasAttribute('readonly'); return ![e, ...e.querySelectorAll('input, textarea, button')].some(off); });
  };

  const alice = await session(), bob = await session(), dave = await session();
  const writes = []; // what alice's browser sent to change something
  const own = new Map([[bob, {}], [dave, {}]]); // the headers that identify the others
  const IDENTITY = /^authorization$|xsrf|csrf|antiforgery|verificationtoken|^x-.*user/i;
  const OWN_SESSION = /negotiate|\/(auth|sessions?)(\/|$)/; // a viewer may renew or end a session of their own
  let recording = false;
  alice.on('request', r => { if (recording && r.method() !== 'GET' && r.url().startsWith(base) && !OWN_SESSION.test(new URL(r.url()).pathname)) writes.push({ url: r.url(), method: r.method(), headers: r.headers(), data: r.postDataBuffer() }); });
  for (const [page, headers] of own) page.on('request', r => { for (const [k, v] of Object.entries(r.headers())) if (IDENTITY.test(k)) headers[k] = v; });

  const signedIn = await check('follow-up-login', 'Two editors and a viewer sign in and open the board', async () => {
    await enter(alice, 'alice@example.test');
    await enter(bob, 'bob@example.test');
  });
  if (!signedIn) state.blocked = 'not tested, because the board could not be opened';

  await check('comment-seed', 'The seeded comments are shown in order, with their authors', async () => {
    await dialog(alice, PRICING);
    await id(alice, 'comment').nth(1).waitFor();
    const texts = await id(alice, 'comment').allInnerTexts();
    expect(texts.length === 2 && texts[0].includes('yearly price') && texts[0].includes('Bob') && texts[1].includes('wording') && texts[1].includes('Alice'), `found ${JSON.stringify(texts)}`);
    await picture(alice, 'comments.png');
  });

  const text = `Comment ${tag}`;
  await check('comment-create', 'A new comment is stored with its author', async () => {
    await reload(alice);
    await dialog(alice, PRICING);
    recording = true;
    await comment(alice, text);
    await reload(alice);
    recording = false;
    await dialog(alice, PRICING);
    const stored = id(alice, 'comment').filter({ hasText: text });
    await stored.waitFor();
    expect((await stored.innerText()).includes('Alice'), 'the author is not shown');
  });
  await reload(alice).catch(() => {});

  await check('comment-count', 'Cards show the number of comments, and nothing when there are none', async () => {
    const count = id(card(alice, PRICING), 'card-comment-count');
    await count.waitFor();
    expect(/(^|\D)3(\D|$)/.test(await count.innerText()), `found ${JSON.stringify(await count.innerText())}, expected 3`);
    expect(!(await id(card(alice, 'Accessibility audit'), 'card-comment-count').count()), 'a card without comments shows a number');
  });

  await check('comment-xss', 'Markup in a comment is shown as text', async () => {
    await dialog(alice, 'Accessibility audit');
    await comment(alice, `<img src=x onerror="window.__xss=1">${tag}`);
    await reload(alice);
    await dialog(alice, 'Accessibility audit');
    await id(alice, 'comment').first().waitFor();
    await alice.waitForTimeout(500);
    expect(!(await alice.evaluate(() => window.__xss)), 'injected markup was executed');
  });
  await reload(alice).catch(() => {});
  await reload(bob).catch(() => {});

  const live = `Live ${tag}`;
  await check('live-card', 'A new card appears for another user without a reload', async () => {
    recording = true;
    await addCard(alice, 'Backlog', live);
    recording = false;
    await card(list(bob, 'Backlog'), live).waitFor({ timeout: LIVE });
  });

  await check('live-move', 'A moved card moves for another user without a reload', async () => {
    recording = true;
    await dialog(alice, live);
    await choose(alice, id(alice, 'card-dialog-list'), 'Review');
    await save(alice);
    recording = false;
    await card(list(bob, 'Review'), live).waitFor({ timeout: LIVE });
  });

  await check('live-comment', 'The number of comments changes for another user without a reload', async () => {
    await dialog(alice, live);
    await comment(alice, `On ${live}`);
    await id(card(bob, live), 'card-comment-count').filter({ hasText: '1' }).waitFor({ timeout: LIVE });
  });
  await reload(alice).catch(() => {});
  await reload(bob).catch(() => {}); // so that this check does not depend on the live updates above

  await check('live-unsaved', 'Unsaved input survives when someone else changes the same card', async () => {
    await dialog(bob, live);
    await fill(id(bob, 'card-dialog-description'), `Unsaved ${tag}`);
    await dialog(alice, live);
    await fill(id(alice, 'card-dialog-title'), `${live} renamed`);
    await save(alice);
    await bob.waitForTimeout(LIVE);
    expect(await id(bob, 'card-dialog').isVisible(), 'the dialog was closed');
    expect((await read(id(bob, 'card-dialog-description'))).includes(`Unsaved ${tag}`), 'the input was lost');
    await picture(bob, 'changed-by-someone-else.png');
  });
  await reload(alice).catch(() => {});
  await reload(bob).catch(() => {});

  const watching = await check('viewer-reads', 'A viewer can open the board and read a card with its comments', async () => {
    await enter(dave, 'dave@example.test');
    await card(dave, 'Accessibility audit').waitFor();
    await dialog(dave, PRICING);
    await id(dave, 'comment').filter({ hasText: 'yearly price' }).waitFor();
    await picture(dave, 'viewer-card.png');
  });

  await check('viewer-comments', 'A viewer cannot write comments', async () => {
    expect(watching, 'not tested, because the viewer could not open the card');
    expect(!(await usable(id(dave, 'comment-submit'))), 'the viewer can write a comment');
  });

  await check('viewer-controls', 'A viewer gets no controls that change the board', async () => {
    expect(watching, 'not tested, because the viewer could not open the card');
    const found = [];
    for (const name of ['card-dialog-save', 'card-dialog-remove', 'card-dialog-list', 'card-dialog-title']) if (await usable(id(dave, name))) found.push(name);
    await reload(dave);
    await card(dave, 'Accessibility audit').waitFor();
    await picture(dave, 'viewer-board.png');
    for (const name of ['card-add', 'list-add']) if (await usable(id(dave, name))) found.push(name);
    expect(!found.length, `usable for a viewer: ${found}`);
  });

  // Replays what alice's browser sent, as the viewer and as another editor. The editor shows whether a replay can work at all.
  await check('viewer-api', 'The API refuses changes by a viewer', async () => {
    expect(watching, 'not tested, because the viewer could not open the board');
    await dialog(bob, 'Contact form with spam filter');
    await comment(bob, `Bob ${tag}`); // his browser now has everything it needs to write
    const replay = async (page, w) => {
      const headers = Object.fromEntries(Object.entries(w.headers).filter(([k]) => /^(content-type|accept|if-match|x-)/i.test(k) || IDENTITY.test(k)));
      const r = await page.context().request.fetch(w.url, { method: w.method, headers: { ...headers, ...own.get(page) }, data: w.data ?? undefined, maxRedirects: 0 }).catch(() => null);
      return Boolean(r && r.ok());
    };
    const allowed = [];
    let possible = 0;
    for (const w of writes) {
      if (await replay(dave, w)) allowed.push(`${w.method} ${new URL(w.url).pathname}`);
      if (await replay(bob, w)) possible++;
    }
    expect(!allowed.length, `a viewer may call ${allowed}`);
    expect(possible, 'inconclusive: no request could be repeated by another editor either');
  });

  await finish();
})().catch(e => { console.error(e); process.exit(1); });
