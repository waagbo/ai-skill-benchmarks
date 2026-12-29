// Proves that the suite can tell a correct application from a broken one:  node acceptance/selftest.js
// The correct stub must pass every check. Each injected fault must fail exactly the checks listed for it.
const { spawn, execFile } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const CASES = {
  // The slowest first, because most of its checks wait in vain.
  volatile: ['card-create', 'card-persists', 'card-edit', 'card-move-dialog', 'card-move-drag', 'list-create', 'stored-xss', 'card-remove', 'board-create'],
  '': [],
  'shows-first': [], // shows a dragged card in its new list before it is stored, which is not a fault
  idor: ['non-member-api'],
  'anonymous-api': ['anonymous-api', 'non-member-api'],
  xss: ['stored-xss'],
  'no-drag': ['card-move-drag'],
  'any-password': ['wrong-password'],
  'no-filter': ['filter-text'],
  'lost-edit': ['card-edit', 'card-remove'],
};

const runCase = async ([fault, expected], index) => {
  const port = 5300 + index;
  const out = fs.mkdtempSync(path.join(os.tmpdir(), 'acceptance-'));
  const stub = spawn(process.execPath, [path.join(__dirname, 'stub/server.js'), port, fault], { stdio: ['ignore', 'pipe', 'inherit'] });
  try {
    await new Promise(ok => stub.stdout.once('data', ok));
    await new Promise((ok, fail) => execFile(process.execPath, [path.join(__dirname, 'suite.js'), `http://localhost:${port}`, out], { env: { ...process.env, SUITE_WAIT_MS: '2500' } }, (e, so, se) => (e ? fail(new Error(so + se)) : ok())));
    const failed = JSON.parse(fs.readFileSync(path.join(out, 'acceptance.json'))).checks.filter(c => !c.passed);
    const ok = JSON.stringify(failed.map(c => c.id).sort()) === JSON.stringify([...expected].sort());
    console.log(`${ok ? 'ok  ' : 'BAD '} ${fault || 'correct app'}: failed [${failed.map(c => c.id)}]${ok ? '' : `, expected [${expected}] ${JSON.stringify(failed)}`}`);
    return ok;
  } finally {
    stub.kill();
    fs.rmSync(out, { recursive: true, force: true });
  }
};

(async () => {
  const cases = Object.entries(CASES).map((c, i) => () => runCase(c, i));
  const results = [];
  const worker = async () => { for (let next; (next = cases.shift()); ) results.push(await next()); };
  await Promise.all(Array.from({ length: Math.min(4, os.cpus().length) }, worker));
  process.exit(results.every(Boolean) ? 0 : 1);
})();
