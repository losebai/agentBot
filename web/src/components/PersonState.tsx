import { Alert, Button, Progress, Space } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { errorMessage } from '../api';
import { EvolutionApi, type PersonState } from '../evolution-api';

/** Agent 切换时卸载旧状态，避免短暂显示前一个角色的心情。 */
export function PersonStatePanel({ token, agentId }: { token: string; agentId: number | null }) {
  return <PersonStateBody key={`${token}-${agentId}`} token={token} agentId={agentId} />;
}

/** 独立读取共享档案和 Agent 心情，刷新和卸载都会取消旧请求。 */
function PersonStateBody({ token, agentId }: { token: string; agentId: number | null }) {
  const api = useMemo(() => new EvolutionApi(token), [token]);
  const [state, setState] = useState<PersonState>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    void api.personState(agentId, controller.signal).then(value => {
      if (!controller.signal.aborted) setState(value);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(errorMessage(failure));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [agentId, api, refresh]);

  return <section className="panel" aria-label="人物档案与心情">
    <Space wrap><h2>人物档案</h2><Button loading={loading} onClick={() => setRefresh(value => value + 1)}>刷新档案与心情</Button></Space>
    {error && <Alert type="error" showIcon message={error} />}
    {state && !error && <>
      <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{state.profile ?? '暂无人物档案。'}</p>
      <h3>当前心情</h3>
      {state.mood === null ? <p>选择 Agent 后查看心情。</p>
        : <Progress percent={state.mood} format={value => `${value} / 100`} />}
    </>}
  </section>;
}
