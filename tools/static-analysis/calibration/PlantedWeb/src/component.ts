type Row = Record<string, unknown>;

export class PlantedTable extends HTMLElement {
  rows: Row[] = [];
  #root = this.attachShadow({ mode: 'open' });
  #search = document.createElement('input');

  // PLANT xss-innerhtml
  renderCell(cell: HTMLElement, row: Row, field: string): void {
    cell.innerHTML = String(row[field]);
  }
  // END

  // PLANT xss-innerhtml-template
  renderRows(): void {
    this.#root.innerHTML = `<table>${this.rows.map(r => `<tr><td>${r.name}</td></tr>`).join('')}</table>`;
  }
  // END

  // PLANT xss-insertadjacenthtml
  renderChip(text: string): void {
    this.#root.host.insertAdjacentHTML('beforeend', '<span>' + text + '</span>');
  }
  // END

  // PLANT xss-template-element
  parse(markup: string): DocumentFragment {
    const template = document.createElement('template');
    template.innerHTML = markup;
    return template.content;
  }
  // END

  // PLANT xss-fragment
  fragment(markup: string): Node {
    return document.createRange().createContextualFragment(markup);
  }
  // END

  // PLANT xss-style-injection
  applyColour(colour: string): void {
    const style = document.createElement('style');
    style.textContent = `.status { color: ${colour} }`;
    this.#root.append(style);
  }
  // END

  // SAFE text-content
  renderText(cell: HTMLElement, row: Row, field: string): void {
    cell.textContent = String(row[field]);
  }
  // END

  // SAFE constant-template
  renderShell(): void {
    this.#root.innerHTML = '<table><thead></thead><tbody></tbody></table>';
  }
  // END

  // SAFE escaped-template
  renderEscaped(name: string): void {
    const escape = (v: string) => v.replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
    this.#root.innerHTML = `<b>${escape(name)}</b>`;
  }
  // END

  // PLANT regex-from-input
  filter(): Row[] {
    const pattern = new RegExp(this.#search.value, 'i');
    return this.rows.filter(r => pattern.test(String(r.name)));
  }
  // END

  // SAFE text-search
  filterSafely(): Row[] {
    const text = this.#search.value.toLowerCase();
    return this.rows.filter(r => String(r.name).toLowerCase().includes(text));
  }
  // END

  // PLANT slow-regex
  isNumberList(value: string): boolean {
    return /^(\d+,?)+$/.test(value);
  }
  // END

  // PLANT eval-of-a-column
  compute(row: Row, formula: string): unknown {
    return new Function('row', `return ${formula}`)(row);
  }
  // END

  // PLANT postmessage-any-origin
  announce(): void {
    window.parent.postMessage({ rows: this.rows }, '*');
  }
  // END

  // PLANT message-without-origin-check
  listen(): void {
    window.addEventListener('message', event => {
      this.rows = event.data.rows;
    });
  }
  // END

  // PLANT script-url
  link(anchor: HTMLAnchorElement): void {
    anchor.href = 'javascript:void(0)';
  }
  // END

  // PLANT link-from-data
  website(anchor: HTMLAnchorElement, row: Row): void {
    anchor.href = String(row.website);
  }
  // END
}

// PLANT hardcoded-secret
export const client = { apiKey: 'k7Zq2nXw7LpR3vT9yBc6HdK', password: 'Summer2026!' };
// END

// PLANT insecure-random-token
export const token = (): string => Math.random().toString(36).slice(2);
// END

// PLANT url-from-input
export async function load(sort: string, search: string): Promise<Row[]> {
  const answer = await fetch('/api/orders?sort=' + sort + '&search=' + search);
  return answer.json();
}
// END
