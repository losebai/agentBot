import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { expect, it, vi } from 'vitest';
import { AgentApi } from '../agent-api';
import { AgentRunDetail } from '../components/AgentRunDetail';
import { CallRecords } from './CallRecords';
import { MediaRuns } from './MediaRuns';

const record = {
  id: 1, execution_id: 'a'.repeat(32), type: 'agent', session_Id: 'session', session_id: 'session',
  status: 'completed', model: 'model', duration: 20, duration_ms: 20,
  create_time: '2026-10-13T00:00:00', created_at: '2026-10-13T00:00:00', output_type: 'IMAGE',
  source: 'python', source_id: '1', request_context: null, data: null,
  content: '保存的正文', replay_context: '保存的回复', prompt: '用户输入', attachments: [],
};

it.each([
  ['调用详情 #1', CallRecords], ['媒体执行详情', MediaRuns],
] as const)('%s 加载时可关闭，取消请求且迟到结果不会重开弹窗', async (title, Page) => {
  let resolve!: (response: Response) => void;
  let signal: AbortSignal | undefined;
  vi.stubGlobal('fetch', vi.fn(async (url, init) => {
    if (String(url).includes('/count?')) return Response.json({ total: 1 });
    if (String(url).includes('?')) return Response.json({ items: [record], next_cursor: null });
    signal = init.signal;
    return new Promise<Response>(done => { resolve = done; });
  }));
  render(<Page token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const dialog = await screen.findByRole('dialog', { name: title });
  await waitFor(() => expect(within(dialog).getByRole('status', { name: '正在加载详情' })).toBeVisible());
  fireEvent.click(within(dialog).getByRole('button', { name: '关闭详情' }));
  expect(signal?.aborted).toBe(true);
  await act(async () => resolve(Response.json(record)));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.queryByText('保存的正文')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '查看详情' })).toBeVisible();
});

it.each([
  ['调用详情 #1', CallRecords], ['媒体执行详情', MediaRuns],
] as const)('%s 的读取错误显示在弹窗内，关闭后可重新查看', async (title, Page) => {
  let failed = true;
  vi.stubGlobal('fetch', vi.fn(async url => String(url).includes('/count?')
    ? Response.json({ total: 1 }) : String(url).includes('?') ? Response.json({ items: [record], next_cursor: null })
    : failed ? Response.json({ message: '记录读取失败' }, { status: 503 }) : Response.json(record)));
  render(<Page token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const dialog = await screen.findByRole('dialog', { name: title });
  await waitFor(() => expect(within(dialog).getByText('记录读取失败')).toBeVisible());
  fireEvent.click(within(dialog).getByRole('button', { name: '关闭详情' }));
  failed = false;
  fireEvent.click(screen.getByRole('button', { name: '查看详情' }));
  const reopened = await screen.findByRole('dialog', { name: title });
  if (Page === CallRecords) {
    await waitFor(() => expect(within(reopened).getByText('保存的正文', {selector: 'pre'})).toBeVisible());
  } else {
    await waitFor(() => expect(within(reopened).getByText('保存的正文')).toBeVisible());
  }
  expect(screen.queryByText('记录读取失败')).not.toBeInTheDocument();
});

it('调用详情的附件弹窗不重复执行轨迹，关闭后保留输入与输出', async () => {
  const fetcher = vi.fn(async url => {
    if (String(url).includes('/count?')) return Response.json({ total: 1 });
    if (String(url).includes('/steps')) throw new Error('附件弹窗不应请求执行步骤');
    return Response.json(String(url).includes('?') ? { items: [record], next_cursor: null } : record);
  });
  vi.stubGlobal('fetch', fetcher);
  render(<CallRecords token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const trigger = await screen.findByRole('button', { name: '查看附件' });
  trigger.focus();
  fireEvent.click(trigger);
  const attachments = (await screen.findByText('Agent 附件')).closest('[role="dialog"]') as HTMLElement;
  await waitFor(() => expect(within(attachments).getByText('没有保存的附件。')).toBeVisible());
  expect(within(attachments).queryByText('执行轨迹')).not.toBeInTheDocument();
  expect(fetcher.mock.calls.some(([url]) => String(url).includes('/steps'))).toBe(false);
  fireEvent.click(within(attachments).getByRole('button', { name: '关闭详情' }));
  expect(trigger).toHaveFocus();
  expect(screen.queryByText('Agent 附件')).not.toBeInTheDocument();
  const callDialog = within(screen.getByRole('dialog', { name: '调用详情 #1' }));
  expect(callDialog.getByText('当前输入提示词')).toBeVisible();
  expect(callDialog.getByText('保存的正文')).toBeVisible();
  expect(callDialog.getByText('保存的回复')).toBeVisible();
});

it('调用详情按轨迹展开系统提示词、思考与工具详情', async () => {
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [record], next_cursor: null }
    : { ...record, request_context: {model: 'test-model', messages: [
      {role: 'system', content: '仅供模型使用的系统提示词正文'},
      {role: 'user', content: '上一次的用户问题'},
      {role: 'assistant', content: '上一次的模型回复'},
      {role: 'user', content: record.content},
    ]}, model_steps: [
      { execution_id: record.execution_id, sequence: 1, turn: 1, kind: 'model_end', tool: null,
        call_id: null, status: 'completed', duration_ms: 0, summary: '', arguments: null,
        result: { thinking: '先核对工具返回。' } },
    ], tool_steps: [
      { execution_id: record.execution_id, sequence: 2, turn: 1, kind: 'tool_start', tool: 'lookup',
        call_id: 'weather-1', status: 'started', duration_ms: 0, summary: '', arguments: { city: '上海' }, result: null },
      { execution_id: record.execution_id, sequence: 3, turn: 1, kind: 'tool_result', tool: 'lookup',
        call_id: 'weather-1', status: 'completed', duration_ms: 10, summary: '', arguments: { city: '上海' },
        result: { content: '{"temperature":23}', is_error: false } },
    ] })));
  render(<CallRecords token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const dialog = within(await screen.findByRole('dialog', {name: '调用详情 #1'}));
  await waitFor(() => expect(dialog.getByText('当前输入提示词')).toBeVisible());
  expect(dialog.getByText('模型输出', {selector: 'h3'})).toBeVisible();
  expect(dialog.getByText('保存的正文', {selector: 'pre'})).toBeVisible();
  expect(dialog.getByText('保存的回复')).toBeVisible();
  const round = await screen.findByText(/^第 1 轮/);
  const trace = within(screen.getByRole('region', {name: '按轮执行详情'}));
  const traceDetails = trace.getByText('执行轨迹', {selector: 'strong'}).closest('details')!;
  expect(traceDetails).not.toHaveAttribute('open');
  fireEvent.click(trace.getByText('执行轨迹'));
  await waitFor(() => expect(round).toBeVisible());
  const rows = trace.getAllByRole('list')[0].children;
  const roleLabel = ':scope > details > summary > .agent-trace-role, :scope > .agent-trace-row > .agent-trace-role';
  expect(Array.from(rows, row => row.querySelector(roleLabel)?.textContent)).toEqual([
    '系统', '用户', '助手', undefined,
  ]);
  expect(trace.queryByText('当前输入提示词')).not.toBeInTheDocument();
  expect(within(traceDetails).queryByText('用户输入', {selector: 'pre'})).not.toBeInTheDocument();
  expect(trace.queryByText('上下文')).not.toBeInTheDocument();
  expect(within(traceDetails).queryByText('保存的回复')).not.toBeInTheDocument();
  expect(trace.getByText('仅供模型使用的系统提示词正文')).not.toBeVisible();
  fireEvent.click(trace.getByText('系统提示词'));
  expect(trace.getByText('仅供模型使用的系统提示词正文')).toBeVisible();
  fireEvent.click(trace.getByText('系统提示词'));
  expect(trace.getByText('仅供模型使用的系统提示词正文')).not.toBeVisible();
  expect(trace.getByText('上一次的模型回复', {selector: 'span'})).toBeVisible();
  fireEvent.click(round);
  fireEvent.click(trace.getByText('模型输出'));
  fireEvent.click(trace.getByText('lookup'));
  await waitFor(() => expect(screen.getByText(/"city": "上海"/)).toBeVisible());
  expect(screen.getByText(/"temperature": 23/)).toBeVisible();
  expect(screen.getByText('先核对工具返回。')).toBeVisible();
  fireEvent.click(screen.getByText('请求上下文'));
  expect(dialog.getByText(/"model": "test-model"/, {selector: 'pre'})).toBeVisible();
  expect(dialog.getByText(/"content": "上一次的用户问题"/, {selector: 'pre'})).toBeVisible();
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
});

/** 用真实卸载模拟父页面关闭详情，校验正文和步骤共用的取消边界。 */
function PendingAgent() {
  const [open, setOpen] = useState(true);
  return open ? <AgentRunDetail api={new AgentApi('offline')} id={record.execution_id} onClose={() => setOpen(false)} /> : null;
}

it('Agent 详情加载期间点关闭图标同时取消正文和步骤请求', async () => {
  const signals: AbortSignal[] = [];
  vi.stubGlobal('fetch', vi.fn((_url, init) => { signals.push(init.signal); return new Promise(() => {}); }));
  render(<PendingAgent />);
  await waitFor(() => expect(signals).toHaveLength(2));
  fireEvent.click(within(screen.getByRole('dialog', { name: 'Agent 执行详情' })).getByRole('button', { name: 'Close' }));
  expect(signals.every(signal => signal.aborted)).toBe(true);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});
