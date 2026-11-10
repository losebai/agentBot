import { Alert, Button, Empty, Space, Tag } from 'antd';
import { useEffect, useRef, useState } from 'react';
import type { AutonomyApi, TaskExperience } from '../autonomy-api';
import { errorMessage } from '../api';

const labels = { candidate: '待验证', confirmed: '人工确认有用', retired: '已停用' };

/** 经验来源、执行观察和人工判断分别展示，切换身份后丢弃旧请求的结果。 */
export function AutonomyExperiences({ api, id }: { api: AutonomyApi; id: string }) {
  const [items, setItems] = useState<TaskExperience[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const pending = useRef<AbortController>();
  useEffect(() => {
    const controller = new AbortController();
    pending.current = controller;
    setItems([]); setError(''); setBusy(true);
    api.experiences(id, controller.signal).then(rows => {
      if (!controller.signal.aborted) setItems(rows);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(errorMessage(failure));
    }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [api, id, refresh]);

  /** 只提交所见版本，失败保留内容供核对，绝不自动重试覆盖新的人工判断。 */
  async function decide(item: TaskExperience, decision: 'useful' | 'retire' | 'retest') {
    const controller = pending.current;
    if (!controller || controller.signal.aborted || busy) return;
    setBusy(true); setError('');
    try {
      const updated = await api.decideExperience(id, item, decision, controller.signal);
      if (!controller.signal.aborted) setItems(rows => rows.map(row => row.source_task_id === updated.source_task_id ? updated : row));
    } catch (failure) { if (!controller.signal.aborted) setError(errorMessage(failure)); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }

  return <section aria-label="任务经验">
    <p>在宿主策略开启“从任务学习经验”及自我循环后，反思会从已结束的文字任务提炼方法；后续相似目标会参考最多两条经验。</p>
    <p>方法先标为待验证。参考后的完成次数不代表答案正确，也不证明方法有效。连续两次执行失败会停用，人工核对后可重新试用。每个身份最多保留32条，停止学习后保留记录。</p>
    <Button loading={busy} onClick={() => setRefresh(value => value + 1)}>刷新任务经验</Button>
    {error && <Alert type="error" message={error} />}
    {!busy && !items.length && <Empty description="尚无任务经验，等待后台反思提炼有来源的方法。" />}
    {items.map(item => <article key={item.source_task_id} className="panel">
      <h3>{item.applicability}</h3><Tag>{labels[item.status]}</Tag>
      <ol>{item.method.map((step, index) => <li key={index}>{step}</li>)}</ol>
      {item.caution && <p>限制与教训：{item.caution}</p>}
      <p>来源任务：{item.source_goal}（{item.source_status === 'succeeded' ? '执行完成' : '执行失败'}）</p>
      <blockquote>{item.evidence_excerpt}</blockquote>
      <p>版本 {item.revision} · 参考后完成 {item.completed} 次 · 参考后失败 {item.failed} 次</p>
      <Space wrap>
        {item.status !== 'retired' && <><Button disabled={busy || item.status === 'confirmed'} onClick={() => void decide(item, 'useful')}>确认有用</Button>
          <Button danger disabled={busy} onClick={() => void decide(item, 'retire')}>停用经验</Button></>}
        {item.status === 'retired' && <Button disabled={busy} onClick={() => void decide(item, 'retest')}>重新试用</Button>}
      </Space>
    </article>)}
  </section>;
}
