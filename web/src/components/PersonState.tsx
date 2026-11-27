import { Alert, Button, Progress, Space } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { errorMessage } from '../api';
import { EvolutionApi, type PersonState } from '../evolution-api';

/** 长度对应分数，颜色区分心情区间；空槽着色使零分也能辨认。 */
function MoodProgress({ score }: { score: number }) {
  const color = score < 40 ? '#d64550' : score < 70 ? '#b86b15' : '#24836b';
  return <Progress aria-label="当前心情" percent={score} showInfo={false}
    strokeColor={color} trailColor={`${color}22`} />;
}

/** 心情与档案共用一次读取，切换角色或离开页面时停用旧结果，不重建编辑表单。 */
export function PersonStatePanel({ token, agentId, active = true, children }: {
  token: string; agentId: number | null; active?: boolean;
  children: (mood: ReactNode, profile: ReactNode) => ReactNode;
}) {
  const api = useMemo(() => new EvolutionApi(token), [token]);
  const [refresh, setRefresh] = useState(0);
  const request = useMemo(() => ({ api, agentId, active, refresh }), [api, agentId, active, refresh]);
  const [result, setResult] = useState<{ request: typeof request; state?: PersonState; error?: string }>();

  useEffect(() => {
    if (!request.active) return;
    const controller = new AbortController();
    void request.api.personState(request.agentId, controller.signal).then(state => {
      if (!controller.signal.aborted) setResult({ request, state });
    }).catch(failure => {
      if (!controller.signal.aborted) setResult({ request, error: errorMessage(failure) });
    });
    return () => controller.abort();
  }, [request]);

  if (!active) return children(null, null);
  const current = result?.request === request ? result : undefined;
  const loading = current === undefined;
  const state = current?.state;
  const error = current?.error;
  const mood = agentId !== null && !error && <aside className="agent-mood" aria-label="当前心情">
    <h2>当前心情</h2>
    {loading ? <p>正在读取…</p> : state && (state.mood === null ? <p>暂无心情记录。</p>
      : <MoodProgress score={state.mood} />)}
  </aside>;
  const profile = <section className="panel agent-person-profile" aria-label="人物档案">
    <Space wrap><h2>人物档案</h2><Button loading={loading} onClick={() => setRefresh(value => value + 1)}>刷新档案与心情</Button></Space>
    {error && <Alert type="error" showIcon message={error} />}
    {state && <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{state.profile ?? '暂无人物档案。'}</p>}
  </section>;
  return children(mood, profile);
}
