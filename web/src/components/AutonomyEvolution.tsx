import { Alert, Button, Empty, Table } from 'antd';
import { useRef, useEffect, useState } from 'react';
import type { AutonomyApi } from '../autonomy-api';
import type { EvolutionCheck, EvolutionResearch } from '../evolution-api';
import { errorMessage } from '../api';

const labels = { verbosity: '详略', warmth: '亲切', humor: '幽默', initiative: '主动' };
const checkLabels: Record<EvolutionCheck['status'], string> = {
  no_evidence: '已检查，尚无可识别的本人表达反馈或有效偏好',
  collecting: '已收集反馈，净支持尚未形成新的档位变化',
  changed: '本轮已形成习惯变化', scope_paused: '长期互动演化范围已暂停',
  decision_denied: '自主决策未允许本批证据推动习惯变化', failed: '演进检查失败',
};

/** 独立主体的研究与应用入口；未预览或证据冲突时不允许直接写习惯。 */
export function AutonomyEvolution({ api, id }: { api: AutonomyApi; id: string }) {
  const [status, setStatus] = useState<EvolutionResearch | null>();
  const [check, setCheck] = useState<EvolutionCheck | null>();
  const [statusError, setStatusError] = useState('');
  const [research, setResearch] = useState<EvolutionResearch | null>();
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const pending = useRef<AbortController>();
  useEffect(() => {
    let active = true;
    let reading = false;
    const controller = new AbortController();
    /** 页面只读轮询后台已保存状态，后台继续负责自动演进，隐藏页不额外请求。 */
    async function refresh() {
      if (reading || document.hidden) return;
      reading = true;
      try {
        const result = await api.evolutionStatus(id, controller.signal);
        if (active) { setStatus(result.research); setCheck(result.check); setStatusError(''); }
      } catch (failure) { if (active) setStatusError(errorMessage(failure)); }
      finally { reading = false; }
    }
    setStatus(undefined); setCheck(undefined); setResearch(undefined);
    void refresh();
    const interval = window.setInterval(() => void refresh(), 10000);
    return () => { active = false; controller.abort(); pending.current?.abort(); window.clearInterval(interval); };
  }, [api, id]);
  /** 研究读取本人有效偏好记忆并幂等登记依据，不调用模型或应用习惯。 */
  async function preview() {
    const controller = new AbortController(); pending.current = controller;
    setBusy(true); setError('');
    try { const result = await api.evolution(id, controller.signal); if (!controller.signal.aborted) setResearch(result.research); }
    catch (failure) { if (!controller.signal.aborted) setError(errorMessage(failure)); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }
  /** 手动应用重新核对反馈与版本，失败后保留预览便于重新研究。 */
  async function apply() {
    if (!research) return;
    setBusy(true); setError('');
    try { await api.advanceEvolution(id, research); await preview(); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }
  return <section aria-label="独立Agent自我演进">
    <p>后台循环会自动读取本人对话和有效偏好记忆，满足三次独立净支持后自动演进，无需点击按钮或等待模型回复。</p>
    <p>需要持续智能体 worker 运行、身份已启用、主动行动总暂停关闭且长期互动演化开启。没有新证据时不调用模型，循环检查后休眠。预览和手动演进用于核对及补充操作。</p>
    {statusError && <Alert type="error" message={statusError} />}
    {check && <p>最近后台检查：{check.checked_at} · {checkLabels[check.status]}{check.error_code ? ` · ${check.error_code}` : ''}</p>}
    {status === null && !check && <p>尚无后台检查结果；请确认身份已启用、主动行动总暂停关闭，并且智能体服务正在运行。</p>}
    {status && <Table caption="后台已保存的当前习惯（每10秒刷新）" pagination={false} rowKey="dimension" dataSource={Object.entries(status.before).map(([dimension, value]) => ({ dimension, value }))} columns={[
      { title: '习惯', dataIndex: 'dimension', render: (value: keyof typeof labels) => labels[value] },
      { title: '当前档位', dataIndex: 'value' },
    ]} />}
    {status === null && <p>后台尚未形成演进画像，等待本人对话或有效偏好记忆。</p>}
    <Button onClick={() => void preview()} loading={busy}>预览演进研究</Button>
    {error && <Alert type="error" message={error} />}
    {research === null && <Empty description="尚无可研究的明确反馈或偏好记忆。可以直接说“简洁一点”，或保存自己的表达偏好。" />}
    {research && <><Table pagination={false} rowKey="dimension" dataSource={research.changes} columns={[
      { title: '习惯', dataIndex: 'dimension', render: (value: keyof typeof labels) => labels[value] },
      { title: '预计变化', render: (_, row) => `${row.before} → ${row.after}` },
      { title: '净支持', dataIndex: 'net_support' }, { title: '不同日期', dataIndex: 'dates' },
    ]} /><p>手动应用只需一次净支持；自动演进需三次独立净支持，不再等待跨日期或七天。相反证据抵消，每次最多一档。</p>
      {!!research.memory_evidence?.length && <Table caption="参与研究的偏好记忆" rowKey={row => `${row.memory_id}-${row.dimension}`} pagination={false} dataSource={research.memory_evidence} columns={[
        { title: '记忆', render: (_, row) => `#${row.memory_id} · 版本 ${row.revision}` },
        { title: '偏好', dataIndex: 'content' }, { title: '来源原话', dataIndex: 'excerpt' },
      ]} />}
      <Button type="primary" loading={busy} disabled={!research.changes.some(row => row.eligible && row.before !== row.after)} onClick={() => void apply()}>手动演进</Button></>}
  </section>;
}
