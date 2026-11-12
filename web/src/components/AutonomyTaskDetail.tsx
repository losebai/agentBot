import { Alert, Descriptions, Tag } from 'antd';
import type { ReactNode } from 'react';
import type { AutonomousTask } from '../autonomy-api';
import { MarkdownRenderer } from './MarkdownRenderer';

const statuses: Record<string, string> = { pending: '待执行', running: '执行中', retry: '等待重试', blocked: '策略等待', approval: '待审批', succeeded: '已完成', failed: '失败', cancelled: '已取消' };
const actions: Record<string, string> = { reflect: '自我反思', plan: '生成计划', recall: '长期检索', draft: '文字整理', consolidate: '记忆整理', review: '复盘', report: '汇报' };
const outcomes: Record<string, string> = { sleep: '本轮选择暂不行动，等待下次观察。', task_created: '已创建后续任务；创建不代表任务已经完成。', intent_disabled: '仅保留建议：宿主未开启意图发现，没有创建后续任务。', decision_denied: '行动决策未授权，没有创建后续任务。', awaiting_user: '已记录待确认问题，尚未向用户发送，也未创建后续任务。' };
const fieldNames: Record<string, string> = {
  reflection: '本轮结论', reason: '判断依据', focus: '关注事项', decision: '判断类型', intent: '建议目标',
  question: '待确认问题', uncertainties: '仍不确定', outcome: '执行结果', task_id: '后续任务编号',
  next_wake_at: '下次观察时间', observed_at: '观察时间', recent_events: '近期事件', recent_memory: '长期记忆',
  conversation: '近期对话', open_intents: '未完成事项', recent_results: '近期任务结果', goal: '任务目标',
  status: '任务状态', error_code: '错误代码', cursor: '已完成步骤', steps: '总步骤', evidence: '任务结果',
  source: '来源', occurred_at: '发生时间', text: '内容', summary: '摘要', tags: '标签', kind: '类别',
  id: '记录编号', role: '发言方', content: '内容', truncated: '内容已节选', created_at: '创建时间',
  approved: '审批状态', proposal_count: '提案数量', episode_id: '关联情节', intent_created: '已创建后续任务',
  step: '步骤', action: '动作', attempt: '尝试次数', code: '原因代码',
  document: '记录内容', result: '处理结果', fact: '事实提案', excerpt: '原文证据', revision: '版本',
  episode_retention_days: '情节保留天数', task_requested: '请求执行任务', task_discovered: '已发现任务',
  forgotten: '已遗忘', topic: '主题', key: '记忆主题', score: '机制评分', cases: '验收项目',
  passed: '通过', total: '总数', observations: '行为观察', metrics: '统计结果',
  memory_accuracy: '记忆准确率', suite_version: '评测版本', completion_rate: '任务完成率',
  task_statuses: '任务状态统计', events: '事件统计', open_tasks: '未完成任务',
  capabilities: '可用动作', recent_errors: '近期错误', experience: '学习经验', method: '方法',
  applicability: '适用条件', caution: '注意事项', evidence_excerpt: '来源摘录',
};

/** 将审计和扩展结果转换成带中文字段名的层级内容，不把内部JSON直接交给用户。 */
export function ReadableRecord({ value }: { value: unknown }) {
  /** 保留真实值与层级，空值明确说明，不根据缺失字段推算成功。 */
  function renderValue(item: unknown, key = '内容'): ReactNode {
    if (item === null || item === undefined || item === '') return <span>无</span>;
    if (typeof item === 'boolean') return <span>{item ? '是' : '否'}</span>;
    if (typeof item === 'string' || typeof item === 'number') {
      if (key.endsWith('_at')) return <span>{time(String(item))}</span>;
      if (key === 'status') return <span>{statuses[String(item)] || String(item)}</span>;
      if (key === 'decision') return <span>{{ sleep: '暂不行动', create_task: '建议创建任务', ask_user: '等待用户确认' }[String(item)] || String(item)}</span>;
      return <span>{String(item)}</span>;
    }
    if (Array.isArray(item)) return item.length
      ? <ul>{item.map((entry, index) => <li key={index}>{renderValue(entry, key)}</li>)}</ul>
      : <span>无</span>;
    return <Descriptions size="small" column={1} items={Object.entries(item as Record<string, unknown>).map(
      ([field, child]) => ({ key: field, label: fieldNames[field] || '其他内容', children: renderValue(child, field) }),
    )} />;
  }
  return <div className="autonomy-readable-record">{renderValue(value)}</div>;
}

/** 时间显式标注北京时间，缺失时不推算旧记录的执行时间。 */
function time(value?: string | null) {
  return value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '未记录';
}

/** 统一展示安全的持久结果，汇报入队与实际送达始终分开。 */
export function AutonomyResult({ value }: { value: unknown }) {
  if (typeof value === 'string') return <MarkdownRenderer content={value} />;
  if (value === null || value === undefined) return <span>步骤已完成，未记录文字结果</span>;
  if (typeof value === 'object') {
    const result = value as Record<string, unknown>;
    if (result.suppressed) return <Tag>重复汇报已抑制</Tag>;
    if (typeof result.text === 'string') return <>
      {'queued' in result && <Tag color={result.delivery === 'delivered' ? 'green' : 'default'}>{result.delivery === 'delivered' ? '已投递' : result.queued ? '待投递' : '本地汇报'}</Tag>}
      <MarkdownRenderer content={result.text} />
    </>;
    if (typeof result.summary === 'string') return <MarkdownRenderer content={result.summary} />;
    if (Array.isArray(result.records)) return result.records.length ? <ul className="autonomy-recalled">
      {result.records.map((record, index) => <li key={index}>{String((record as Record<string, unknown>).content || '')}</li>)}
    </ul> : <span>未检索到记忆</span>;
    if (typeof result.open_tasks === 'number') return <p>未完成任务：{result.open_tasks} · 已完成任务：{String(result.completed_tasks ?? 0)}</p>;
  }
  return <ReadableRecord value={value} />;
}

/** 将模型结论、宿主执行回执和本轮输入分开，旧记录缺失的证据不作补写。 */
export function AutonomyReflection({ task, value }: { task: AutonomousTask; value?: unknown }) {
  const reflection = value && typeof value === 'object' ? value as Record<string, unknown> : null;
  const context = task.reflection_context;
  const setup = task.reflection_setup;
  const result = task.reflection_result;
  return <div className="autonomy-reflection-report">
    <section><h3>本轮结论</h3>{typeof reflection?.reflection === 'string'
      ? <MarkdownRenderer content={reflection.reflection} />
      : <p>{task.status === 'succeeded' ? '本轮未保存可读结论。' : '本轮尚未形成结论。'}</p>}
      {typeof reflection?.focus === 'string' && reflection.focus && <p>关注事项：{reflection.focus}</p>}
      {typeof reflection?.reason === 'string' && reflection.reason && <><h4>判断依据</h4><MarkdownRenderer content={reflection.reason} /></>}
    </section>
    <section><h3>实际结果</h3><p>{result ? outcomes[result.outcome] : reflection
      ? '历史记录未保存执行回执，无法确认是否创建了后续任务。'
      : '尚无反思执行结果；请查看任务状态和错误。'}</p>
      {result?.task_id && <p>后续任务编号：<code>{result.task_id}</code></p>}
    </section>
    <section><h3>下一步</h3><p>{reflection?.decision === 'create_task'
      ? `建议目标：${String(reflection.intent || '未记录')}`
      : reflection?.decision === 'ask_user' ? `待用户确认：${String(reflection.question || '未记录具体问题')}`
        : reflection ? '暂不启动新任务，等待新事件或补充资料。'
          : task.status === 'failed' ? '先处理错误，再决定是否重新发起反思。'
            : task.status === 'cancelled' ? '本轮已取消，不会继续执行。' : '等待本轮反思完成。'}</p>
      {result?.next_wake_at && <p>下次观察（北京时间）：{time(result.next_wake_at)}</p>}
      {Array.isArray(reflection?.uncertainties) && reflection.uncertainties.length > 0 && <><h4>仍不确定</h4><ul>{reflection.uncertainties.map((item, index) => <li key={index}>{String(item)}</li>)}</ul></>}
    </section>
    <section aria-label="本轮上下文"><h3>本轮上下文（观察依据）</h3>
      <h4>身份与角色</h4>{setup ? <>
        <Descriptions size="small" column={1} items={([
          ['name', '身份名称'], ['role', '职责'], ['style', '表达风格'],
          ['relationships', '关系设定'], ['boundaries', '行为边界'],
        ] as const).map(([key, label]) => ({ key, label, children: setup.identity[key] || '未设置' }))} />
        {setup.agent_role && <><h4>绑定角色</h4><p>{setup.agent_role}</p></>}
        {setup.agent_personality && <><h4>绑定人格</h4><p>{setup.agent_personality}</p></>}
        <h4>已保存的表达习惯</h4><p>{setup.habits || '本轮未带入表达习惯。'}</p>
      </> : <p>此历史记录未保存当时的角色与习惯，不使用当前设定补填。</p>}
      {!context ? <p>此历史记录未保存本轮上下文，不能还原当时看过的资料。</p> : <>
      <p>观察时间（北京时间）：{time(context.observed_at)}。以下为本轮实际输入的有界快照，不代表全部历史。</p>
      <h4>上轮状态</h4>{context.state ? <Descriptions size="small" column={1} items={[
        { key: 'reflection', label: '上轮判断', children: context.state.latest_reflection || '尚无记录' },
        { key: 'focus', label: '此前关注', children: context.state.reflection_focus || '尚无记录' },
        { key: 'intent', label: '此前意图', children: context.state.next_intent || '尚无记录' },
        { key: 'errors', label: '近期错误', children: context.state.recent_errors.length ? context.state.recent_errors.join('；') : '无' },
      ]} /> : <p>此记录未保存上轮状态。</p>}
      <h4>近期事件（{context.recent_events?.length || 0}）</h4>
      {context.recent_events?.length ? context.recent_events.map(event => <article key={event.id}><small>{event.source === 'self_report' ? '本人发言' : '第三方资料'} · {time(event.occurred_at)} · {event.id}</small><p>{event.text}{event.truncated ? '（仅输入节选）' : ''}</p></article>) : <p>本轮未读取近期事件。</p>}
      <h4>长期记忆（{context.recent_memory?.length || 0}）</h4>
      {context.recent_memory?.length ? context.recent_memory.map(memory => <article key={memory.id}><small>记忆 #{memory.id} · {memory.topic || memory.kind}</small><p>{memory.content}</p></article>) : <p>本轮未读取有效长期记忆。</p>}
      <h4>近期对话（{context.conversation?.length || 0} 条）</h4>
      {context.conversation?.length ? context.conversation.map((message, index) => <p key={index}>{message.role === 'user' ? '用户' : '智能体'}：{message.content}</p>) : <p>本轮未读取近期对话。</p>}
      <h4>未完成事项（{context.open_intents?.length || 0}）</h4>
      {context.open_intents?.length ? context.open_intents.map(intent => <article key={intent.id}><p>{intent.goal} · {statuses[intent.status] || intent.status} · {intent.cursor}/{intent.steps} 步</p>{intent.error_code && <p>受阻原因：{intent.error_code}</p>}<small>{intent.id}</small></article>) : <p>本轮没有读到其他未完成事项。</p>}
      <h4>近期任务结果（{context.recent_results?.length || 0}）</h4>
      {context.recent_results?.length ? context.recent_results.map(item => <article key={item.task_id}><p>{item.goal} · {statuses[item.status] || item.status}</p><p>{item.evidence}</p><small>{item.task_id} · 任务输出或错误，不代表独立验证</small></article>) : <p>本轮未读取已结束任务的结果。</p>}
      <h4>经验学习来源（{context.experience_sources?.length || 0}）</h4>
      {context.experience_sources?.length ? context.experience_sources.map(item => <article key={item.task_id}>
        <p>{item.goal} · {statuses[item.status] || item.status}</p><p>{item.evidence}</p>
        <ol>{item.attempted_steps.map((step, index) => <li key={index}>{actions[step.action]}{step.text ? `：${step.text}` : ''}</li>)}</ol>
        <small>用于本轮分析的任务证据，不代表已经学成或验证有效。</small>
      </article>) : <p>本轮未带入经验学习来源。</p>}
    </>}</section>
  </div>;
}

/** 任务详情以目标、状态和逐步结果为主，避免把内部数据结构暴露给用户。 */
export function AutonomyTaskDetail({ task }: { task: AutonomousTask }) {
  return <div className="autonomy-task-detail">
    <Descriptions bordered size="small" column={1} items={[
      { key: 'goal', label: '任务目标', children: task.goal },
      { key: 'status', label: '任务状态', children: statuses[task.status] || task.status },
      { key: 'created', label: '创建时间（北京时间）', children: time(task.created_at) },
      { key: 'completed', label: '完成时间（北京时间）', children: time(task.completed_at) },
    ]} />
    {task.error_code && <Alert showIcon type={task.status === 'failed' ? 'error' : 'warning'} message={task.error_code} />}
    {task.steps.map((step, index) => <section key={index}>
      <h3>步骤 {index + 1} · {actions[step.action]}</h3>
      {step.text && <p>{step.text}</p>}
      {step.action === 'reflect' ? <AutonomyReflection task={task} value={task.outputs[index]} />
        : index < task.outputs.length ? <AutonomyResult value={task.outputs[index]} />
          : <p>{index === task.cursor ? statuses[task.status] || task.status : '尚未执行'}</p>}
    </section>)}
  </div>;
}
