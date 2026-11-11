import { Alert, Button } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { errorMessage } from '../api';
import { EvolutionApi } from '../evolution-api';
import type { EvolutionLearningPage } from '../evolution-api';
import { RecordPagination } from './RecordPagination';
import './EvolutionLearning.css';

/** 展示成功收录的来源，列表与分页总数均由服务端按收录状态筛选。 */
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

  return <section className="panel evolution-learning" aria-label="知识学习记录" aria-busy={loading}>
    <div className="evolution-learning-header">
      <div><h3>知识学习记录</h3><p>仅展示已成功收录到共享知识库的记录。</p></div>
      <Button loading={loading} onClick={() => setRefresh(value => value + 1)}>刷新知识学习记录</Button>
    </div>
    {error && <Alert type="error" message={error} />}
    {data && <>
      {!data.enabled && <Alert type="info" message="知识收录判断未开启。可到“机器人配置 → 自动决策”选择模型并启用知识收录判断。" />}
      {data.paused && <Alert type="info" message="主动行动总暂停中，后台暂不新增知识。" />}
      {!data.items.length && <p className="evolution-learning-empty">{data.total === 0 ? '暂无已收录的知识学习记录。' : '当前页暂无已收录记录。'}</p>}
      {!!data.items.length && <div className="table-scroll" role="region" aria-label="已收录知识记录" tabIndex={0}><table className="data-table evolution-learning-table">
        <thead><tr><th>来源 / 时间</th><th>收录原因</th><th>知识条目</th></tr></thead>
        <tbody>{data.items.map(item => <tr key={item.id}>
          <td>调用记录 #{item.id}<small>{item.create_time ?? '时间未知'}</small><small>{item.source === 'python:agent_bot_evolution_record' ? '自我演变' : item.type === 'agent' ? 'Agent 调用' : '模型调用'}</small></td>
          <td>{item.review.reason || '—'}</td>
          <td>{item.review.knowledge_id ? `知识 #${item.review.knowledge_id}` : '—'}</td>
        </tr>)}</tbody>
      </table></div>}
      <RecordPagination current={page} pageSize={size} total={data.total} loading={loading}
        hasNext={page * size < data.total} onChange={(number, limit) => { setPage(number); setSize(limit); }} />
    </>}
  </section>;
}
