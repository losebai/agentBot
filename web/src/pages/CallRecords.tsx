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
import { displayModel } from '../model-display';

const types = {ordinary: '普通调用', agent: 'Agent 调用', auto_speak: '自动发言决策', unknown: '历史未知类型'};
const systemTypes = {auto_speak: '自动发言决策', command: '指令与自主任务'};
const statuses: Record<string, string> = {running: '运行中', completed: '已完成', failed: '失败', cancelled: '已取消', unknown: '未知'};

/** 详情使用持久来源标记识别自主任务，也兼容超长归档的扩展结构。 */
function autonomyRecord(data: unknown): boolean {
  if (!data || typeof data !== 'object') return false;
  const value = data as Record<string, unknown>;
  return value.call_origin === 'autonomy'
    || (value.original_data != null && autonomyRecord(value.original_data));
}

/** 总决策沿用系统调用归档，详情用动作标记说明正在判断哪一类行为。 */
function automaticDecisionAction(data: unknown): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const value = data as Record<string, unknown>;
  const names: Record<string, string> = {
    auto_reply: '自动回复', auto_speak: '主动发言', execute_task: '执行任务',
    discover_task: '发现任务', summarize_memory: '归纳记忆', apply_memory: '写入记忆',
    self_reflection: '自我反思', learn_experience: '吸取教训', evolve_personality: '演化习惯',
    knowledge_admission: '知识收录判断',
    reply_actions: '回复侧表情与知识决策',
  };
  if (value.call_origin === 'automatic_decision' && typeof value.decision_action === 'string') {
    return names[value.decision_action] ?? value.decision_action;
  }
  return automaticDecisionAction(value.original_data);
}

/** 原调用失败与后续说明成功是两个结果，不能用说明的成功状态覆盖原错误。 */
function failureCode(data: unknown): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const value = data as Record<string, unknown>;
  return typeof value.error_code === 'string' ? value.error_code : failureCode(value.original_data);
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

/** Agent 的请求消息交给轨迹展示；诊断区只保留其余字段，不重复展开系统提示词。 */
function AgentCallTrace({ record, contextTitle }: { record: CallDetail; contextTitle: string }) {
  const context = record.request_context;
  const { messages: _messages, ...metadata } = context != null && typeof context === 'object' && !Array.isArray(context)
    ? context as Record<string, unknown> : {};
  const response = record.replay_context;
  return <>
    <AgentToolSteps steps={[...(record.model_steps ?? []), ...(record.tool_steps ?? [])]}
      prompt={record.content} requestContext={context}
      response={response && record.status === 'failed' ? displayModel(response) : response} />
    <RecordJson title={contextTitle} value={Object.keys(metadata).length ? metadata : null} empty="未保存其他请求上下文。" />
  </>;
}

/** 普通和系统调用复用列表、用量与详情，分组筛选在后端分页前完成。 */
export function CallRecords({token, category = 'conversation'}: {token: string; category?: CallCategory}) {
  const system = category === 'system';
  const initial: CallFilters = {type: '', session_id: '', status: '', system_kind: ''};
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
  return <div className="page-content call-records">
    <div className="page-heading"><div><p className="eyebrow">{system ? 'SYSTEM CALLS' : 'CALL HISTORY'}</p><h1>{system ? '系统调用' : '调用记录'}</h1><p>{system ? '查看统一自动决策、自动发言决策、机器人指令和持续智能体后台任务触发的调用。' : '查看普通对话、Agent 对话和迁入的历史记录。'}</p></div><Button loading={busy} onClick={() => { setPageNumber(1); setRefresh(value => value + 1); }}>刷新记录</Button></div>
    {error && <Alert className="notice" type="error" message={error} />}
    {countError && <Alert className="notice" type="warning" message={`总条数统计失败：${countError}`} />}
    <form className="record-filter" onSubmit={e => { e.preventDefault(); setPageNumber(1); setFilters({...draft}); }}>
      <label>类型 <ChoiceSelect aria-label="类型" value={system ? draft.system_kind : draft.type} onChange={e => setDraft({...draft, [system ? 'system_kind' : 'type']: e})}><option value="">全部类型</option>{Object.entries(system ? systemTypes : types).filter(([key]) => system || key !== 'auto_speak').map(([key, name]) => <option key={key} value={key}>{name}</option>)}</ChoiceSelect></label>
      <label>会话 ID <input value={draft.session_id} maxLength={255} onChange={e => setDraft({...draft, session_id: e.target.value})} /></label>
      <label>状态 <ChoiceSelect aria-label="状态" value={draft.status} onChange={e => setDraft({...draft, status: e})}><option value="">全部状态</option>{Object.entries(statuses).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</ChoiceSelect></label>
      <Button htmlType="submit" disabled={busy}>筛选</Button>
    </form>
    {busy && <div role="status" aria-label="正在加载记录"><Spin size="small" /> 正在加载记录…</div>}
    <div className="panel table-wrap" aria-busy={busy}><table className="data-table"><thead><tr><th>ID / 时间</th><th>类型 / 会话</th><th>模型</th><th>Token 用量</th><th>状态 / 耗时</th><th>操作</th></tr></thead><tbody>
      {page.items.map(item => <tr key={item.id}><td>#{item.id}<small>{item.create_time?.replace('T', ' ') ?? '时间未知'}</small></td><td><Tag>{item.system_kind ? systemTypes[item.system_kind] : types[item.type]}</Tag><small>{item.session_Id ?? '—'}</small></td><td>{displayModel(item.model)}<small>{item.provider_name ?? '供应商未知'}</small></td><td><CallTokenUsage usage={item.usage} compact /></td><td>{statuses[item.status] ?? item.status}<small>{item.duration === null ? '耗时未知' : `${item.duration} ms`}</small></td><td><Button disabled={busy} onClick={() => void open(item.id)}>查看详情</Button></td></tr>)}
    </tbody></table>{!busy && !page.items.length && <p className="empty-list">暂无符合条件的调用记录。</p>}</div>
    <RecordPagination current={pageNumber} pageSize={pageSize} total={total} loading={busy}
      countFailed={Boolean(countError)}
      hasNext={Boolean(page.next_cursor)} onChange={(number, size) => { setPageSize(size); setPageNumber(number); }} />
    {selected !== undefined && <DetailDialog title={`调用详情 #${selected}`} loading={detailLoading} error={detailError} onClose={close}>
      {detail && <>
      <p>类型：{detail.system_kind ? systemTypes[detail.system_kind] : types[detail.type]} · 状态：{statuses[detail.status] ?? detail.status}</p>
      {autonomyRecord(detail.data) && <p>调用来源：持续智能体自主任务</p>}
      {automaticDecisionAction(detail.data) && <p>调用来源：统一自动决策 · {automaticDecisionAction(detail.data)}</p>}
      {knowledgeReviewResult(detail.data) && <p>知识收录判断：{knowledgeReviewResult(detail.data)}</p>}
      <p>请求 ID：{detail.request_id ?? '—'} · 用户凭据摘要：{detail.user_certificate ?? '未记录'}</p>
      <p>来源：{detail.source} · 原始 ID：{detail.source_id}</p>
      {failureCode(detail.data) && <Alert type="error" message={`原调用失败：${failureCode(detail.data)}`} />}
      <h3>Token 用量</h3><CallTokenUsage usage={detail.usage} />
      {detail.type === 'agent' ? <><h3>执行轨迹</h3><AgentCallTrace record={detail} contextTitle="请求上下文" /></> : <>
        <h3>用户输入</h3><pre>{detail.content ?? '未记录'}</pre><h3>模型回复</h3><MarkdownRenderer content={detail.status === 'failed' ? displayModel(detail.replay_context || '没有回复正文。') : detail.replay_context || '没有回复正文。'} />
        <RecordJson key={`context-${detail.id}`} title="请求上下文" value={detail.request_context} empty="历史记录未保存请求上下文。" />
      </>}
      <RecordJson key={`data-${detail.id}`} title="响应数据" value={detail.data} empty="未记录" />
      {detail.type === 'agent' && detail.execution_id && <Button onClick={() => setSteps(detail)}>查看执行步骤与附件</Button>}
      {Boolean(detail.related_records?.length) && <section aria-label="原调用与失败记录">
        <h3>原调用与失败记录</h3>
        <p>各次调用独立保留输入、输出、错误与用量。失败说明生成成功不表示原任务成功。</p>
        {detail.related_records!.map(record => <article key={record.id}>
          <h4>{failureExplanation(record.data) ? '失败说明' : '关联原调用'} #{record.id}</h4>
          <p>状态：{statuses[record.status] ?? record.status} · 模型：{record.model ? displayModel(record.model) : '未调用模型'}</p>
          <p>请求 ID：{record.request_id ?? '—'}</p>
          {failureCode(record.data) && <Alert type="error" message={`失败原因：${failureCode(record.data)}`} />}
          <CallTokenUsage usage={record.usage} />
          {record.type === 'agent' ? <AgentCallTrace record={record} contextTitle="关联请求上下文" /> : <>
            <h4>输入</h4><pre>{record.content ?? '未记录'}</pre>
            <h4>输出</h4><MarkdownRenderer content={record.status === 'failed' ? displayModel(record.replay_context || '没有回复正文。') : record.replay_context || '没有回复正文。'} />
            <RecordJson title="关联请求上下文" value={record.request_context} empty="未记录" />
          </>}
          <RecordJson title="关联响应数据" value={record.data} empty="未记录" />
          {record.execution_id && record.type === 'agent' && <Button onClick={() => setSteps(record)}>查看关联执行步骤与附件</Button>}
        </article>)}
      </section>}
      </>}
    </DetailDialog>}
    {steps?.execution_id && <AgentRunDetail api={agent} id={steps.execution_id}
      recordSteps={[...(steps.model_steps ?? []), ...(steps.tool_steps ?? [])]}
      recordContext={steps.request_context} onClose={() => setSteps(undefined)} />}
  </div>;
}
