import { ChoiceSelect } from '../components/ChoiceSelect';
import { Alert, Button, Spin, Tag } from 'antd';
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { AgentApi } from '../agent-api';
import { errorMessage } from '../api';
import { CallRecordsApi } from '../call-records-api';
import type { CallCategory, CallDetail, CallFilters, CallSummary } from '../call-records-api';
import type { Page, TokenUsage } from '../ai-types';
import { AgentRunDetail } from '../components/AgentRunDetail';
import { MarkdownRenderer } from '../components/MarkdownRenderer';
import { DetailDialog } from '../components/DetailDialog';
import { AgentToolSteps } from '../components/AgentToolSteps';
import { RecordPagination } from '../components/RecordPagination';
import { RecordJson } from '../components/RecordJson';

const types = {ordinary: '普通调用', agent: 'Agent 调用', auto_speak: '自动发言决策', unknown: '历史未知类型'};
const systemTypes = {auto_speak: '自动发言决策', command: '指令与自主任务'};
const memoryLogType = '记忆日志';
const memoryLogSource = 'python:agent_bot_memory_log';
const agentRunSource = 'python:agent_bot_agent_run';
const memoryReviewSource = 'python:chat_memory_buffer';
const memoryDecisions = new Set([
  'memory_context', 'memory_promotion', 'summarize_memory', 'apply_memory',
  'knowledge_admission', 'person_profile',
]);
const statuses: Record<string, string> = {running: '运行中', completed: '已完成', failed: '失败', cancelled: '已取消', unknown: '未知'};
const decisionSources: Record<string, string> = {
  auto_reply: '自动回复决策', auto_speak: '主动发言决策', execute_task: '任务执行决策',
  discover_task: '任务发现决策', summarize_memory: '记忆归纳决策', apply_memory: '记忆写入决策',
  self_reflection: '自我反思决策', learn_experience: '经验学习决策', evolve_personality: '习惯演化决策',
  memory_context: '语境分类', memory_promotion: '话题晋级审核', knowledge_admission: '知识收录判断',
  reply_actions: '回复侧表情与知识决策', sticker_analysis: '表情分析',
  agent_mood: '心情决策', person_profile: '人物档案归纳',
};
const businessSources: Record<string, string> = {
  autonomy: '持续智能体自主任务', failure_explanation: '失败说明', memory_funnel: '记忆漏斗',
  auto_speak: '独立自动发言决策',
};

/** 分开显示真实模型响应和宿主元数据；未曾归档的历史响应不从正文推断。 */
function CallResponseData({ record, related = false }: {record: CallDetail; related?: boolean}) {
  const data = record.data as Record<string, unknown> | null;
  const original = (data?.full_fields ? data.original_data : data) as Record<string, unknown> | null;
  const {llm_response, ...fields} = original ?? {};
  const rounds = record.model_steps?.flatMap(step => step.result?.llm_response == null ? [] :
    [{turn: step.turn, response: step.result.llm_response}]);
  const legacyResponse = !record.source.startsWith('python:') && original &&
    ['choices', 'output', 'done'].some(key => Object.hasOwn(original, key));
  const response = rounds?.length ? rounds : legacyResponse ? original : llm_response;
  const metadata = legacyResponse || llm_response !== undefined
    ? original === data ? fields : {...data, original_data: fields}
    : data;
  const prefix = related ? '关联' : '';
  return <>
    <RecordJson title={`${prefix}响应数据`} value={response} empty="未记录 LLM 响应" />
    <RecordJson title={`${prefix}记录元数据`} value={metadata} empty="未记录" />
  </>;
}

/** 漏斗日志是宿主处理记录，模型调用另有独立归档。 */
function recordType(record: CallSummary): string {
  if (record.source === memoryLogSource) return memoryLogType;
  return record.system_kind ? systemTypes[record.system_kind] : types[record.type];
}

/** 展示宿主实际执行的分类、关联和送审结果；完整标识仍保留在详情中。 */
function MemoryLogDetail({detail}: {detail: CallDetail}) {
  const data = detail.data as Record<string, unknown>;
  const actions: Record<string, string> = {drop: '丢弃', ttl: '实时记忆', existing: '加入已有话题', new: '新建话题'};
  const results: Record<string, string> = {empty: '无有效原话', duplicate: '已处理过', discarded: '已丢弃', buffered: '已写入缓冲'};
  return <>
    {typeof data.source_event_id === 'string' && <p>来源事件：{data.source_event_id}</p>}
    {typeof data.request_id === 'string' && <p>会话请求 ID：{data.request_id}</p>}
    {typeof data.result === 'string' && <p>处理结果：{results[data.result]}</p>}
    {typeof data.action === 'string' && <p>语境分类：{actions[data.action]}</p>}
    {typeof data.topic_id === 'number' && <p>话题 #{data.topic_id} · {data.first_promotion === true ? '首次达标' : '本次未触发首次达标'}</p>}
    {typeof data.knowledge_queued === 'boolean' && <p>知识审核：{data.knowledge_queued ? '已送审' : '未送审'}</p>}
    {detail.status === 'failed' && typeof data.stage === 'string' && <p>失败阶段：{data.stage}</p>}
    <section aria-label="记忆处理流程">
      <h3>记忆处理流程</h3>
      <ol className="memory-call-flow" role="list">
        <li><strong>检查来源</strong>{(data.result === 'empty' || data.result === 'duplicate') && ` · ${results[data.result]}`}</li>
        {typeof data.classification_request_id === 'string' ? <MemoryCallNode label="语境分类"
          record={detail.related_records?.find(record => record.decision_action === 'memory_context')} />
          : data.stage === 'classification' && <li><strong>语境分类</strong> · 未发起模型调用</li>}
        {(data.stage === 'buffer_write' || data.result === 'buffered' || typeof data.buffer_id === 'number') && <li>
          <strong>写入缓冲</strong> · {data.result === 'buffered' || typeof data.buffer_id === 'number'
            ? '已写入' : statuses[detail.status]}
        </li>}
        {(data.stage === 'knowledge_enqueue' || data.knowledge_queued === true) && <li>
          <strong>知识送审</strong> · {data.knowledge_queued === true ? '已送审（不等于已收录）' : statuses[detail.status]}
        </li>}
        {data.stage === 'tagged_admission' && <MemoryCallNode label="话题晋级审核"
          record={detail.related_records?.find(record => record.decision_action === 'memory_promotion')} />}
        <li data-status={detail.status}><strong>处理结果</strong> · {statuses[detail.status] ?? detail.status}
          {typeof data.result === 'string' && ` · ${results[data.result]}`}
          {failureCode(data) && ` · ${failureCode(data)}`}
        </li>
      </ol>
    </section>
    <RecordJson title="处理数据" value={data} empty="未记录" />
  </>;
}

/** 模型节点默认折叠；缺少可核实的归档时不借用其他调用的状态或模型。 */
function MemoryCallNode({label, record}: {label: string; record?: CallDetail}) {
  if (!record) return <li><strong>{label}</strong> · 无可核实的模型归档</li>;
  const error = failureCode(record.data);
  return <li data-status={record.status}><details>
    <summary><strong>{label} #{record.id}</strong> · {record.model ?? '未记录模型'} · {statuses[record.status] ?? record.status}{error && ` · ${error}`}</summary>
    <p>请求 ID：{record.request_id}</p>
    <CallTokenUsage usage={record.usage} />
    <h4>输入</h4><pre>{record.content ?? '未记录'}</pre>
    <h4>输出</h4><MarkdownRenderer content={record.replay_context || '没有回复正文。'} />
    <CallResponseData record={record} related />
  </details></li>;
}

/** 归档来源只映射界面文案，不代表调用一定由系统主动发起。 */
function archiveSourceLabel(source: string): string {
  return source === agentRunSource ? '触发' : source;
}

/** 已知自动决策直接显示业务名称，历史记录保留原始标识以便核对。 */
function callSource(record: CallSummary, memory = false): string {
  if (memory && record.source === memoryLogSource) return 'QQ 记忆漏斗日志';
  if (memory && record.source === memoryReviewSource) return '知识审核回执';
  if (memory && record.source === 'python:agent_bot_ai_session'
      && record.request_id?.startsWith('qq-memory-') && record.session_Id?.endsWith(':memory')) {
    return '会话摘要生成';
  }
  const {call_origin: origin, decision_action: action} = record;
  if (origin === 'automatic_decision') {
    return action ? decisionSources[action] ?? action : '自动决策';
  }
  return origin ? businessSources[origin] ?? origin : archiveSourceLabel(record.source);
}

/** 原调用失败与后续说明成功是两个结果，不能用说明的成功状态覆盖原错误。 */
function failureCode(data: unknown): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const value = data as Record<string, unknown>;
  return typeof value.error_code === 'string' ? value.error_code : failureCode(value.original_data);
}

/** 只展示已脱敏的归档消息和调用结果，不推断未保存的模型步骤。 */
function SystemCallTrace({record}: {record: CallDetail}) {
  const [open, setOpen] = useState(false);
  const host = record.source === memoryLogSource;
  const messages = (record.request_context as {messages?: unknown} | null)?.messages;
  const roles: Record<string, string> = {system: '系统提示词', user: '用户消息', assistant: '助手消息', tool: '工具消息'};
  const error = failureCode(record.data);
  return <details className="record-json" open={open}>
    <summary onClick={event => { event.preventDefault(); setOpen(value => !value); }}>执行轨迹</summary>
    {open && <ol>
      {!host && (Array.isArray(messages) && messages.length ? messages.map((message, index) => {
        const {role, content} = message;
        if (index === messages.length - 1 && role === 'user' && content === record.content) return null;
        return <li key={index}><details>
          <summary>{roles[role] ?? '请求消息'}</summary>
          <pre>{typeof content === 'string' && content ? content : '未保存正文'}</pre>
        </details></li>;
      }) : <li>未保存请求消息。</li>)}
      <li>{host ? '记忆漏斗处理' : '调用结果'}：{statuses[record.status] ?? record.status}
        {record.duration != null && ` · ${record.duration} ms`}{error && ` · ${error}`}
      </li>
    </ol>}
  </details>;
}

/** 子调用有明确持久标记；不从正文语气推断它是否是失败说明。 */
function failureExplanation(data: unknown): boolean {
  return Boolean(data && typeof data === 'object'
    && (data as Record<string, unknown>).call_origin === 'failure_explanation');
}

/** 后台知识判断独立于原调用状态，直接展示收录结果及可追溯的知识编号。 */
function knowledgeReviewResult(data: unknown): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const value = (data as Record<string, unknown>).knowledge_review;
  if (!value || typeof value !== 'object') return undefined;
  const review = value as Record<string, unknown>;
  const statuses: Record<string, string> = {
    pending: '等待判断', reviewing: '正在判断', accepted: '已收录',
    rejected: '不收录', failed: '判断失败',
  };
  const status = typeof review.status === 'string' ? statuses[review.status] : undefined;
  if (!status) return undefined;
  const id = typeof review.knowledge_id === 'number' ? ` · 知识 #${review.knowledge_id}` : '';
  const reason = typeof review.reason === 'string' ? ` · ${review.reason}` : '';
  const error = typeof review.error_code === 'string' ? ` · ${review.error_code}` : '';
  return `${status}${id}${reason}${error}`;
}

/** 用量缺失显示未知，明确零值仍显示 0，数字不做缩写以便核对账单。 */
function tokenCount(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString('zh-CN');
}

/** 列表与详情共用用量展示；多轮 Agent 只对上报缓存的输入计算命中率。 */
const CallTokenUsage = memo(function CallTokenUsage({ usage, compact = false }: { usage?: TokenUsage; compact?: boolean }) {
  const denominator = usage?.cache_prompt_tokens ?? usage?.prompt_tokens;
  const hitRate = usage?.cached_tokens != null && denominator != null && denominator > 0
    ? `${(usage.cached_tokens / denominator * 100).toFixed(1)}%` : '—';
  const metrics = [
    ['输入', tokenCount(usage?.prompt_tokens)],
    ['输出', tokenCount(usage?.completion_tokens)],
    ['缓存', tokenCount(usage?.cached_tokens)],
    ['总计', tokenCount(usage?.total_tokens)],
    ['缓存命中率', hitRate],
  ];
  return <div className={`call-token-usage${compact ? ' compact' : ''}`}>
    <dl>{metrics.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {!compact && <p>缓存 Token 已包含在输入中，不额外计入总量。未上报的用量显示为 —。
      {usage?.cached_tokens != null && denominator != null
        && <> 缓存统计覆盖的输入：{tokenCount(denominator)} Token。</>}
    </p>}
  </div>;
});

/** 输入、输出与执行轨迹分别展示；请求上下文保留完整已归档快照供诊断。 */
function AgentCallTrace({ record, contextTitle }: { record: CallDetail; contextTitle: string }) {
  const response = record.replay_context;
  return <>
    <h3>当前输入提示词</h3><pre>{record.content ?? '未记录'}</pre>
    <h3>模型输出</h3>
    {response == null ? <p>未记录模型输出。</p> : <MarkdownRenderer content={response} />}
    <AgentToolSteps steps={[...(record.model_steps ?? []), ...(record.tool_steps ?? [])]}
      prompt={record.content} requestContext={record.request_context} />
    <RecordJson title={contextTitle} value={record.request_context} empty="未保存请求上下文。" />
  </>;
}

/** 记忆中心复用现有归档详情；分类在后端分页前完成，不改变原视图。 */
export function CallRecords({token, category = 'conversation'}: {token: string; category?: CallCategory}) {
  const memory = category === 'memory';
  const system = category !== 'conversation';
  const initial: CallFilters = {type: '', session_id: '', status: '', system_kind: '', call_source: ''};
  const api = useMemo(() => new CallRecordsApi(token), [token]);
  const agent = useMemo(() => new AgentApi(token), [token]);
  const [draft, setDraft] = useState(initial), [filters, setFilters] = useState(initial);
  const [page, setPage] = useState<Page<CallSummary>>({items: [], next_cursor: null});
  const [pageNumber, setPageNumber] = useState(1), [pageSize, setPageSize] = useState(10);
  const [total, setTotal] = useState<number | null>(null), [countError, setCountError] = useState('');
  const [detail, setDetail] = useState<CallDetail>(), [steps, setSteps] = useState<CallDetail>();
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [refresh, setRefresh] = useState(0);
  const detailRequest = useRef<AbortController>();
  const [selected, setSelected] = useState<number>();
  const [detailLoading, setDetailLoading] = useState(false), [detailError, setDetailError] = useState('');
  // 缓存只属于当前认证、筛选、页大小和刷新代际，翻回已读页无需再次查询。
  const pageCache = useMemo(() => new Map<number, Page<CallSummary>>(),
    [api, filters, category, pageSize, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    setTotal(null); setCountError('');
    api.count({ ...filters, category }, controller.signal).then(result => {
      if (!controller.signal.aborted) {
        setTotal(result.total);
      }
    }).catch(error => { if (!controller.signal.aborted) setCountError(errorMessage(error)); });
    return () => controller.abort();
  }, [api, filters, category, refresh]);

  useEffect(() => {
    if (total !== null) setPageNumber(page => Math.min(page, Math.max(1, Math.ceil(total / pageSize))));
  }, [total, pageSize]);

  useEffect(() => {
    const controller = new AbortController();
    detailRequest.current?.abort(); setSelected(undefined); setDetail(undefined); setSteps(undefined); setBusy(true);
    const cached = pageCache.get(pageNumber);
    if (cached) { setPage(cached); setError(''); setBusy(false); }
    else {
      setPage({ items: [], next_cursor: null });
      // 切换筛选时丢弃迟到的列表响应，避免页码与内容不一致。
      api.list({...filters, category}, pageNumber, pageSize, controller.signal).then(result => {
        if (!controller.signal.aborted) {
          pageCache.set(pageNumber, result); setPage(result); setError('');
        }
      }).catch(e => { if (!controller.signal.aborted) setError(errorMessage(e)); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    }
    return () => { controller.abort(); detailRequest.current?.abort(); };
  }, [api, filters, pageNumber, pageSize, refresh, category, pageCache]);

  /** 关闭时立即取消请求，迟到的响应不能重新打开详情或覆盖列表。 */
  function close() {
    detailRequest.current?.abort(); setSelected(undefined); setDetail(undefined); setSteps(undefined);
  }

  /** 先打开弹窗再加载正文，错误与加载状态都留在当前详情内。 */
  async function open(id: number) {
    detailRequest.current?.abort();
    const controller = new AbortController(); detailRequest.current = controller;
    setSelected(id); setDetail(undefined); setSteps(undefined); setDetailLoading(true); setDetailError('');
    try {
      const result = await api.detail(id, controller.signal);
      if (!controller.signal.aborted) setDetail(result);
    } catch (e) { if (!controller.signal.aborted) setDetailError(errorMessage(e)); }
    finally { if (!controller.signal.aborted) setDetailLoading(false); }
  }
  return <div className={memory ? 'call-records' : 'page-content call-records'}>
    <div className="page-heading">{!memory && <div><p className="eyebrow">{system ? 'SYSTEM CALLS' : 'CALL HISTORY'}</p><h1>{system ? '系统调用' : '调用记录'}</h1><p>{system ? '查看心情决策、记忆处理、自动发言、机器人指令和持续智能体后台任务触发的调用。' : '查看普通对话、Agent 对话和迁入的历史记录。'}</p></div>}<Button loading={busy} onClick={() => { setPageNumber(1); setRefresh(value => value + 1); }}>刷新记录</Button></div>
    {error && <Alert className="notice" type="error" message={error} />}
    {countError && <Alert className="notice" type="warning" message={`总条数统计失败：${countError}`} />}
    <form className="record-filter" onSubmit={e => {
      e.preventDefault(); setPageNumber(1);
      const source = draft.call_source.trim();
      setFilters({...draft, call_source: !system && source ? `archive:${source}` : source});
    }}>
      {!memory && <label>类型 <ChoiceSelect aria-label="类型" value={system ? draft.system_kind : draft.type} onChange={e => setDraft({...draft, [system ? 'system_kind' : 'type']: e})}><option value="">全部类型</option>{Object.entries(system ? {...systemTypes, memory_log: memoryLogType} : types).filter(([key]) => system || key !== 'auto_speak').map(([key, name]) => <option key={key} value={key}>{name}</option>)}</ChoiceSelect></label>}
      <label>来源 {system
        ? <ChoiceSelect aria-label="来源" value={draft.call_source} onChange={value => setDraft({...draft, call_source: value})}>
          <option value="">全部来源</option>
          {memory && <option value={`archive:${memoryLogSource}`}>QQ 记忆漏斗日志</option>}
          {memory && <option value={`archive:${memoryReviewSource}`}>知识审核回执</option>}
          {memory && <option value="memory:compression">会话摘要生成</option>}
          {!memory && <option value="origin:automatic_decision">全部自动决策</option>}
          {Object.entries(decisionSources).filter(([action]) => !memory || memoryDecisions.has(action))
            .map(([action, name]) => <option key={action} value={`decision:${action}`}>{name}</option>)}
          {!memory && Object.entries(businessSources).filter(([origin]) => origin !== 'failure_explanation').map(([origin, name]) => <option key={origin} value={`origin:${origin}`}>{name}</option>)}
          {!memory && <option value="origin:">未标记业务来源</option>}
        </ChoiceSelect>
        : <input value={draft.call_source} maxLength={191} placeholder="输入完整来源" onChange={e => setDraft({...draft, call_source: e.target.value})} />}
      </label>
      <label>会话 ID <input value={draft.session_id} maxLength={255} onChange={e => setDraft({...draft, session_id: e.target.value})} /></label>
      <label>状态 <ChoiceSelect aria-label="状态" value={draft.status} onChange={e => setDraft({...draft, status: e})}><option value="">全部状态</option>{Object.entries(statuses).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</ChoiceSelect></label>
      <Button htmlType="submit" disabled={busy}>筛选</Button>
    </form>
    {busy && <div role="status" aria-label="正在加载记录"><Spin size="small" /> 正在加载记录…</div>}
    <div className="panel table-wrap" aria-busy={busy}><table className="data-table"><thead><tr><th>ID / 时间</th><th>类型 / 会话</th><th>来源</th><th>模型</th><th>Token 用量</th><th>状态 / 耗时</th><th>操作</th></tr></thead><tbody>
      {page.items.map(item => <tr key={item.id}><td>#{item.id}<small>{item.create_time?.replace('T', ' ') ?? '时间未知'}</small></td><td><Tag>{recordType(item)}</Tag><small>{item.session_Id ?? '—'}</small></td><td title={item.source === agentRunSource ? item.source : undefined}>{system ? callSource(item, memory) : archiveSourceLabel(item.source)}</td><td>{item.source === memoryLogSource ? '不适用' : <>{item.model ?? '未记录模型'}<small>{item.provider_name ?? '供应商未知'}</small></>}</td><td>{item.source === memoryLogSource ? '不适用' : <CallTokenUsage usage={item.usage} compact />}</td><td>{statuses[item.status] ?? item.status}<small>{item.duration === null ? '耗时未知' : `${item.duration} ms`}</small></td><td><Button disabled={busy} onClick={() => void open(item.id)}>查看详情</Button></td></tr>)}
    </tbody></table>{!busy && !page.items.length && <p className="empty-list">暂无符合条件的调用记录。</p>}</div>
    <RecordPagination current={pageNumber} pageSize={pageSize} total={total} loading={busy}
      countFailed={Boolean(countError)}
      hasNext={Boolean(page.next_cursor)} onChange={(number, size) => { setPageSize(size); setPageNumber(number); }} />
    {selected !== undefined && <DetailDialog title={`${detail?.source === memoryLogSource ? '记忆日志' : '调用详情'} #${selected}`} loading={detailLoading} error={detailError} onClose={close}>
      {detail && <>
      <p>类型：{recordType(detail)} · 状态：{statuses[detail.status] ?? detail.status}</p>
      {(system || detail.call_origin) && <p>调用来源：{callSource(detail, memory)}</p>}
      {detail.source !== memoryLogSource && <p>模型：{detail.model ?? '未记录模型'}{detail.provider_name && ` · ${detail.provider_name}`}</p>}
      {knowledgeReviewResult(detail.data) && <p>知识收录判断：{knowledgeReviewResult(detail.data)}</p>}
      <p>请求 ID：{detail.request_id ?? '—'} · 用户凭据摘要：{detail.user_certificate ?? '未记录'}</p>
      <p title={detail.source === agentRunSource ? detail.source : undefined}>来源：{archiveSourceLabel(detail.source)} · 原始 ID：{detail.source_id}</p>
      {failureCode(detail.data) && <Alert type="error" message={`原调用失败：${failureCode(detail.data)}`} />}
      {detail.source === memoryLogSource ? <MemoryLogDetail detail={detail} /> : <>
      <h3>Token 用量</h3><CallTokenUsage usage={detail.usage} />
      {detail.type === 'agent' ? <AgentCallTrace record={detail} contextTitle="请求上下文" /> : <>
        <h3>用户输入</h3><pre>{detail.content ?? '未记录'}</pre><h3>模型回复</h3><MarkdownRenderer content={detail.replay_context || '没有回复正文。'} />
        <RecordJson key={`context-${detail.id}`} title="请求上下文" value={detail.request_context} empty="历史记录未保存请求上下文。" />
      </>}
      <CallResponseData key={detail.id} record={detail} />
      </>}
      {system && detail.type !== 'agent' && <SystemCallTrace record={detail} />}
      {detail.type === 'agent' && detail.execution_id && <div className="call-record-attachments">
        <Button onClick={() => setSteps(detail)}>查看附件</Button>
      </div>}
      {detail.source !== memoryLogSource && Boolean(detail.related_records?.length) && <section aria-label="原调用与失败记录">
        <h3>原调用与失败记录</h3>
        <p>各次调用独立保留输入、输出、错误与用量。失败说明生成成功不表示原任务成功。</p>
        {detail.related_records!.map(record => <article key={record.id}>
          <h4>{failureExplanation(record.data) ? '失败说明' : '关联原调用'} #{record.id}</h4>
          <p>状态：{statuses[record.status] ?? record.status} · 模型：{record.model ?? '未记录模型'}</p>
          <p>请求 ID：{record.request_id ?? '—'}</p>
          {failureCode(record.data) && <Alert type="error" message={`失败原因：${failureCode(record.data)}`} />}
          <CallTokenUsage usage={record.usage} />
          {record.type === 'agent' ? <AgentCallTrace record={record} contextTitle="关联请求上下文" /> : <>
            <h4>输入</h4><pre>{record.content ?? '未记录'}</pre>
            <h4>输出</h4><MarkdownRenderer content={record.replay_context || '没有回复正文。'} />
            <RecordJson title="关联请求上下文" value={record.request_context} empty="未记录" />
          </>}
          <CallResponseData record={record} related />
          {record.system_kind && record.type !== 'agent' && <SystemCallTrace record={record} />}
          {record.execution_id && record.type === 'agent' && <div className="call-record-attachments">
            <Button onClick={() => setSteps(record)}>查看关联附件</Button>
          </div>}
        </article>)}
      </section>}
      </>}
    </DetailDialog>}
    {steps?.execution_id && <AgentRunDetail api={agent} id={steps.execution_id}
      attachmentsOnly onClose={() => setSteps(undefined)} />}
  </div>;
}
