import { useMemo, useState } from 'react';

/** 长 JSON 展开时才格式化；诊断字段保留归档的原始值。 */
export function RecordJson({ title, value, empty }: { title: string; value: unknown; empty: string }) {
  const [open, setOpen] = useState(false);
  const content = useMemo(() => open ? value == null ? empty :
    JSON.stringify(value, null, 2) : '',
    [open, value, empty]);
  return <details className="record-json" open={open}>
    <summary onClick={event => { event.preventDefault(); setOpen(value => !value); }}>{title}</summary>
    {open && <pre>{content}</pre>}
  </details>;
}
