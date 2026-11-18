import { useMemo, useState } from 'react';
import { displayModel } from '../model-display';

/** 长 JSON 展开时才格式化；诊断数据保留原值，展示副本隐藏内部模型引用。 */
export function RecordJson({ title, value, empty }: { title: string; value: unknown; empty: string }) {
  const [open, setOpen] = useState(false);
  const content = useMemo(() => open ? value == null ? empty :
    displayModel(JSON.stringify(value, null, 2)) : '',
    [open, value, empty]);
  return <details className="record-json" open={open}>
    <summary onClick={event => { event.preventDefault(); setOpen(value => !value); }}>{title}</summary>
    {open && <pre>{content}</pre>}
  </details>;
}
