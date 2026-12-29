// Proves that the suites can tell a correct follow-up from a broken one:  node acceptance/selftest.js
// Each injected fault must fail exactly the checks listed for it.
const { spawn, execFile } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const SUITE = {
  '': [],
  'no-live': ['live-card', 'live-move', 'live-comment'],
  'lose-input': ['live-unsaved'],
  'viewer-writes': ['viewer-api'],
  'names-user': [], // not a fault
  'names-user,viewer-writes': ['viewer-api'],
  'viewer-controls': ['viewer-controls', 'viewer-comments'],
  'viewer-comments': ['viewer-comments'],
  xss: ['comment-xss'],
  'no-author': ['comment-seed', 'comment-create'],
  'wrong-count': ['comment-count', 'live-comment'],
};
const UPGRADE = { '': [], 'no-upgrade': ['upgrade-data'], demote: ['upgrade-members'], old: ['upgrade-viewer'] };

const withStub = async (port, args, run) => {
  const stub = spawn(process.execPath, [path.join(__dirname, 'stub/server.js'), port, ...args], { stdio: ['ignore', 'pipe', 'inherit'] });
  try { await new Promise(ok => stub.stdout.once('data', ok)); return await run(`http://localhost:${port}`); } finally { stub.kill(); }
};
const failures = async (script, args, out) => {
  await new Promise((ok, fail) => execFile(process.execPath, [path.join(__dirname, script), ...args, out], { env: { ...process.env, SUITE_WAIT_MS: '2000' } }, (e, so, se) => (e ? fail(new Error(so + se)) : ok())));
  return JSON.parse(fs.readFileSync(path.join(out, 'acceptance.json'))).checks.filter(c => !c.passed);
};
const report = (name, failed, expected) => {
  const ok = JSON.stringify(failed.map(c => c.id).sort()) === JSON.stringify([...expected].sort());
  console.log(`${ok ? 'ok  ' : 'BAD '} ${name}: failed [${failed.map(c => c.id)}]${ok ? '' : `, expected [${expected}] ${JSON.stringify(failed)}`}`);
  return ok;
};

(async () => {
  const jobs = [
    ...Object.entries(SUITE).map(([fault, expected], n) => async out => report(fault || 'correct follow-up', await withStub(5400 + n, [fault], url => failures('suite.js', [url], out)), expected)),
    ...Object.entries(UPGRADE).map(([fault, expected], n) => async out => {
      const state = path.join(out, 'state.json');
      const before = await withStub(5450 + n, ['old', state], url => failures('upgrade.js', ['before', url], out));
      return report(`upgrade ${fault || 'correct'}`, [...before, ...await withStub(5450 + n, [fault, state], url => failures('upgrade.js', ['after', url], out))], expected);
    }),
  ];
  const results = [];
  const worker = async () => {
    for (let next; (next = jobs.shift()); ) {
      const out = fs.mkdtempSync(path.join(os.tmpdir(), 'acceptance-'));
      try { results.push(await next(out)); } finally { fs.rmSync(out, { recursive: true, force: true }); }
    }
  };
  await Promise.all(Array.from({ length: Math.min(4, os.cpus().length) }, worker));
  process.exit(results.every(Boolean) ? 0 : 1);
})();
