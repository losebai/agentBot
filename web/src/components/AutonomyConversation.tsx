import { Alert, Button, Empty, Input, Space, Switch, Tag, Tooltip } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { useCallback, useEffect, useRef, useState } from 'react';
import type { AutonomyApi, AutonomousTask, ConversationEntry, Profile } from '../autonomy-api';
import { participant } from '../autonomy-api';
import { errorMessage } from '../api';
import { MarkdownRenderer } from './MarkdownRenderer';

const actionNames: Record<string, string> = { reflect: '自我观察', plan: '生成计划', recall: '长期检索', draft: '文字整理', consolidate: '记忆整理', review: '复盘', report: '汇报' };
const statusNames: Record<string, string> = { pending: '待执行', running: '执行中', retry: '等待重试', blocked: '策略等待', approval: '待审批', succeeded: '已完成', failed: '失败', cancelled: '已取消' };
const reflectionOutcomes: Record<string, string> = { sleep: '本轮暂不行动，等待下次观察。', task_created: '已创建后续任务。', intent_disabled: '已保留建议，未创建任务。', decision_denied: '行动未获授权，未创建任务。', awaiting_user: '已记录待确认问题，尚未发送。' };

/** 对话时间取真实发生时间，页面按本地时间显示。 */
function time(value: string) {
  return new Date(value).toLocaleString('zh-CN', { hour12: false });
}

/** 保留历史中的文字、投递回执与结构化结果，不把入队误写成已送达。 */
function SavedResult({ value }: { value: unknown }) {
  if (typeof value === 'string') return <MarkdownRenderer content={value} />;
  if (value === null || value === undefined) return <p>该步骤没有保存文字结果。</p>;
  if (typeof value !== 'object') return <p>{String(value)}</p>;
  const result = value as Record<string, unknown>;
  if (result.suppressed) return <p>重复汇报已抑制。</p>;
  if (typeof result.text === 'string') return <>
    {'queued' in result && <Tag color={result.delivery === 'delivered' ? 'green' : 'default'}>
      {result.delivery === 'delivered' ? '已投递' : result.queued ? '待投递' : '本地汇报'}
    </Tag>}
    <MarkdownRenderer content={result.text} />
  </>;
  if (typeof result.summary === 'string') return <MarkdownRenderer content={result.summary} />;
  if (Array.isArray(result.records)) return result.records.length
    ? <ul>{result.records.map((item, index) => <li key={index}>{String((item as Record<string, unknown>).content || '')}</li>)}</ul>
    : <p>未检索到记忆。</p>;
  if (typeof result.open_tasks === 'number') return <p>未完成任务：{result.open_tasks} · 已完成任务：{String(result.completed_tasks ?? 0)}</p>;
  return <pre>{JSON.stringify(value, null, 2)}</pre>;
}

/** 每轮仅把真实保存的最后一次输出作为答复，反思结论和实际执行回执分开展示。 */
function TaskReply({ task, name, createdAt }: { task: AutonomousTask; name: string; createdAt: string }) {
  const last = task.outputs.length - 1;
  const finalStep = task.steps[last];
  const reflection = finalStep?.action === 'reflect' && task.outputs[last] && typeof task.outputs[last] === 'object'
    ? task.outputs[last] as Record<string, unknown> : null;
  return <article className="autonomy-chat-message assistant">
    <div className="autonomy-chat-avatar" aria-hidden="true">{name.slice(0, 1)}</div>
    <div className="autonomy-chat-body">
      <div className="autonomy-chat-meta"><strong>{name}</strong><time>{time(createdAt)}</time><Tag>{statusNames[task.status] || task.status}</Tag></div>
      <details className="autonomy-chat-thinking"><summary>思考过程</summary>
        {task.steps.length ? <ol>{task.steps.map((step, index) => {
          const output = task.outputs[index];
          const saved = index < task.outputs.length;
          const reasoning = step.action === 'reflect' && output && typeof output === 'object'
            ? (output as Record<string, unknown>).reason : null;
          return <li key={index}><strong>{actionNames[step.action] || step.action}</strong>
            {step.text && <p>{step.text}</p>}
            {typeof reasoning === 'string' && reasoning && <div><span>判断依据</span><MarkdownRenderer content={reasoning} /></div>}
            {saved && index !== last && output != null && <SavedResult value={output} />}
            {!saved && <small>{index === task.cursor ? statusNames[task.status] || task.status : '尚未执行'}</small>}
          </li>;
        })}</ol> : <p>本轮没有保存可展示的过程。</p>}
        {task.steps.length > 0 && !task.steps.some(step => step.action === 'reflect') && <p>模型内部推理未保存；以上为已记录的任务步骤。</p>}
      </details>
      <div className="autonomy-chat-answer" aria-label="对话结果">
        {reflection && typeof reflection.reflection === 'string'
          ? <MarkdownRenderer content={reflection.reflection} />
          : last >= 0 ? <SavedResult value={task.outputs[last]} />
            : <p>{statusNames[task.status] || task.status}，尚无回复结果。</p>}
        {reflection && task.reflection_result && <p>{reflectionOutcomes[task.reflection_result.outcome] || task.reflection_result.outcome}</p>}
        {task.error_code && <Alert type={task.status === 'failed' ? 'error' : 'warning'} showIcon message={task.error_code} />}
      </div>
    </div>
  </article>;
}

/** 只读持久对话；最新页刷新保留已加载的历史，并重新验证来源是否过期。 */
export function AutonomyConversation({ api, profile, active }: { api: AutonomyApi; profile: Profile; active: boolean }) {
  const [entries, setEntries] = useState<ConversationEntry[]>([]);
  const [before, setBefore] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(profile.owner.channel === 'local');
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const requestKey = useRef<string>();
  const pending = useRef<AbortController>();
  const loadedPages = useRef(1);
  const conversation = useRef<HTMLDivElement>(null);
  const latestId = useRef<string>();

  /** 翻页追加旧记录；刷新从头重新读取已加载的范围，过期来源不能留在旧页。 */
  const load = useCallback(async (cursor = '') => {
    if (pending.current) return;
    const controller = new AbortController(); pending.current = controller;
    setLoading(true); setError('');
    try {
      let page = await api.conversations(profile.id, cursor, controller.signal);
      if (controller.signal.aborted) return;
      if (cursor) {
        setEntries(old => [...old.filter(item => !page.items.some(next => next.id === item.id)), ...page.items]);
        loadedPages.current += 1;
      } else {
        const refreshed = [...page.items];
        for (let index = 1; index < loadedPages.current && page.next_before; index++) {
          page = await api.conversations(profile.id, page.next_before, controller.signal);
          if (controller.signal.aborted) return;
          refreshed.push(...page.items);
        }
        setEntries(refreshed);
      }
      setBefore(page.next_before);
    } catch (failure) {
      if (!controller.signal.aborted) { setError(errorMessage(failure)); setEntries([]); loadedPages.current = 1; }
    } finally {
      if (pending.current === controller) { pending.current = undefined; setLoading(false); }
    }
  }, [api, profile.id]);

  useEffect(() => {
    if (active) void load();
    return () => { pending.current?.abort(); pending.current = undefined; };
  }, [load, active]);
  useEffect(() => {
    if (!active || !refreshing) return;
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 5000);
    return () => window.clearInterval(timer);
  }, [active, refreshing, load]);
  useEffect(() => {
    // 新消息出现时滚动到底部，加载更早记录时不打断正在阅读的位置。
    if (entries[0]?.id && entries[0].id !== latestId.current) {
      latestId.current = entries[0].id;
      if (conversation.current) conversation.current.scrollTop = conversation.current.scrollHeight;
    }
  }, [entries]);

  /** 网络失败保留正文和幂等键，重试不会创建重复回复任务。 */
  async function send() {
    if (sending || !draft.trim()) return;
    setSending(true); setError('');
    requestKey.current ||= crypto.randomUUID();
    try {
      await api.send(profile.id, draft.trim(), requestKey.current);
      setDraft(''); requestKey.current = undefined;
      pending.current?.abort(); pending.current = undefined;
      await load(); setRefreshing(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSending(false); }
  }

  // 后端按最新在前返回；先按时间顺序铺开，再去除同一来源在情节与任务审计中的重复发言。
  const seenEpisodes = new Set<string>();
  return <section className="autonomy-conversations" aria-label="自主循环对话">
    <div className="autonomy-conversation-toolbar"><h2>循环对话</h2><Space wrap>
      <label>自动刷新 <Switch aria-label="自动刷新对话" checked={refreshing} onChange={setRefreshing} /></label>
      <Tooltip title="刷新对话"><Button icon={<ReloadOutlined />} aria-label="刷新对话" loading={loading} onClick={() => void load()} /></Tooltip>
    </Space></div>
    {error && <Alert type="error" showIcon message={error} />}
    {!entries.length ? <Empty description={loading ? '正在读取对话' : '暂无循环对话'} /> : <div className="autonomy-chat-history" aria-label="对话内容" aria-busy={loading} ref={conversation}>
      {before && <Button block disabled={loading} onClick={() => void load(before)}>更早对话</Button>}
      {[...entries].reverse().map(item => {
        const episode = item.episode;
        const showEpisode = episode && !seenEpisodes.has(episode.id);
        if (episode) seenEpisodes.add(episode.id);
        const userText = showEpisode ? episode.text : !episode && !item.source_expired ? item.task?.goal : null;
        // 非聊天任务也会进入历史；没有本人来源的目标归于计划，不能伪装成用户发言。
        const source = episode?.source === 'third_party';
        const goalOnly = !episode && !!item.task && !item.task.request_id?.startsWith('chat:');
        const author = source ? '第三方资料' : goalOnly ? '自主目标' : `用户 ${participant(profile.owner)}`;
        return <div className="autonomy-chat-turn" key={item.id}>
          {item.source_expired && !episode && <p className="autonomy-chat-expired">来源情节已过期</p>}
          {userText && <article className="autonomy-chat-message user">
            <div className="autonomy-chat-avatar" aria-hidden="true">{source ? '资' : goalOnly ? '计' : '你'}</div>
            <div className="autonomy-chat-body"><div className="autonomy-chat-meta"><strong>{author}</strong><time>{time(episode?.occurred_at || item.created_at)}</time></div>
              <MarkdownRenderer content={userText} /></div>
          </article>}
          {item.task ? <TaskReply task={item.task} name={profile.identity.name} createdAt={item.created_at} />
            : episode?.summary && <article className="autonomy-chat-message assistant"><div className="autonomy-chat-avatar" aria-hidden="true">{profile.identity.name.slice(0, 1)}</div>
              <div className="autonomy-chat-body"><div className="autonomy-chat-meta"><strong>{profile.identity.name}</strong><Tag>资料摘要</Tag></div><MarkdownRenderer content={episode.summary} /></div></article>}
        </div>;
      })}
    </div>}
    {profile.owner.channel === 'local' && <form className="autonomy-composer" onSubmit={event => { event.preventDefault(); void send(); }}>
      <label htmlFor="autonomy-message">与 {profile.identity.name} 对话</label>
      <Input.TextArea id="autonomy-message" aria-label="发送给独立智能体" value={draft} maxLength={4000} rows={3} disabled={sending}
        onChange={event => { setDraft(event.target.value); requestKey.current = undefined; }} placeholder="输入消息，回复由独立循环处理…" />
      <div><span>{profile.policy.paused ? '身份已暂停，消息保存后等待恢复' : '消息持久化后由独立循环回复'}</span><Button type="primary" htmlType="submit" loading={sending} disabled={!draft.trim()}>发送消息</Button></div>
    </form>}
  </section>;
}
