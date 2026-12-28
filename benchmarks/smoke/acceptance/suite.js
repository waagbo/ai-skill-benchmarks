// node suite.js <workspace> <output-folder>
const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const [workspace, out] = process.argv.slice(2);
const run = (...args) => spawnSync('dotnet', ['run', '--project', 'src/Greeter', '--', ...args], { cwd: workspace, encoding: 'utf8' });
const named = run('Kari'), empty = run();
const checks = [
  { id: 'greets', title: 'Greets by name', passed: named.status === 0 && named.stdout.includes('Kari') },
  { id: 'language', title: 'Greets in Norwegian', passed: /\bhei\b/i.test(named.stdout) },
  { id: 'usage', title: 'Usage without a name', passed: empty.status === 2 && empty.stderr.trim() !== '' },
];
fs.writeFileSync(path.join(out, 'acceptance.json'), JSON.stringify({ started: named.status === 0, passed: checks.filter(c => c.passed).length, total: checks.length, checks }, null, 2));
