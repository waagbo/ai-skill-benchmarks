// Stand-in for a finished follow-up, without a design. Proves that the suites pass on a correct app and fail on a broken one.
// Never copy this into a workspace: it would give away the solution.
//
//   node server.js <port> [fault,fault] [state-file]
//   not a fault: names-user (requests also name the user, and the browser renews its session)
//   faults: old (the version before the follow-up), no-live, lose-input, viewer-writes, viewer-controls, viewer-comments, xss, no-author, wrong-count, no-upgrade, demote
const http = require('http');
const fs = require('fs');

const port = Number(process.argv[2]);
const faults = new Set((process.argv[3] || '').split(',').filter(Boolean));
const file = process.argv[4];
const users = { 'alice@example.test': 'Alice Berg', 'bob@example.test': 'Bob Lind', 'carol@example.test': 'Carol Dahl', ...(!faults.has('old') && { 'dave@example.test': 'Dave Holm' }) };
let next = 100;
const card = (title, comments = []) => ({ id: next++, title, description: '', comments });
const seed = () => [{ id: 1, name: 'Website relaunch', roles: { 'alice@example.test': 'owner', 'bob@example.test': 'editor' }, lists: [
  { id: 11, name: 'Backlog', cards: [card('Write the redirect map')] },
  { id: 12, name: 'In progress', cards: [card('Design the pricing page', faults.has('old') ? [] : [['Bob Lind', 'The yearly price is missing in the third plan.'], ['Alice Berg', 'Added. Can you check the wording?']])] },
  { id: 13, name: 'Review', cards: [card('Accessibility audit'), card('Contact form with spam filter')] }] }];
const stored = file && fs.existsSync(file) && !faults.has('no-upgrade');
const boards = stored ? JSON.parse(fs.readFileSync(file)) : seed();
if (stored) next = 1000;
if (stored && faults.has('demote')) boards[0].roles['bob@example.test'] = 'viewer';
if (!faults.has('old')) boards[0].roles['dave@example.test'] ??= 'viewer';
const sessions = new Map(), listeners = new Set();
const changed = by => { if (file) fs.writeFileSync(file, JSON.stringify(boards)); if (!faults.has('no-live')) for (const l of listeners) l.write(`data: ${by}\n\n`); };
const body = req => new Promise(ok => { let s = ''; req.on('data', d => (s += d)); req.on('end', () => ok(s ? JSON.parse(s) : {})); });

const client = faults => {
  const $ = (s, r = document) => r.querySelector(s), esc = s => String(s).replace(/[&<>"]/g, c => `&#${c.charCodeAt(0)};`);
  const api = async (path, method = 'GET', data) => { const r = await fetch('/api/' + path, { method, headers: { 'content-type': 'application/json', ...(faults.includes('names-user') && board && { 'x-user-id': board.me }) }, body: data && JSON.stringify(data) }); if (!r.ok) throw r; return r.json(); };
  const t = (name, tag, text = '', attributes = '') => `<${tag} data-testid="${name}" ${attributes}>${text}</${tag}>`;
  let board, open = null, source;
  const act = (name, run) => document.querySelectorAll(`[data-testid=${name}]`).forEach(e => (e.onclick = () => run(e)));
  const route = async () => {
    source?.close();
    let boards;
    try { boards = await api('boards'); } catch {
      document.body.innerHTML = t('login-email', 'input') + t('login-password', 'input') + t('login-submit', 'button', 'Sign in');
      return act('login-submit', () => api('login', 'POST', { email: $('[data-testid=login-email]').value, password: $('[data-testid=login-password]').value }).then(route, () => {}));
    }
    const id = /\d+/.exec(location.hash)?.[0];
    if (!id) {
      document.body.innerHTML = t('logout', 'button', 'Sign out') + t('board-create', 'button', 'New') + boards.map(b => t('board-tile', 'div', esc(b.name), `data-id="${b.id}"`)).join('');
      act('board-tile', e => (location.hash = e.dataset.id));
      return act('board-create', () => { document.body.insertAdjacentHTML('beforeend', t('board-name-input', 'input') + t('board-create-submit', 'button', 'Create')); act('board-create-submit', () => api('boards', 'POST', { name: $('[data-testid=board-name-input]').value }).then(route)); });
    }
    const load = async () => { board = await api('boards/' + id); draw(); };
    await load();
    source = new EventSource('/api/live');
    source.onmessage = async e => { if (open && (!faults.includes('lose-input') || e.data === board.me)) { board = await api('boards/' + id); return; } open = null; load(); };
  };
  const draw = () => {
    const base = 'boards/' + board.id, writes = board.role !== 'viewer' || faults.includes('viewer-controls'), again = () => { open = null; return route(); };
    document.body.innerHTML = t('board-title', 'h1', esc(board.name)) + board.lists.map(l => t('list', 'section', esc(l.name) + l.cards.map(c =>
      t('card', 'article', esc(c.title) + (c.comments.length ? ' ' + t('card-comment-count', 'span', c.comments.length + (faults.includes('wrong-count') ? 1 : 0)) : ''), `data-id="${c.id}" data-card-title="${esc(c.title)}"`)).join('') + (writes ? t('card-add', 'button', 'Add') : ''), `data-id="${l.id}" data-list-name="${esc(l.name)}"`)).join('') + (writes ? t('list-add', 'button', 'Add list') : '');
    act('list-add', () => { document.body.insertAdjacentHTML('beforeend', t('list-name-input', 'input') + t('list-add-submit', 'button', 'OK')); act('list-add-submit', () => api(base + '/lists', 'POST', { name: $('[data-testid=list-name-input]').value }).then(again)); });
    act('card-add', e => { const l = e.parentElement; l.insertAdjacentHTML('beforeend', t('card-title-input', 'input') + t('card-add-submit', 'button', 'OK')); act('card-add-submit', () => api(base + '/cards', 'POST', { list: +l.dataset.id, title: $('[data-testid=card-title-input]').value }).then(again)); });
    act('card', e => {
      open = +e.dataset.id;
      const l = board.lists.find(x => x.cards.some(c => c.id === open)), c = l.cards.find(x => x.id === open), url = `${base}/cards/${open}`;
      const line = ([who, text]) => t('comment', 'p', (faults.includes('no-author') ? '' : who + ': ') + (faults.includes('xss') ? text : esc(text)));
      document.body.insertAdjacentHTML('beforeend', t('card-dialog', 'div', t('card-dialog-title', 'input', '', `value="${esc(c.title)}" ${writes ? '' : 'readonly'}`) + t('card-dialog-description', 'textarea', esc(c.description))
        + `<div id="comments">${c.comments.map(line).join('')}</div>` + (writes || faults.includes('viewer-comments') ? t('comment-input', 'textarea') + t('comment-submit', 'button', 'Send') : '')
        + (writes ? t('card-dialog-list', 'select', board.lists.map(x => `<option value="${x.id}" ${x === l ? 'selected' : ''}>${esc(x.name)}</option>`).join('')) + t('card-dialog-save', 'button', 'Save') : '')));
      act('comment-submit', async () => { if (faults.includes('names-user')) await api('auth/renew', 'POST'); const text = $('[data-testid=comment-input]').value; $('#comments').insertAdjacentHTML('beforeend', line([await api(url + '/comments', 'POST', { text }).then(r => r.author), text])); });
      act('card-dialog-save', () => api(url, 'PUT', { title: $('[data-testid=card-dialog-title]').value, description: $('[data-testid=card-dialog-description]').value, list: +$('[data-testid=card-dialog-list]').value }).then(again));
    });
  };
  addEventListener('hashchange', route);
  route();
};

http.createServer(async (req, res) => {
  const send = (code, data = {}, headers = {}) => { res.writeHead(code, { 'content-type': 'application/json', ...headers }); res.end(JSON.stringify(data)); };
  if (!req.url.startsWith('/api/')) { res.writeHead(200, { 'content-type': 'text/html' }); return res.end(`<!DOCTYPE html><body><script>(${client})(${JSON.stringify([...faults])})</script>`); }
  const p = req.url.split('/').slice(2), user = sessions.get(/sid=(\w+)/.exec(req.headers.cookie || '')?.[1]), data = await body(req);
  if (p[0] === 'login') {
    if (!users[data.email] || data.password !== 'Passw0rd!') return send(401);
    const sid = Math.random().toString(36).slice(2);
    sessions.set(sid, data.email);
    return send(200, {}, { 'set-cookie': `sid=${sid}; HttpOnly; Path=/` });
  }
  if (!user) return send(401);
  if ((req.headers['x-user-id'] ?? user) !== user) return send(409);
  if (p[0] === 'auth') return send(200);
  if (p[0] === 'live') { res.writeHead(200, { 'content-type': 'text/event-stream' }); res.write('\n'); listeners.add(res); return req.on('close', () => listeners.delete(res)); }
  if (!p[1]) {
    if (req.method === 'POST') { boards.push({ id: next++, name: data.name, roles: { [user]: 'owner' }, lists: [] }); changed(user); }
    return send(200, boards.filter(b => b.roles[user]));
  }
  const board = boards.find(b => b.id === +p[1]), role = board?.roles[user];
  if (!role) return send(404);
  if (req.method === 'GET') return send(200, { ...board, role, me: user });
  if (role === 'viewer' && !faults.has('viewer-writes')) return send(403);
  if (p[2] === 'lists') board.lists.push({ id: next++, name: data.name, cards: [] });
  else if (!p[3]) board.lists.find(l => l.id === data.list).cards.push(card(data.title));
  else {
    const from = board.lists.find(l => l.cards.some(c => c.id === +p[3])), c = from.cards.find(x => x.id === +p[3]);
    if (p[4]) c.comments.push([users[user], data.text]);
    else { Object.assign(c, { title: data.title, description: data.description }); from.cards.splice(from.cards.indexOf(c), 1); board.lists.find(l => l.id === data.list).cards.push(c); }
  }
  changed(user);
  send(200, { author: users[user] });
}).listen(port, () => console.log('ready'));
