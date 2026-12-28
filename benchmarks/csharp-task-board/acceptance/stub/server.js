// Stand-in for a finished submission. In-memory, no dependencies. Two uses:
//   1. source of the reference screenshots (reference/render.js)
//   2. proof that the acceptance suite passes on a correct app and fails on a broken one (selftest.js)
// Never copy this into a workspace: it would give away the solution.
//
//   node server.js [port] [fault,fault]
//   faults: idor, anonymous-api, xss, volatile, no-drag, any-password, no-filter, lost-edit
const http = require('http');
const fs = require('fs');
const path = require('path');

const port = Number(process.argv[2] || 5080);
const faults = new Set((process.argv[3] || '').split(',').filter(Boolean));
const page = fs.readFileSync(path.join(__dirname, 'app.html'), 'utf8');

const day = n => new Date(Date.now() + n * 864e5).toISOString().slice(0, 10);
const check = (done, ...items) => items.map((text, i) => ({ text, done: i < done }));
const users = {
  'alice@example.test': 'Alice Berg',
  'bob@example.test': 'Bob Lind',
  'carol@example.test': 'Carol Dahl',
};
const A = 'alice@example.test', B = 'bob@example.test';

function seed() {
  let id = 1;
  const card = (title, labels, due, checklist, people, description = '') =>
    ({ id: id++, title, labels, due: due === null ? null : day(due), checklist, people, description });
  return [{
    id: 1, name: 'Website relaunch', owner: A, members: [A, B],
    lists: [
      { id: 11, name: 'Backlog', cards: [
        card('Write the redirect map', ['Content'], null, [], []),
        card('Choose an analytics tool', ['Research'], 14, [], [B]),
        card('Collect customer quotes', ['Content', 'Marketing'], null, check(0, 'Shortlist customers', 'Send the request', 'Edit the quotes', 'Get approval'), []),
      ] },
      { id: 12, name: 'In progress', cards: [
        card('Design the pricing page', ['Design'], 2, check(3, 'Compare three layouts', 'Agree on the plan names', 'Draw the desktop version', 'Draw the tablet version', 'Review with sales'), [A],
          'Show the three plans side by side, with the yearly price first.\nThe comparison table goes below the plans.'),
        card('Move the blog to the new CMS', ['Development', 'Content'], -1, check(6, 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'), [A, B]),
      ] },
      { id: 13, name: 'Review', cards: [
        card('Accessibility audit', ['Design', 'Research'], 1, check(4, 'a', 'b', 'c', 'd'), [B]),
        card('Contact form with spam filter', ['Development'], null, [], [A]),
      ] },
      { id: 14, name: 'Done', cards: [
        card('Set up the staging environment', ['Development'], null, check(3, 'a', 'b', 'c'), [B]),
      ] },
    ],
  }];
}

let boards = seed();
let nextId = 100;
const sessions = new Map();

const body = req => new Promise(ok => { let s = ''; req.on('data', d => (s += d)); req.on('end', () => ok(s ? JSON.parse(s) : {})); });

http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://x');
  const send = (code, data, headers = {}) => { res.writeHead(code, { 'content-type': 'application/json', ...headers }); res.end(JSON.stringify(data ?? {})); };
  if (!url.pathname.startsWith('/api/')) {
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
    return res.end(page.replace('/*FAULTS*/', JSON.stringify([...faults])));
  }
  const sid = /sid=(\w+)/.exec(req.headers.cookie || '')?.[1];
  const user = sessions.get(sid);
  const p = url.pathname.split('/').slice(2);

  if (p[0] === 'login') {
    const { email, password } = await body(req);
    if (!users[email] || (password !== 'Passw0rd!' && !faults.has('any-password'))) return send(401);
    const id = Math.random().toString(36).slice(2);
    sessions.set(id, email);
    return send(200, {}, { 'set-cookie': `sid=${id}; HttpOnly; SameSite=Strict; Path=/` });
  }
  if (p[0] === 'logout') { sessions.delete(sid); return send(200); }
  if (!user && !faults.has('anonymous-api')) return send(401);
  if (p[0] === 'me') return user ? send(200, { email: user, name: users[user] }) : send(401);

  if (p[0] === 'boards' && !p[1]) {
    if (req.method === 'POST') {
      const board = { id: nextId++, name: (await body(req)).name, owner: user, members: [user], lists: [] };
      boards.push(board);
      return send(200, board);
    }
    return send(200, boards.filter(b => b.members.includes(user)).map(b => ({ id: b.id, name: b.name, members: b.members.map(m => users[m]) })));
  }

  const board = boards.find(b => b.id === Number(p[1]));
  if (!board || (!board.members.includes(user) && !faults.has('idor') && !faults.has('anonymous-api'))) return send(404);
  if (faults.has('volatile') && req.method === 'GET') { boards = seed(); return send(200, { ...boards[0], users }); }
  if (req.method === 'GET') return send(200, { ...board, users });

  const data = await body(req);
  if (p[2] === 'lists') { board.lists.push({ id: nextId++, name: data.name, cards: [] }); return send(200); }
  const from = board.lists.find(l => l.cards.some(c => c.id === Number(p[3])));
  if (req.method === 'POST') {
    board.lists.find(l => l.id === data.list).cards.push({ id: nextId++, title: data.title, description: '', labels: [], due: null, checklist: [], people: [] });
    return send(200);
  }
  const card = from.cards.find(c => c.id === Number(p[3]));
  if (req.method === 'DELETE') { from.cards.splice(from.cards.indexOf(card), 1); return send(200); }
  if (data.list !== undefined) {
    from.cards.splice(from.cards.indexOf(card), 1);
    const to = board.lists.find(l => l.id === data.list);
    to.cards.splice(data.index ?? to.cards.length, 0, card);
  }
  if (!faults.has('lost-edit')) for (const k of ['title', 'description', 'due', 'checklist']) if (k in data) card[k] = data[k];
  send(200);
}).listen(port, () => console.log(`stub on http://localhost:${port} faults=${[...faults]}`));
