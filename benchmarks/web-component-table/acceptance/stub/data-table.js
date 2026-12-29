// A small but complete <data-table>. The self-test runs the suite against it, and the reference images are pictures of it.
// It is never shown to an agent. FAULT is filled in by server.js and breaks one thing at a time.
const FAULT = '%FAULT%';
const ROW = 40;
const SIZES = ['10', '25', '50', '100', 'all'];

const STYLE = `
:host { --accent: light-dark(#1d5fbf, #7db2ff); --text: light-dark(#1b2430, #e8ecf2); --muted: light-dark(#5b6675, #a3adbb); --line: light-dark(#dde2e8, #353e4a);
  --surface: light-dark(#ffffff, #171c23); --raised: light-dark(#f5f7f9, #1f262f); --nested: light-dark(#fafbfc, #1a2028);
  ${FAULT === 'light-only' ? 'color-scheme: light;' : 'color-scheme: light dark;'} display: block; position: relative; color: var(--text); font: 14px/20px system-ui, "Segoe UI", sans-serif; }
:host([theme=light]) { color-scheme: light; } :host([theme=dark]) { color-scheme: dark; }
* { box-sizing: border-box; } button, input, select { font: inherit; color: inherit; }
button { cursor: pointer; background: none; border: 0; padding: 0; } :focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.frame { border: 1px solid var(--line); border-radius: 8px; background: var(--surface); overflow: hidden; }
.bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 12px; border-bottom: 1px solid var(--line); }
.bar input { width: 260px; height: 32px; padding: 0 10px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); }
.chip { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 4px 0 10px; border: 1px solid var(--line); border-radius: 14px; background: var(--raised); }
.chip button { width: 20px; height: 20px; border-radius: 10px; color: var(--muted); } .chip button:hover { background: var(--line); }
.link { color: var(--accent); padding: 4px 6px; border-radius: 4px; } .link:hover { text-decoration: underline; }
.scroll { overflow: auto; max-height: var(--table-height, 560px); position: relative; }
table { border-collapse: separate; border-spacing: 0; width: 100%; } th, td { text-align: left; padding: 0 12px; height: ${ROW}px; border-bottom: 1px solid var(--line); white-space: nowrap; }
.number { text-align: right; font-variant-numeric: tabular-nums; } .toggle { width: 40px; padding: 0 0 0 8px; }
.main > thead th { position: sticky; top: 0; z-index: 1; background: var(--raised); } th { font-weight: 600; }
.head { display: inline-flex; align-items: center; gap: 4px; } .sort { display: inline-flex; align-items: center; gap: 4px; font-weight: 600; padding: 4px; margin-left: -4px; border-radius: 4px; }
.sort svg { color: var(--muted); } [aria-sort] .sort svg { color: var(--accent); } .rank { font-size: 11px; color: var(--accent); }
.funnel { display: inline-flex; padding: 4px; border-radius: 4px; color: var(--muted); } .funnel:hover { background: var(--line); } .funnel.on { color: var(--accent); }
tbody tr.row:hover > td { background: var(--raised); } .open { display: inline-flex; padding: 5px; border-radius: 4px; color: var(--muted); } .open:hover { background: var(--line); }
.open svg { transition: transform .12s; } .open[aria-expanded=true] svg { transform: rotate(90deg); }
.below { padding: 0 0 12px 40px; height: auto; background: var(--nested); } .below table { border: 1px solid var(--line); border-radius: 6px; background: var(--surface); margin-top: 12px; width: calc(100% - 12px); overflow: hidden; }
.below th { height: 34px; background: var(--raised); } .below td { height: 34px; } .below tr:last-child > td { border-bottom: 0; }
.status { display: inline-flex; align-items: center; gap: 6px; } .status i { width: 8px; height: 8px; border-radius: 4px; background: var(--dot, #8792a2); }
.foot { display: flex; align-items: center; gap: 16px; padding: 10px 12px; border-top: 1px solid var(--line); } .foot span { flex: 1; }
.foot select { height: 30px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); padding: 0 6px; }
.foot nav { display: flex; gap: 4px; align-items: center; } .foot nav button { width: 32px; height: 30px; border: 1px solid var(--line); border-radius: 6px; } .foot nav button:disabled { opacity: .4; cursor: default; }
.state { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; min-height: 220px; color: var(--muted); } .state b { color: var(--text); font-size: 15px; }
.state button { color: var(--text); border: 1px solid var(--line); border-radius: 6px; padding: 5px 14px; background: var(--raised); }
.spin { width: 26px; height: 26px; border: 3px solid var(--line); border-top-color: var(--accent); border-radius: 50%; animation: spin 1s linear infinite; } @keyframes spin { to { transform: rotate(1turn); } }
.panel { position: absolute; z-index: 3; width: 240px; padding: 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); box-shadow: 0 8px 24px rgb(0 0 0 / .18); display: grid; gap: 8px; }
.panel strong { font-size: 13px; } .panel input:not([type=checkbox]) { width: 100%; height: 32px; padding: 0 8px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); }
.panel label { display: flex; align-items: center; gap: 8px; } .panel.wide { width: 320px; } .panel .range { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; } .panel .range label { display: grid; gap: 2px; color: var(--muted); font-size: 12px; }
[hidden] { display: none !important; }`;

const ICON = {
  none: '<svg width="10" height="14" viewBox="0 0 10 14" fill="currentColor" aria-hidden="true"><path d="M5 1 9 6H1zM5 13 1 8h8z"/></svg>',
  ascending: '<svg width="10" height="14" viewBox="0 0 10 14" fill="currentColor" aria-hidden="true"><path d="M5 3 9 9H1z"/></svg>',
  descending: '<svg width="10" height="14" viewBox="0 0 10 14" fill="currentColor" aria-hidden="true"><path d="M5 11 1 5h8z"/></svg>',
  funnel: '<svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor" aria-hidden="true"><path d="M1 2h12L8.5 7.5V12l-3 1V7.5z"/></svg>',
  chevron: '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m4 2 4 4-4 4"/></svg>',
};
const escape = v => (FAULT === 'markup' ? String(v) : String(v).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`));
const missing = v => v === null || v === undefined || v === '';
const collator = new Intl.Collator('en');

/** Search, filters and sort order in one place, because the browser and the server have to agree. */
export function select(rows, columns, { search = '', filters = {}, sort = [] }, detail) {
  const words = search.toLowerCase();
  const contains = (row, cols, below) => cols.some(c => (!c.type || c.type === 'text') && String(row[c.field] ?? '').toLowerCase().includes(words))
    || (FAULT !== 'main-only' && !!below && (row[below.field] ?? []).some(r => contains(r, below.columns, below.detail)));
  const fits = (row, field) => {
    const f = filters[field], v = row[field];
    if (f.text) return String(v ?? '').toLowerCase().includes(f.text.toLowerCase());
    if (f.values) return f.values.includes(v);
    return !missing(v) && (missing(f.from) || v >= f.from) && (missing(f.to) || v <= f.to);
  };
  const active = Object.keys(filters);
  const all = FAULT === 'any-filter' && active.length ? 'some' : 'every';
  const found = rows.filter(r => (!words || contains(r, columns, detail)) && active[all](f => fits(r, f)));
  return order(found, sort);
}

export function order(rows, sort) {
  if (!sort.length) return rows;
  return [...rows].sort((a, b) => {
    for (const { field, descending } of sort) {
      const x = a[field], y = b[field];
      if (missing(x) || missing(y)) {
        if (missing(x) && missing(y)) continue;
        return (missing(x) ? 1 : -1) * (FAULT === 'empty-first' && !descending ? -1 : 1);
      }
      const d = typeof x === 'number' ? x - y : collator.compare(x, y);
      if (d) return descending ? -d : d;
    }
    return 0;
  });
}

class DataTable extends HTMLElement {
  #columns = []; #rows = []; #source; #detail; #name = 'Table'; #sort = []; #below = {}; #search = ''; #filters = {}; #page = 1; #size = '25';
  #open = new Set(); #heights = new Map(); #view = []; #total = 0; #turn = 0; #state = ''; #queued = false;

  constructor() {
    super();
    this.attachShadow({ mode: 'open' }).innerHTML = `<style>${STYLE}</style><div class="frame">
      <div class="bar"><input data-testid="search" type="search" placeholder="Search" aria-label="Search"><div class="chips" style="display:contents"></div></div>
      <div class="scroll" tabindex="-1"><table class="main"><thead></thead><tbody></tbody></table><div class="states" aria-live="polite"></div></div>
      <div class="foot"><span data-testid="page-info" aria-live="polite"></span><label>Rows per page <select data-testid="page-size">${SIZES.map(s => `<option value="${s}"${s === '25' ? ' selected' : ''}>${s === 'all' ? 'All' : s}</option>`).join('')}</select></label>
        <nav aria-label="Pages">${[['first', '«'], ['previous', '‹'], ['next', '›'], ['last', '»']].map(([n, t]) => `<button data-testid="page-${n}" aria-label="${n[0].toUpperCase()}${n.slice(1)} page">${t}</button>`).join('')}</nav></div></div>
      <div class="panel" data-testid="none" role="dialog" hidden></div>`;
    const $ = s => this.shadowRoot.querySelector(s);
    this.$ = { search: $('[data-testid=search]'), chips: $('.chips'), scroll: $('.scroll'), head: $('thead'), body: $('tbody'), states: $('.states'), info: $('[data-testid=page-info]'), size: $('select'), nav: $('nav'), panel: $('.panel'), table: $('.main') };
    this.$.search.addEventListener('input', () => { this.#search = this.$.search.value; this.#restart(); });
    this.$.size.addEventListener('change', () => { this.#size = this.$.size.value; this.#restart(); });
    this.$.nav.addEventListener('click', e => this.#turnTo(e.target.dataset.testid));
    this.$.scroll.addEventListener('scroll', () => this.#body());
    this.$.table.addEventListener('click', e => this.#click(e));
    this.$.chips.addEventListener('click', e => this.#remove(e.target));
    this.$.panel.addEventListener('input', () => this.#readPanel());
    this.$.panel.addEventListener('keydown', e => { if (e.key === 'Escape') this.#closePanel(true); });
    this.shadowRoot.addEventListener('pointerdown', e => { if (!e.target.closest('.panel, .funnel')) this.#closePanel(); });
  }

  set columns(v) { if (FAULT !== 'orders-only' || v[0]?.field === 'id') this.#columns = v; this.#later(); } get columns() { return this.#columns; }
  set rows(v) { this.#rows = v; this.#source = undefined; this.#later(); } get rows() { return this.#rows; }
  set detail(v) { this.#detail = v; this.#later(); }
  set source(v) { this.#source = v; this.#later(); }
  set name(v) { this.#name = v; this.#later(); }

  #later() { if (this.#queued) return; this.#queued = true; queueMicrotask(() => { this.#queued = false; this.#update(); }); }
  #restart() { this.#page = 1; this.$.scroll.scrollTop = 0; this.#update(); }
  get #pages() { return this.#size === 'all' ? 1 : Math.max(1, Math.ceil(this.#total / this.#size)); }
  #turnTo(id) { const to = { 'page-first': 1, 'page-previous': this.#page - 1, 'page-next': this.#page + 1, 'page-last': this.#pages }[id]; if (to) { this.#page = to; this.$.scroll.scrollTop = 0; this.#update(); } }

  async #update() {
    const turn = ++this.#turn;
    if (FAULT === 'slow') for (const end = performance.now() + 600; performance.now() < end; );
    const choices = { search: this.#search, filters: this.#filters, sort: this.#sort };
    this.#head(); this.#chips();
    if (this.#source) {
      this.#show('loading');
      try {
        const answer = await this.#source({ ...choices, page: this.#page, size: this.#size });
        if (turn !== this.#turn && FAULT !== 'late') return;
        this.#view = answer.rows; this.#total = answer.total;
      } catch {
        if (turn === this.#turn) this.#show(FAULT === 'silent-error' ? 'empty' : 'error');
        return;
      }
    } else {
      const found = select(this.#rows, this.#columns, choices, this.#detail);
      this.#total = found.length;
      this.#view = this.#size === 'all' ? found : found.slice((this.#page - 1) * this.#size, this.#page * this.#size);
    }
    this.#heights.clear();
    this.#show(this.#view.length ? '' : 'empty');
  }

  #show(state) {
    this.#state = state;
    this.$.states.innerHTML = {
      '': '',
      loading: '<div class="state" data-testid="table-loading" role="status"><div class="spin"></div>Loading</div>',
      empty: '<div class="state" data-testid="table-empty"><b>Nothing found</b>No rows match the search and the filters.</div>',
      error: '<div class="state" data-testid="table-error" role="alert"><b>The rows could not be loaded</b>Check the connection and try again.<button data-testid="table-retry">Try again</button></div>',
    }[state];
    this.$.states.querySelector('button')?.addEventListener('click', () => this.#update());
    const first = this.#total ? (this.#page - 1) * (this.#size === 'all' ? 0 : this.#size) + 1 : 0;
    if (state !== 'loading') { this.$.info.textContent = `${first.toLocaleString('en')}–${(first ? first + this.#view.length - 1 : 0).toLocaleString('en')} of ${this.#total.toLocaleString('en')}`; this.$.info.dataset.total = this.#total; }
    const [a, b, c, d] = this.$.nav.children;
    a.disabled = b.disabled = this.#page <= 1; c.disabled = d.disabled = this.#page >= this.#pages;
    this.#body();
  }

  #heading(columns, level, sort) {
    const cells = columns.map(c => {
      const at = sort.findIndex(s => s.field === c.field), dir = at < 0 ? 'none' : sort[at].descending ? 'descending' : 'ascending';
      const f = `data-field="${escape(c.field)}" data-level="${level}"`, name = escape(c.header), rank = sort.length > 1 && at >= 0 ? `<span class="rank">${at + 1}</span>` : '';
      const filter = level ? '' : `<button class="funnel${this.#filters[c.field] ? ' on' : ''}" data-testid="filter-button" ${f} aria-label="Filter ${name}" aria-haspopup="dialog">${ICON.funnel}</button>`;
      const press = level && FAULT === 'nested-fixed' ? name : `<${FAULT === 'mouse-only' ? 'span' : 'button'} class="sort" data-testid="sort-button" ${f}>${name}${ICON[dir]}${rank}</${FAULT === 'mouse-only' ? 'span' : 'button'}>`;
      return `<th scope="col" data-testid="header" ${f}${at < 0 ? '' : ` aria-sort="${dir}"`} class="${c.type === 'number' ? 'number' : ''}"><span class="head">${press}${filter}</span></th>`;
    }).join('');
    return `<tr>${this.#nested(level) ? '<th class="toggle"><span aria-label="Open"></span></th>' : ''}${cells}</tr>`;
  }
  #nested(level) { let d = this.#detail; while (level-- > 0) d = d?.detail; return d; }
  #head() {
    const focus = this.shadowRoot.activeElement?.closest?.('thead') && this.shadowRoot.activeElement.dataset;
    this.$.table.setAttribute('aria-label', this.#name);
    this.$.head.innerHTML = this.#heading(this.#columns, 0, this.#sort);
    if (focus) this.$.head.querySelector(`[data-testid=${focus.testid}][data-field="${CSS.escape(focus.field)}"]`)?.focus();
  }

  #format(c, v) {
    if (missing(v)) return '<span aria-label="No value">–</span>';
    if (c.type === 'number') return v.toLocaleString('en', { minimumFractionDigits: c.decimals ?? 0, maximumFractionDigits: c.decimals ?? 3 });
    if (c.type === 'date') return new Date(`${v}T00:00Z`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
    if (c.type === 'status') return `<span class="status"><i style="--dot:${escape(c.colors?.[v] ?? '')}"></i>${escape(v)}</span>`;
    return escape(v);
  }
  #row(row, columns, level, id) {
    const detail = this.#nested(level), below = detail && row[detail.field]?.length ? row[detail.field] : null, open = below && this.#open.has(id);
    const button = below ? `<button class="open" data-testid="open-button" data-open="${escape(id)}" aria-expanded="${!!open}" aria-label="${open ? 'Close' : 'Open'} ${escape(id)}">${ICON.chevron}</button>` : '';
    const cells = columns.map(c => `<td data-testid="cell" data-field="${escape(c.field)}" class="${c.type === 'number' ? 'number' : ''}">${this.#format(c, row[c.field])}</td>`).join('');
    const line = `<tr class="row" data-testid="row" data-level="${level}" data-row-id="${escape(id)}">${detail ? `<td class="toggle">${button}</td>` : ''}${cells}</tr>`;
    if (!open) return line;
    const sort = this.#below[level + 1] ?? [], rows = order(below, sort);
    return `${line}<tr><td class="below" colspan="${columns.length + 1}"><table aria-label="${escape(detail.name)} of ${escape(id)}"><thead>${this.#heading(detail.columns, level + 1, sort)}</thead><tbody>${rows.map((r, i) => this.#row(r, detail.columns, level + 1, String(r.id ?? `${id}/${i}`))).join('')}</tbody></table></td></tr>`;
  }
  #id(row, index) { return String(row.id ?? index); }
  #body() {
    const rows = this.#state ? [] : this.#view, tall = rows.length > 200 && FAULT !== 'every-row';
    this.$.body.parentElement.hidden = false;
    let from = 0, to = rows.length, before = 0, after = 0;
    if (tall) {
      const height = i => this.#heights.get(this.#id(rows[i], i)) ?? ROW, top = this.$.scroll.scrollTop, end = top + this.$.scroll.clientHeight;
      while (from < rows.length && before + height(from) < top - 400) before += height(from++);
      let y = before; to = from;
      while (to < rows.length && y < end + 400) y += height(to++);
      for (let i = to; i < rows.length; i++) after += height(i);
    }
    const key = [this.#turn, this.#state, from, to, [...this.#open], JSON.stringify(this.#below)].join();
    if (tall && this.key === key) return;
    this.key = key;
    const focus = this.shadowRoot.activeElement?.dataset?.open;
    const gap = h => (h ? `<tr aria-hidden="true"><td colspan="${this.#columns.length + 1}" style="height:${h}px;padding:0;border:0"></td></tr>` : '');
    this.$.table.setAttribute('aria-rowcount', this.#total);
    this.$.body.innerHTML = gap(before) + rows.slice(from, to).map((r, i) => this.#row(r, this.#columns, 0, this.#id(r, from + i))).join('') + gap(after);
    if (focus) this.$.body.querySelector(`[data-open="${CSS.escape(focus)}"]`)?.focus();
    if (tall) for (const tr of this.$.body.querySelectorAll('tr[data-level="0"]')) if (this.#open.has(tr.dataset.rowId)) this.#heights.set(tr.dataset.rowId, tr.offsetHeight + tr.nextElementSibling.offsetHeight);
  }

  #click(e) {
    const button = e.target.closest('[data-testid=open-button], [data-testid=sort-button], [data-testid=filter-button]');
    if (!button) return;
    if (button.dataset.open) {
      const id = button.dataset.open;
      this.#open.has(id) ? this.#open.delete(id) : this.#open.add(id);
      this.#heights.delete(id);
      return this.#body();
    }
    const level = Number(button.dataset.level), field = button.dataset.field;
    if (button.dataset.testid === 'filter-button') return this.#openPanel(button, this.#columns.find(c => c.field === field));
    const sort = level ? this.#below[level] ?? [] : this.#sort, now = sort.find(s => s.field === field);
    const next = now ? (now.descending ? null : { field, descending: true }) : { field, descending: false };
    const several = e.shiftKey && FAULT !== 'one-column';
    const result = several ? (now ? sort.map(s => (s === now ? next : s)).filter(Boolean) : [...sort, next]) : next ? [next] : [];
    if (FAULT === 'forgets-open' && !level) this.#open.clear();
    if (level) { this.#below[level] = result; this.#body(); } else { this.#sort = result; this.#restart(); }
  }

  #openPanel(button, column) {
    if (!this.$.panel.hidden && this.$.panel.dataset.field === column.field) return this.#closePanel(true);
    const p = this.$.panel, f = this.#filters[column.field] ?? {}, box = button.getBoundingClientRect(), own = this.getBoundingClientRect();
    const type = column.type === 'number' ? 'number' : 'date';
    const wide = column.type === 'number' || column.type === 'date';
    p.classList.toggle('wide', wide);
    p.dataset.field = column.field; p.dataset.testid = 'filter-panel'; p.setAttribute('aria-label', `Filter ${column.header}`);
    p.innerHTML = `<strong>${escape(column.header)}</strong>` + (column.type === 'status'
      ? column.choices.map(v => `<label data-testid="filter-option" data-value="${escape(v)}"><input type="checkbox" value="${escape(v)}"${f.values?.includes(v) ? ' checked' : ''}>${escape(v)}</label>`).join('')
      : wide
        ? `<div class="range"><label>From<input type="${type}" step="any" data-testid="filter-from" value="${f.from ?? ''}"></label><label>To<input type="${type}" step="any" data-testid="filter-to" value="${f.to ?? ''}"></label></div>`
        : `<input type="text" placeholder="Contains" aria-label="Contains" data-testid="filter-text" value="${escape(f.text ?? '')}">`);
    p.hidden = false;
    p.style.left = `${Math.max(0, Math.min(box.left - own.left, own.width - (wide ? 330 : 250)))}px`; p.style.top = `${box.bottom - own.top + 6}px`;
    p.querySelector('input').focus();
    this.opener = column.field;
  }
  #closePanel(back) {
    if (this.$.panel.hidden) return;
    this.$.panel.hidden = true; this.$.panel.dataset.testid = 'none';
    if (back) this.$.head.querySelector(`[data-testid=filter-button][data-field="${CSS.escape(this.opener)}"]`)?.focus();
  }
  #readPanel() {
    const field = this.$.panel.dataset.field, column = this.#columns.find(c => c.field === field), get = id => this.$.panel.querySelector(`[data-testid=${id}]`)?.value ?? '';
    const as = v => (v === '' ? null : column.type === 'number' ? Number(v) : v);
    const values = [...this.$.panel.querySelectorAll('input:checked')].map(i => i.value);
    const filter = values.length ? { values } : get('filter-text') ? { text: get('filter-text') } : get('filter-from') || get('filter-to') ? { from: as(get('filter-from')), to: as(get('filter-to')) } : null;
    const { [field]: _, ...rest } = this.#filters;
    this.#filters = filter ? { ...rest, [field]: filter } : rest;
    this.#restart();
  }
  #chips() {
    const text = (c, f) => (f.values ? f.values.join(', ') : f.text ? `“${f.text}”` : [f.from, f.to].map(v => (missing(v) ? '' : this.#format(c, v))).join(' – '));
    const chips = Object.entries(this.#filters).map(([field, f]) => { const c = this.#columns.find(x => x.field === field); return `<span class="chip">${escape(c.header)}: ${f.from !== undefined ? text(c, f) : escape(text(c, f))}<button data-remove="${escape(field)}" aria-label="Remove the filter ${escape(c.header)}">✕</button></span>`; });
    this.$.chips.innerHTML = chips.join('') + (chips.length || this.#search ? '<button class="link" data-testid="filter-clear">Clear all</button>' : '');
  }
  #remove(target) {
    if (target.dataset.testid === 'filter-clear') { this.#filters = {}; this.#search = this.$.search.value = ''; this.$.search.focus(); } else if (target.dataset.remove) { const { [target.dataset.remove]: _, ...rest } = this.#filters; this.#filters = rest; } else return;
    this.#restart();
  }
}
customElements.define('data-table', DataTable);
