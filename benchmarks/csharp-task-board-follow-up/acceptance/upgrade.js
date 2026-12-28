// Checks that a new version keeps the data of the version before it.
//   node upgrade.js before <base-url> <output-folder>   against the old version, creates data
//   node upgrade.js after <base-url> <output-folder>    against the new version, on the same database
const { start, expect, WAIT } = require('../../csharp-task-board/acceptance/page.js');

const [phase, base, out] = process.argv.slice(2);
if (!['before', 'after'].includes(phase) || !base || !out) { console.error('usage: node upgrade.js before|after <base-url> <output-folder>'); process.exit(2); }

(async () => {
  const { session, id, fill, read, open, login, openBoard, list, card, addCard, dialog, save, check, finish } = await start(base, out);
  const tile = (page, name) => id(page, 'board-tile').filter({ hasText: name });

  if (phase === 'before') {
    await check('before', 'The old version stores a board with a list and a card', async () => {
      const alice = await session();
      await login(alice, 'alice@example.test');
      await tile(alice, 'Website relaunch').waitFor({ timeout: WAIT * 2 });
      await openBoard(alice);
      await addCard(alice, 'Backlog', 'Kept relaunch card');
      await open(alice);
      await id(alice, 'board-create').click();
      await fill(id(alice, 'board-name-input'), 'Kept board');
      await id(alice, 'board-create-submit').click();
      await alice.waitForTimeout(800);
      await open(alice);
      await tile(alice, 'Kept board').first().click();
      await id(alice, 'board-title').filter({ hasText: 'Kept board' }).waitFor();
      await id(alice, 'list-add').click();
      await fill(id(alice, 'list-name-input'), 'Kept list');
      await id(alice, 'list-add-submit').click();
      await list(alice, 'Kept list').waitFor();
      await addCard(alice, 'Kept list', 'Kept card');
      await dialog(alice, 'Kept card');
      await fill(id(alice, 'card-dialog-description'), 'Kept description');
      await save(alice);
    });
    return finish();
  }

  await check('upgrade-data', 'Boards, lists and cards from the old version are still there', async () => {
    const alice = await session();
    await login(alice, 'alice@example.test');
    await tile(alice, 'Kept board').first().waitFor({ timeout: WAIT * 2 });
    await openBoard(alice);
    await card(list(alice, 'Backlog'), 'Kept relaunch card').waitFor();
    await open(alice);
    await openBoard(alice, 'Kept board');
    await card(list(alice, 'Kept list'), 'Kept card').waitFor();
    await dialog(alice, 'Kept card');
    expect((await read(id(alice, 'card-dialog-description'))).includes('Kept description'), 'the description is lost');
  });

  await check('upgrade-members', 'A member from the old version can still change the board', async () => {
    const bob = await session();
    await login(bob, 'bob@example.test');
    await tile(bob, 'Website relaunch').waitFor({ timeout: WAIT * 2 });
    await openBoard(bob);
    await addCard(bob, 'Backlog', 'After the upgrade');
  });

  await check('upgrade-viewer', 'Dave is added to a database that already has data', async () => {
    const dave = await session();
    await login(dave, 'dave@example.test');
    await tile(dave, 'Website relaunch').waitFor({ timeout: WAIT * 2 });
  });

  await finish();
})().catch(e => { console.error(e); process.exit(1); });
