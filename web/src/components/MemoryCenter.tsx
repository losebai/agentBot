import { QuestionCircleOutlined } from '@ant-design/icons';
import { Alert, Button, Card, Descriptions, Tag, Timeline, Tooltip } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { errorMessage } from '../api';
import type { CatalogPage } from '../ai-types';
import { KnowledgeApi } from '../knowledge-api';
import type { BufferStatistics, BufferTopic, BufferTopicDetail, KnowledgeEntry } from '../knowledge-types';
import { CallRecords } from '../pages/CallRecords';
import type { MemoryStatistics } from '../types';
import { DetailDialog } from './DetailDialog';
import { EvolutionLearning } from './EvolutionLearning';
import { KnowledgeEntries } from './KnowledgeEntries';
import { MaterialLibrary } from './MaterialLibrary';
import { MemoryDetail } from './MemoryDetail';
import { RecordPagination } from './RecordPagination';
import { TaggedMemories } from './TaggedMemories';

const reviewLabels = {pending: '等待审核', reviewing: '审核中', accepted: '当前条目不可访问', rejected: '未通过审核', failed: '审核失败'};

/** 数据库返回 UTC 时间，页面保留原值并标出时区。 */
function utcTime(value: string) { return `${value.replace('T', ' ')} UTC`; }

const memoryTabs = [
  {id: 'overview', label: '基础概况'},
  {id: 'memory', label: '长期记忆'},
  {id: 'topic', label: 'QQ 临时记忆'},
  {id: 'logs', label: '记忆决策与日志'},
  {id: 'knowledge', label: '知识条目'},
  {id: 'learning', label: '知识学习记录'},
  {id: 'material', label: '素材库'},
] as const;

/** 记忆与知识共用入口；切换栏目时卸载旧列表，取消读取并关闭详情。 */
export function MemoryCenter({token}: {token: string}) {
  const [tab, setTab] = useState<(typeof memoryTabs)[number]['id']>('overview');
  return <div className="page-content">
    <div className="mode-tabs memory-center-tabs" role="tablist" aria-label="记忆中心栏目" onKeyDown={event => {
      // 栏目组只占一个 Tab 焦点，方向键在栏目之间移动并切换内容。
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      const index = memoryTabs.findIndex(({id}) => id === tab);
      const next = (index + (event.key === 'ArrowLeft' ? -1 : 1) + memoryTabs.length) % memoryTabs.length;
      event.currentTarget.querySelectorAll('button')[next].focus();
      setTab(memoryTabs[next].id);
    }}>
      {memoryTabs.map(({id, label}) => <button key={id} type="button" role="tab" id={`memory-tab-${id}`}
        tabIndex={tab === id ? 0 : -1} aria-selected={tab === id} aria-controls="memory-center-panel"
        onClick={() => setTab(id)}>{label}</button>)}
    </div>
    <div role="tabpanel" id="memory-center-panel" aria-labelledby={`memory-tab-${tab}`}>
      {tab === 'overview' && <MemoryOverview token={token} />}
      {tab === 'memory' && <TaggedMemories token={token} />}
      {tab === 'topic' && <BufferTopics token={token} />}
      {tab === 'logs' && <CallRecords token={token} category="memory" />}
      {tab === 'knowledge' && <KnowledgeEntries token={token} />}
      {tab === 'learning' && <EvolutionLearning token={token} />}
      {tab === 'material' && <MaterialLibrary token={token} />}
    </div>
  </div>;
}

/** 正文只展示真实存量；规则通过问号悬浮或键盘聚焦查看。 */
function MemoryFunnelSummary({buffer}: {buffer?: BufferStatistics}) {
  const rules = <ol>
    <li>
      <strong>划分话题：</strong>启用后，自动决策模型逐条参考真人原话和同一范围内最新创建的最多 30 个有效话题标题，
      不读取话题内的历史原话。群聊中不同发言者的话题分开。
    </li>
    <li>
      <strong>短期缓冲：</strong>同一件事追加到已有话题；有明确主题但没匹配则新建。
      实时信息单独保留 2 小时；无关或缺少上下文的内容不保存。话题 24 小时未更新到期，最长保留 72 小时。
    </li>
    <li>
      <strong>审核归档：</strong>达标只是取得资格。个人记忆审核通过后直接转入长期记忆，新条目有效 7 天。
      符合条件的群聊话题可送审为共享知识；送审不等于收录。
    </li>
  </ol>;
  return <section aria-labelledby="memory-funnel-summary">
    <Card size="small" title={<span id="memory-funnel-summary">记忆漏斗概要</span>}
      extra={<Tooltip title={rules} trigger={['hover', 'focus']}>
        <Button type="text" icon={<QuestionCircleOutlined />} aria-label="记忆漏斗规则" />
      </Tooltip>}>
      <Descriptions size="small" layout="vertical" column={{xs: 1, sm: 2, lg: 4}} items={[
        {key: 'topics', label: '有效话题', children: buffer?.topic_count.toLocaleString('zh-CN') ?? '—'},
        {key: 'pending', label: '未达标话题', children: buffer
          ? (buffer.topic_count - buffer.eligible_topic_count).toLocaleString('zh-CN') : '—'},
        {key: 'eligible', label: '已达标话题（不等于已归档）', children: buffer?.eligible_topic_count.toLocaleString('zh-CN') ?? '—'},
        {key: 'realtime', label: '有效实时内容', children: buffer?.realtime_count.toLocaleString('zh-CN') ?? '—'},
      ]} />
    </Card>
  </section>;
}

/** 存量取当前值，召回取北京时间今日；两个接口的错误分别展示。 */
function MemoryOverview({token}: {token: string}) {
  const api = useMemo(() => new KnowledgeApi(token), [token]);
  const [result, setResult] = useState<{
    memory?: MemoryStatistics; buffer?: BufferStatistics; memoryError?: string; bufferError?: string;
  }>();
  useEffect(() => {
    const controller = new AbortController();
    setResult(undefined);
    void Promise.allSettled([api.status(controller.signal), api.bufferStatistics(controller.signal)])
      .then(([status, buffer]) => {
        if (controller.signal.aborted) return;
        const memory = status.status === 'fulfilled' ? status.value.memory_statistics : undefined;
        setResult({
          memory: memory ?? undefined,
          buffer: buffer.status === 'fulfilled' ? buffer.value : undefined,
          memoryError: status.status === 'rejected' ? `记忆统计读取失败：${errorMessage(status.reason)}`
            : status.value.memory_statistics_error ? `记忆统计不可用（${status.value.memory_statistics_error}）。`
            : !memory ? '状态接口未返回记忆统计。' : undefined,
          bufferError: buffer.status === 'rejected' ? `记忆漏斗统计读取失败：${errorMessage(buffer.reason)}` : undefined,
        });
      });
    return () => controller.abort();
  }, [api]);

  const memory = result?.memory;
  return <>
    {!result && <p role="status">正在读取记忆概况…</p>}
    {result?.memoryError && <Alert type="error" showIcon message={result.memoryError} className="notice" />}
    <div className="metrics-grid" aria-label="记忆指标">
      <div className="metric"><span>有效长期记忆</span><strong>{memory?.memory_count.toLocaleString('zh-CN') ?? '—'}</strong>
        <p>当前有效的标签记忆条数</p></div>
      <div className="metric"><span>今日召回次数</span><strong>{memory?.recall_count.toLocaleString('zh-CN') ?? '—'}</strong>
        <p>北京时间今日已完成的长期标签记忆召回</p></div>
      <div className="metric"><span>今日召回命中次数</span><strong>{memory?.recall_hit_count.toLocaleString('zh-CN') ?? '—'}</strong>
        <p>{memory ? `未命中 ${(memory.recall_count - memory.recall_hit_count).toLocaleString('zh-CN')} 次` : '无可用统计'}</p></div>
      <div className="metric"><span>今日召回命中率</span>
        <strong>{memory?.recall_rate == null ? '—' : `${(memory.recall_rate * 100).toFixed(1)}%`}</strong>
        <p>{!memory ? '无可用统计' : memory.recall_rate == null ? '今日暂无召回记录'
          : '至少命中一条记忆的次数 ÷ 已完成召回次数'}</p></div>
    </div>
    {result?.bufferError && <Alert type="error" showIcon message={result.bufferError} className="notice" />}
    <MemoryFunnelSummary buffer={result?.buffer} />
  </>;
}

/** 只分页加载话题元数据，点击时才读取原话及归档结果。 */
function BufferTopics({token}: {token: string}) {
  const api = useMemo(() => new KnowledgeApi(token), [token]);
  const [page, setPage] = useState(1), [size, setSize] = useState(10);
  const [result, setResult] = useState<CatalogPage<BufferTopic>>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [id, setId] = useState<number>();
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    void api.bufferTopics(page, size, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setResult(value);
    }).catch(failure => {
      if (!controller.signal.aborted) { setResult(undefined); setError(errorMessage(failure)); }
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, page, size]);

  return <section aria-label="有效的 QQ 临时记忆">
    <p>仅显示未到期、尚未转入长期记忆的话题。晋级审核通过后，新增长期记忆有效 7 天。</p>
    {error && <Alert type="error" showIcon message={error} />}
    {loading ? <p role="status">正在读取话题…</p> : result && <>
      <div className="panel table-wrap"><table className="data-table">
        <thead><tr><th>话题</th><th>晋级资格</th><th>创建时间</th><th>到期时间</th><th>操作</th></tr></thead>
        <tbody>{result.items.map(topic => <tr key={topic.id}>
          <td>{topic.title}</td><td><Tag>{topic.promoted_at ? '已达标' : '未达标'}</Tag></td>
          <td>{utcTime(topic.created_at)}</td><td>{utcTime(topic.expires_at)}</td>
          <td><Button aria-label={`查看话题 ${topic.title}`} onClick={() => setId(topic.id)}>查看</Button></td>
        </tr>)}</tbody>
      </table>{!result.items.length && <p className="empty-list">暂无有效的 QQ 临时记忆。</p>}</div>
      <RecordPagination current={page} pageSize={size} total={result.total} loading={loading}
        hasNext={page * size < result.total} onChange={(number, limit) => { setPage(number); setSize(limit); }} />
    </>}
    {id !== undefined && <BufferDetail key={id} api={api} id={id} onClose={() => setId(undefined)} />}
  </section>;
}

/** 跳转只使用可核实的目标 ID，详情沿用各自的访问权限。 */
function BufferDetail({api, id, onClose}: {api: KnowledgeApi; id: number; onClose: () => void}) {
  const [detail, setDetail] = useState<BufferTopicDetail>();
  const [error, setError] = useState('');
  const [target, setTarget] = useState<{kind: 'memory' | 'knowledge'; id: number}>();
  useEffect(() => {
    const controller = new AbortController();
    void api.bufferTopic(id, controller.signal).then(value => {
      if (!controller.signal.aborted) setDetail(value);
    }).catch(failure => { if (!controller.signal.aborted) setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [api, id]);

  // 同时只打开一个弹窗，关闭归档详情后返回已加载的话题。
  if (target?.kind === 'memory') return <MemoryDetail api={api} id={target.id} readOnly
    onChanged={() => undefined} onClose={() => setTarget(undefined)} />;
  if (target?.kind === 'knowledge') return <ArchivedKnowledge api={api} id={target.id}
    onClose={() => setTarget(undefined)} />;
  const knowledgeId = detail?.knowledge_id;
  return <DetailDialog title={`话题详情 #${id}`} loading={!detail && !error} error={error} onClose={onClose}>
      {detail && <>
        <h3>{detail.topic.title}</h3>
        <p>到期时间：{utcTime(detail.topic.expires_at)}</p>
        <p>晋级资格：{detail.topic.promoted_at ? `已达标 · ${utcTime(detail.topic.promoted_at)}` : '未达标'}</p>
        <h4>归档去向</h4>
        {detail.memory_ids.length ? <p>{detail.memory_ids.map(memoryId => <Button key={memoryId}
          onClick={() => setTarget({kind: 'memory', id: memoryId})}>长期记忆 #{memoryId}</Button>)}</p>
          : <p>长期记忆：没有可核实的收录记录</p>}
        {knowledgeId != null ? <p><Button onClick={() => setTarget({kind: 'knowledge', id: knowledgeId})}>
          知识条目 #{knowledgeId}</Button></p>
          : <p>知识库：{detail.knowledge_status === null ? '没有审核记录' : reviewLabels[detail.knowledge_status]}</p>}
        <h4>来源消息（显示 {detail.messages.length} / {detail.message_total} 条，最近在前）</h4>
        <Timeline items={detail.messages.map(message => ({key: message.source_event_id, children: <>
          <p>{utcTime(message.observed_at)} · {message.source_event_id}</p>
          <pre>{message.content}</pre>
        </>}))} />
      </>}
  </DetailDialog>;
}

/** 通过现有知识端点读取正文，删除后仍由原端点拒绝访问。 */
function ArchivedKnowledge({api, id, onClose}: {api: KnowledgeApi; id: number; onClose: () => void}) {
  const [entry, setEntry] = useState<KnowledgeEntry>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void api.getKnowledge(id, controller.signal).then(value => {
      if (!controller.signal.aborted) setEntry(value);
    }).catch(failure => { if (!controller.signal.aborted) setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [api, id]);
  return <DetailDialog title={`知识详情 #${id}`} loading={!entry && !error} error={error} onClose={onClose}>
    {entry && <><h3>{entry.title}</h3><p>{entry.tags.map(tag => <Tag key={tag}>{tag}</Tag>)}</p><pre>{entry.content}</pre></>}
  </DetailDialog>;
}
