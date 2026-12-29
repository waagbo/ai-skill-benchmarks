import { useEffect, useState } from 'react';

// PLANT high-complexity
export function format(value: unknown, type: string, empty: string, decimals: number, lang: string): string {
  if (value === null || value === undefined) return empty;
  if (type === 'number') {
    if (typeof value === 'number') {
      if (decimals > 0) {
        if (lang === 'nb') return value.toFixed(decimals).replace('.', ',');
        else if (lang === 'de') return value.toFixed(decimals).replace('.', ',');
        else return value.toFixed(decimals);
      } else if (value < 0) return '−' + Math.abs(value);
      else return String(value);
    } else if (typeof value === 'string' && value !== '') return value;
  } else if (type === 'date') {
    if (value instanceof Date) return value.toISOString();
    else if (typeof value === 'string' && value.length === 10) return value;
    else if (typeof value === 'number' && value > 0) return new Date(value).toISOString();
  } else if (type === 'status' || type === 'text') return String(value);
  return empty;
}
// END

// PLANT swallowed-exception
export function parse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {}
}
// END

// PLANT listener-never-removed
export function watch(element: HTMLElement, update: () => void): void {
  window.addEventListener('resize', () => { if (element.isConnected) update(); });
}
// END

// PLANT missing-effect-dependency
export function useRows(url: string): unknown[] {
  const [rows, setRows] = useState<unknown[]>([]);
  useEffect(() => { fetch(url).then(r => r.json()).then(setRows); }, []);
  return rows;
}
// END

// PLANT any-everywhere
export const first = (rows: any): any => rows[0];
// END
