import { HeartOutlined } from '@ant-design/icons';
import { Alert, Button, Progress, Space } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { errorMessage } from '../api';
import { EvolutionApi, type PersonState } from '../evolution-api';

/** 以文案区分心情区间，统一使用主题色；读取中或关闭时不显示分数。 */
function MoodDisplay({ score }: { score: number | null | undefined }) {
  const label = score == null ? null : score < 40 ? '抑郁' : score < 70 ? '平平常常' : '活跃';
  return <aside className="agent-mood" aria-label="当前心情">
    <div className="agent-mood-heading">
      <HeartOutlined aria-hidden="true" />
      <h3>当前心情</h3>
    </div>
    {score != null ? <>
      <div className="agent-mood-summary">
        <span className="agent-mood-value"><strong>{score}</strong> / 100</span>
        <span className="agent-mood-status">{label}</span>
      </div>
      <Progress aria-label="当前心情" aria-valuetext={`${label}，${score} / 100`} percent={score} showInfo={false}
        strokeColor="var(--accent-gradient)" trailColor="var(--surface)" />
      <div className="agent-mood-labels"><span>抑郁</span><span>活跃</span></div>
    </> : <p>{score === undefined ? '正在读取…' : '心情功能已关闭。'}</p>}
  </aside>;
}

/** 只在本次授权读取的档案中切换人物，不为每次选择重新请求。 */
function PersonProfileCascade({ people }: { people: PersonState['profile'] }) {
  const [selectedName, setSelectedName] = useState<string>();
  if (people === null) return <p>旧档案等待按共享记忆重新整理。</p>;
  if (people.length === 0) return <p>暂无人物档案。</p>;
  const selected = people.find(person => person.name === selectedName) ?? people[0];
  return <div className="agent-person-cascade">
    <div>
      <h4>人物列表</h4>
      <ul className="agent-person-names" aria-label="人物列表">
        {people.map(person => <li key={person.name}>
          <Button block autoInsertSpace={false} type={person === selected ? 'primary' : 'default'}
            aria-pressed={person === selected} onClick={() => setSelectedName(person.name)}>{person.name}</Button>
        </li>)}
      </ul>
    </div>
    <div aria-live="polite">
      <h4>{selected.name}的档案条目</h4>
      <ul className="agent-person-entries" aria-label={`${selected.name}的档案条目`}>
        {selected.entries.map(entry => <li key={entry}>{entry}</li>)}
      </ul>
    </div>
  </div>;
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
  const mood = agentId !== null && !error && <MoodDisplay score={state?.mood} />;
  const profile = <section className="panel agent-person-profile" aria-label="人物档案">
    <Space wrap><h3>人物档案</h3><Button loading={loading} onClick={() => setRefresh(value => value + 1)}>刷新档案与心情</Button></Space>
    {error && <Alert type="error" showIcon message={error} />}
    {state && <PersonProfileCascade people={state.profile} />}
  </section>;
  return children(mood, profile);
}
