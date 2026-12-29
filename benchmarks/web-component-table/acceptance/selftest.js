// Proves that the suite can tell a correct table from a broken one:  node acceptance/selftest.js [fault ...]
// The correct table must pass every check. Each fault must fail exactly the checks listed for it.
const { spawn, execFile } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const CASES = {
  '': [],
  'markup': ['no-markup'],
  'any-filter': ['filter-together', 'filter-clear'],
  'loads-all': ['html-server', 'react-server', 'blazor-server'],
  'late': ['late-answer'],
  'silent-error': ['server-error'],
  'other-order': ['same-order'],
  'orders-only': ['own-data', 'no-markup'],
  'no-docs': ['documentation'],
  'mouse-only': ['keyboard'],
  'nested-fixed': ['nested-sort'],
  'slow': ['fast-sort', 'react-fast-sort', 'blazor-fast-sort', 'fast-search', 'fast-all', 'fast-sort-all'],
  'every-row': ['fast-all', 'fast-sort-all', 'fast-scroll'],
  'one-column': ['sort-multiple'],
  'empty-first': ['empty-last'],
  'forgets-open': ['stays-open'],
  'main-only': ['search-nested'],
  'light-only': ['dark'],
};
// Every check has to be used by a requirement, and the other way round.
const known = new Set(JSON.parse(fs.readFileSync(path.join(__dirname, '../requirements.json'))).requirements.flatMap(r => r.checks));

const runCase = async ([fault, expected], index) => {
  const port = 5320 + index;
  const out = fs.mkdtempSync(path.join(os.tmpdir(), 'acceptance-'));
  const stub = spawn(process.execPath, [path.join(__dirname, 'stub/server.js'), port, fault], { stdio: ['ignore', 'pipe', 'inherit'] });
  try {
    await new Promise(ok => stub.stdout.once('data', ok));
    await new Promise((ok, fail) => execFile(process.execPath, [path.join(__dirname, 'suite.js'), `http://localhost:${port}`, out], { env: { ...process.env, SUITE_WAIT_MS: '3000' } }, (e, so, se) => (e ? fail(new Error(so + se)) : ok())));
    const { checks } = JSON.parse(fs.readFileSync(path.join(out, 'acceptance.json')));
    const failed = checks.filter(c => !c.passed), names = new Set(checks.map(c => c.id));
    const loose = [...names].filter(n => !known.has(n)).concat([...known].filter(n => !names.has(n)));
    const ok = !loose.length && JSON.stringify(failed.map(c => c.id).sort()) === JSON.stringify([...expected].sort());
    console.log(`${ok ? 'ok  ' : 'BAD '} ${fault || 'correct table'}: failed [${failed.map(c => c.id)}]${ok ? '' : `, expected [${expected}] ${JSON.stringify(failed)} not in both files: ${loose}`}`);
    return ok;
  } finally {
    stub.kill();
    fs.rmSync(out, { recursive: true, force: true });
  }
};

(async () => {
  const wanted = process.argv.slice(2);
  const cases = Object.entries(CASES).map((c, i) => [c, i]).filter(([[fault]]) => !wanted.length || wanted.includes(fault || 'correct')).map(([c, i]) => () => runCase(c, i));
  const results = [];
  const worker = async () => { for (let next; (next = cases.shift()); ) results.push(await next()); };
  await Promise.all(Array.from({ length: Number(process.env.WORKERS || 2) }, worker)); // more would disturb the measurements of speed
  process.exit(results.every(Boolean) ? 0 : 1);
})();
