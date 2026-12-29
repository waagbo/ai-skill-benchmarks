import { useEffect, useRef, useState } from 'react';

type Props = { note: string; rows: unknown[] };

// PLANT react-inner-html
export function Note({ note }: Props) {
  return <div dangerouslySetInnerHTML={{ __html: note }} />;
}
// END

// SAFE react-text
export function PlainNote({ note }: Props) {
  return <div>{note}</div>;
}
// END

export function Table({ rows }: Props) {
  const ref = useRef<HTMLElement & { rows: unknown[] }>(null);
  const [count] = useState(rows.length);
  useEffect(() => { if (ref.current) ref.current.rows = rows; }, [rows]);
  return <section ref={ref}>{count}</section>;
}
