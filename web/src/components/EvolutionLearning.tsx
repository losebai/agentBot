import { Alert, Button } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { errorMessage } from '../api';
import { EvolutionApi } from '../evolution-api';
import type { EvolutionLearningPage } from '../evolution-api';
import { RecordPagination } from './RecordPagination';

const statuses: Record<string, string> = {
  pending: '等待判断', reviewing: '正在判断', accepted: '已收录',
  rejected: '不收录', failed: '判断失败',
};

/** 展示真实知识学习来源与结果，零习惯变化不能掩盖已判断、被拒绝或失败的学习。 */
export function EvolutionLearning({ token }: { token: string }) {
  const api = useMemo(() => new EvolutionApi(token), [token]);
  const [page, setPage] = useState(1), [size, setSize] = useState(10);
  const [refresh, setRefresh] = useState(0);
  const [data, setData] = useState<EvolutionLearningPage>();
  const [loading, setLoading] = useState(true), [error, setError] = useState('');

  useEffect(() => {
    let active = true, reading = false;
    const controller = new AbortController();
    /** 可见页只读刷新；一次未完成时不叠加请求，切页或卸载立即取消旧结果。 */
    async function load() {
      if (reading || document.hidden) return;
      reading = true; setLoading(true);
      try {
        const result = await api.learning(controller.signal, page, size);
        if (active) { setData(result); setError(''); }
      } catch (failure) { if (active) setError(errorMessage(failure)); }
      finally { reading = false; if (active) setLoading(false); }
    }
    setData(undefined);
    void load();
    const timer = window.setInterval(() => void load(), 10000);
    return () => { active = false; controller.abort(); window.clearInterval(timer); };
  }, [api, page, size, refresh]);

  return <section className="panel" aria-label="知识学习记录" aria-busy={loading}>
    <h3>知识学习记录</h3>
    <p>展示共享知识库中全部调用与演变后的真实知识判断。习惯变化只计入有明确反馈的档位调整；知识学习另行统计，判断拒绝也保留原因。</p>
    {error && <Alert type="error" message={error} />}
    {data && <>
      <p>{data.enabled ? '知识收录判断已开启。' : '知识收录判断未开启，新调用不会进入知识判断。请到“机器人配置 → 自动决策”选择模型并开启“启用知识收录判断”。'}{data.paused ? '主动行动总暂停中，后台不执行判断或新增知识。' : ''}</p>
      <p>{Object.entries(statuses).map(([status, label]) => `${label} ${data.summary?.[status] ?? 0}`).join(' · ')}</p>
      {!!data.summary?.pending && <p>待判断由独立智能体后台处理；若长期不变，请检查智能体服务和运行日志。</p>}
      {!data.items.length && <p>尚无知识判断来源记录。开启后新完成的模型调用或实际演变才会入队，运行时长本身不会生成知识。</p>}
      {!!data.items.length && <div className="table-scroll"><table className="data-table">
        <thead><tr><th>来源 / 时间</th><th>判断状态</th><th>原因</th><th>知识条目</th></tr></thead>
        <tbody>{data.items.map(item => <tr key={item.id}>
          <td>调用记录 #{item.id}<small>{item.create_time ?? '时间未知'}</small><small>{item.source === 'python:agent_bot_evolution_record' ? '自我演变' : item.type === 'agent' ? 'Agent 调用' : '模型调用'}</small></td>
          <td>{statuses[item.review.status] ?? item.review.status}</td>
          <td>{item.review.reason ?? item.review.error_code ?? '等待后台判断结果'}</td>
          <td>{item.review.knowledge_id ? `知识 #${item.review.knowledge_id}` : '—'}</td>
        </tr>)}</tbody>
      </table></div>}
      <RecordPagination current={page} pageSize={size} total={data.total} loading={loading}
        hasNext={page * size < data.total} onChange={(number, limit) => { setPage(number); setSize(limit); }} />
    </>}
    <Button loading={loading} onClick={() => setRefresh(value => value + 1)}>刷新知识学习记录</Button>
  </section>;
}
