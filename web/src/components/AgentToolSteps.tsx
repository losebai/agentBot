import { theme } from 'antd';
import type { CSSProperties, ReactNode } from 'react';
import type { RunStep } from '../agent-types';
import { MarkdownRenderer } from './MarkdownRenderer';

const statusNames = { started: '执行中', completed: '已完成', failed: '失败', unknown: '结果未知' };
const nodeNames = { model: '模型', tool: '工具', system: '系统', user: '用户', assistant: '助手', other: null };

type TraceNodeKind = keyof typeof nodeNames;
type TraceStep = { step: RunStep; tool: boolean };

/** 依归档序号还原节点顺序；合并工具开始与返回时，节点保留在发起调用的位置。 */
function agentRounds(steps: RunStep[]) {
  const rounds = new Map<number, { nodes: TraceStep[]; calls: Map<string, TraceStep> }>();
  for (const step of [...steps].sort((left, right) => left.sequence - right.sequence)) {
    let round = rounds.get(step.turn);
    if (!round) {
      round = { nodes: [], calls: new Map() };
      rounds.set(step.turn, round);
    }
    const tool = Boolean(step.tool) || step.kind === 'tool_start' || step.kind === 'tool_result';
    const previous = tool && step.call_id ? round.calls.get(step.call_id) : undefined;
    if (previous) {
      previous.step = {
        ...step, sequence: previous.step.sequence, tool: step.tool ?? previous.step.tool,
        arguments: step.arguments ?? previous.step.arguments, result: step.result ?? previous.step.result,
      };
    } else {
      const node = { step, tool };
      round.nodes.push(node);
      if (tool && step.call_id) round.calls.set(step.call_id, node);
    }
  }
  return [...rounds.entries()];
}

/** JSON 工具正文可展开阅读；普通正文保持原文，不执行 HTML 或 Markdown。 */
function readable(value: unknown): string {
  if (typeof value === 'string') {
    try { return JSON.stringify(JSON.parse(value), null, 2); }
    catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
      return value;
    }
  }
  return JSON.stringify(value, null, 2);
}

/** 只读取服务端已脱敏的错误说明，历史记录缺失字段时继续展示原始返回。 */
function validationIssues(call: RunStep): {field: string; rule: string; message: string}[] {
  const value = call.result?.validation_errors;
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is {field: string; rule: string; message: string} =>
    item !== null && typeof item === 'object' && !Array.isArray(item)
    && typeof item.field === 'string' && typeof item.rule === 'string' && typeof item.message === 'string');
}

/** 摘要只取短片段，避免长工具响应撑宽轨迹行。 */
function tracePreview(text: string): string {
  return text.length > 160 ? `${text.slice(0, 160)}…` : text;
}

/** 无正文的节点仅展示记录状态；有正文的节点用同一行展开详情。 */
function TraceNode({ kind, title, preview, meta, initiallyOpen, children }: {
  kind: TraceNodeKind; title?: string; preview?: string; meta?: string;
  initiallyOpen?: boolean; children?: ReactNode;
}) {
  const role = nodeNames[kind];
  const header = <>{role && <span className="agent-trace-role">{role}</span>}{title && <strong>{title}</strong>}
    {preview && <span className="agent-trace-preview">{tracePreview(preview)}</span>}
    {meta && <span className="agent-trace-node-meta">{meta}</span>}
  </>;
  return <li className={`agent-trace-node agent-trace-node-${kind}`}>
    {children ? <details open={initiallyOpen}>
      <summary className="agent-trace-row">{header}</summary>
      <div className="agent-trace-body">{children}</div>
    </details> : <div className="agent-trace-row">{header}</div>}
  </li>;
}

/** 工具节点把调用 ID、入参、返回值、状态和耗时放在同一条轨迹中。 */
function ToolTraceNode({call}: {call: RunStep}) {
  const validation = call.result?.phase === 'validation';
  const status = validation
    ? call.summary === 'AGENT_TOOL_ARGUMENTS_INVALID' ? '参数校验失败' : '同批取消'
    : statusNames[call.status];
  const meta = [status, call.duration_ms != null ? `${call.duration_ms} ms` : null].filter(Boolean).join(' · ');
  const content = call.result?.content;
  const preview = `${tracePreview(call.arguments == null ? '未保存入参' : JSON.stringify(call.arguments))} → ${
    typeof content === 'string' ? content : call.result == null ? '未记录返回值' : JSON.stringify(call.result)}`;
  return <TraceNode kind="tool" title={call.tool ?? '未记录工具名'} preview={preview} meta={meta}>
    <p className="agent-trace-call-id">调用 ID：{call.call_id ?? '未记录'}</p>
    {call.summary && <p className="agent-trace-summary">{call.summary}</p>}
    {validation && <div className="agent-trace-validation">
      <strong>工具未执行</strong>
      {validationIssues(call).map((issue, index) => <p key={index}>{issue.field} · {issue.rule}：{issue.message}</p>)}
    </div>}
    <div className="agent-trace-tool-payload">
      <div>
        <strong>入参</strong>
        <pre>{call.arguments == null ? '未保存入参' : readable(call.arguments)}</pre>
      </div>
      <div>
        <strong>返回值</strong>
        {call.result == null ? <p>未记录返回值</p> : <>
          {Object.hasOwn(call.result, 'content') && <pre>{readable(call.result.content)}</pre>}
          <pre>{readable(Object.fromEntries(Object.entries(call.result).filter(([key]) => key !== 'content')))}</pre>
        </>}
      </div>
    </div>
  </TraceNode>;
}

/** 按原始消息角色显示历史请求；当前输入提示词单独展示，避免在轨迹中重复。 */
function inputNodes(prompt: string | null | undefined, requestContext: unknown) {
  const messages = (requestContext as { messages?: unknown } | null | undefined)?.messages;
  const snapshot = Array.isArray(messages) ? messages : [];
  return <>
    {snapshot.map((message, index) => {
      const content = message?.content;
      if (message?.role === 'system') {
        const saved = typeof content === 'string' && content.length > 0;
        return <TraceNode key={index} kind="system" title="系统提示词" meta={saved ? undefined : '未保存正文'}>
          {saved && <pre>{content}</pre>}
        </TraceNode>;
      }
      if (typeof content !== 'string' || !content) return null;
      const currentPrompt = message.role === 'user' && content === prompt
        && snapshot.slice(index + 1).every(item => item?.role !== 'user' || item.content !== prompt);
      if (currentPrompt) return null;
      const kind = message.role === 'user' ? 'user' : message.role === 'assistant' ? 'assistant' : 'other';
      const title = kind === 'other' ? '请求消息' : undefined;
      return <TraceNode key={index} kind={kind} title={title} preview={content}>
        <pre>{content}</pre>
      </TraceNode>;
    })}
  </>;
}

/** 仅显示模型已经归档的可读思考与说明，不从工具参数推断思考。 */
function StepTraceNode({ step, tool }: TraceStep) {
  if (tool) return <ToolTraceNode call={step} />;
  if (step.kind === 'model_start') return <TraceNode kind="model" title="调用模型" />;
  if (step.kind === 'model_end') {
    const { thinking, content } = step.result ?? {};
    return <TraceNode kind="model" title="模型输出" preview={typeof content === 'string' ? content : undefined}>
      <strong>思考过程</strong>
      {typeof thinking === 'string' && thinking ? <pre>{thinking}</pre> : <p>本轮未记录可读的思考过程。</p>}
      {typeof content === 'string' && content && <><strong>工具调用前的模型说明</strong><pre>{content}</pre></>}
    </TraceNode>;
  }
  const system = step.kind === 'warning' || step.kind === 'error';
  return <TraceNode kind={system ? 'system' : 'other'}
    title={step.kind === 'warning' ? '警告' : step.kind === 'error' ? '错误' : step.kind}
    preview={step.summary}>
    {step.summary && <pre>{step.summary}</pre>}
  </TraceNode>;
}

/** 两个历史详情入口复用只读轨迹视图，当前输入独立展示，总轨迹默认收起。 */
export function AgentToolSteps({ steps, prompt, requestContext, response }: {
  steps: RunStep[]; prompt?: string | null; requestContext?: unknown; response?: string | null;
}) {
  const { token } = theme.useToken();
  // 用当前主题生成的色阶区分角色，弹窗中的文字、底色和分隔线也随主题更新。
  const colors = {
    '--trace-user': token.blue8, '--trace-user-bg': token.blue1,
    '--trace-assistant': token.cyan8, '--trace-assistant-bg': token.cyan1,
    '--trace-model': token.purple8, '--trace-model-bg': token.purple1,
    '--trace-tool': token.orange8, '--trace-tool-bg': token.orange1,
    '--trace-text': token.colorText, '--trace-secondary': token.colorTextSecondary,
    '--trace-surface': token.colorBgElevated, '--trace-border': token.colorBorderSecondary,
    '--trace-fill': token.colorFillTertiary,
    '--trace-primary': token.colorPrimary, '--trace-primary-bg': token.colorPrimaryBg,
    '--trace-error': token.red8, '--trace-error-bg': token.colorErrorBg,
    '--trace-error-border': token.colorErrorBorder,
  } as CSSProperties;
  const rounds = agentRounds(steps);
  return <section aria-label="按轮执行详情" style={colors}>
    <div className="agent-current-input">
      <strong>当前输入提示词</strong>
      <pre>{prompt == null ? '未记录' : prompt}</pre>
    </div>
    <details className="agent-trace-root">
      <summary className="agent-trace-root-summary">
        <strong>执行轨迹</strong>
      </summary>
      <ol className="agent-trace">
        {inputNodes(prompt, requestContext)}
        {rounds.map(([turn, { nodes }]) => {
          const calls = nodes.filter(node => node.tool).length;
          const thinking = nodes.some(({ step }) => step.kind === 'model_end' && Boolean(step.result?.thinking));
          const title = turn === 0 ? '执行准备' : `第 ${turn} 轮`;
          return <li key={turn} className="agent-trace-round">
            <details>
              <summary className="agent-trace-row">
                <strong>{title}</strong>
                <span className="agent-trace-preview">{calls ? `${calls} 个工具调用` : '无工具调用'}
                  {turn > 0 && (thinking ? ' · 已保存思考过程' : ' · 未记录可读的思考过程')}</span>
              </summary>
              <ol className="agent-trace-lane" aria-label={`${title}轨迹`}>
                {nodes.map(node => <StepTraceNode key={node.step.sequence} {...node} />)}
              </ol>
            </details>
          </li>;
        })}
        {response && <TraceNode kind="model" title="最终回复" initiallyOpen><MarkdownRenderer content={response} /></TraceNode>}
      </ol>
      {!rounds.length && <p>没有保存的执行轮次。</p>}
    </details>
  </section>;
}
