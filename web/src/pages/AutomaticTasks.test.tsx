import { ConfigProvider } from 'antd';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { AutomaticTasks } from './AutomaticTasks';

/** 数据源全部离线，验证页面操作提交真实状态及版本，不运行后台模型。 */
function server() {
  const writes: { url: string; body: unknown }[] = [];
  let cancelled = false;
  vi.stubGlobal('fetch', vi.fn(async (input, init) => {
    const url = String(input);
    if (init?.method && init.method !== 'GET') {
      writes.push({ url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      if (url.endsWith('/cancel')) cancelled = true;
      if (url.endsWith('/pause')) return new Response(null, { status: 204 });
      return Response.json({});
    }
    if (url.endsWith('/settings')) return Response.json({ database_revision: 7, fields: [{ name: 'chat_active_actions_paused', value: false }] });
    if (url.includes('/autonomy/profiles?')) return Response.json([{ id: 'local-one', revision: 4, identity: { name: '本地助手' }, policy: { paused: false }, owner: { channel: 'local' } }]);
    if (url.includes('/tasks?')) return Response.json([{ id: 'task-one', revision: 3, goal: '核对资料', status: 'approval', cursor: 0, steps: [{ action: 'recall' }], outputs: [], error_code: 'ACTION_NOT_ALLOWED' }]);
    if (url.includes('/jobs?')) return Response.json({ total: 1, items: [{ id: 'a'.repeat(32), prompt: '定时整理资料并生成每日摘要', status: cancelled ? 'CANCELLED' : 'PENDING', agent_code: 'helper', model: 'model:1', run_at: '2026-11-06T04:00:00Z', delivered_at: null, execution_count: 0, pending_count: 1 }] });
    if (url.includes('/jobs/')) return Response.json({ job: { prompt: '任务原文', result: null, status: 'PENDING' }, delivered_at: null, attempts: [], history: [] });
    throw new Error('未设置离线请求：' + url);
  }));
  return writes;
}

it('周期成功后仍显示停止操作，取消保留成功记录并关闭整个周期', async () => {
  let enabled = true;
  const writes: unknown[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input, init) => {
    const url = String(input);
    if (url.endsWith('/cancel')) {
      writes.push(JSON.parse(String(init?.body))); enabled = false;
      return Response.json({});
    }
    if (url.endsWith('/settings')) return Response.json({ fields: [] });
    if (url.includes('/autonomy/profiles?')) return Response.json([]);
    if (url.includes('/jobs?')) return Response.json({ total: 1, items: [{
      id: 'a'.repeat(32), prompt: '每天早上问好', status: 'SUCCEEDED',
      schedule_id: 'a'.repeat(32), repeat_interval_seconds: 86400, repeat_enabled: enabled,
      mention_target_id: '10004',
      run_at: '2026-11-12T00:00:00Z', delivered_at: '2026-11-12T00:00:12Z',
      execution_count: 2, pending_count: 1,
    }] });
    if (url.includes('/jobs/')) return Response.json({ job: { prompt: '每天早上问好', status: 'SUCCEEDED', repeatIntervalSeconds: 86400, repeatEnabled: enabled }, next_run_at: '2026-11-14T00:00:00Z', attempts: [], history: [
      { id: 'a'.repeat(32), status: 'SUCCEEDED', run_at: '2026-11-12T00:00:00Z', result: '第一天结果', delivered_at: '2026-11-12T00:00:12Z' },
      { id: 'b'.repeat(32), status: 'SUCCEEDED', run_at: '2026-11-13T00:00:00Z', result: '第二天结果', delivered_at: '2026-11-13T00:00:12Z' },
    ] });
    throw new Error('未设置离线请求：' + url);
  }));
  render(<ConfigProvider theme={{ token: { motion: false } }}><AutomaticTasks token="offline" /></ConfigProvider>);
  expect(await screen.findByText('每 1 天')).toBeVisible();
  expect(within(screen.getByRole('tabpanel', { name: 'Job 定时调用' })).getByText('已启动')).toBeVisible();
  expect(screen.getByText('@10004')).toBeVisible();
  expect(screen.getByText('2 次 · 待执行 1')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /详\s*情/ }));
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByText('执行历史（2）')).toBeVisible());
  expect(within(dialog).getByText('已启动')).toBeVisible();
  expect(within(dialog).getByText('第一天结果')).toBeVisible();
  expect(within(dialog).getByText('第二天结果')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: '停止周期' }));
  fireEvent.click(await screen.findByRole('button', { name: 'OK' }));
  await waitFor(() => expect(writes).toEqual([{ expected_status: 'SUCCEEDED' }]));
  await waitFor(() => expect(within(screen.getByRole('tabpanel', { name: 'Job 定时调用' })).getByText('已停止')).toBeVisible());
  expect(within(screen.getByRole('tabpanel', { name: 'Job 定时调用' })).getByText('成功')).toBeVisible();
  expect(screen.queryByRole('button', { name: '停止周期' })).toBeNull();
}, 20000);

it('已停止周期的详情显示持久化启停标识', async () => {
  vi.stubGlobal('fetch', vi.fn(async input => {
    const url = String(input);
    if (url.endsWith('/settings')) return Response.json({ fields: [] });
    if (url.includes('/autonomy/profiles?')) return Response.json([]);
    if (url.includes('/jobs?')) return Response.json({ total: 1, items: [{
      id: 'a'.repeat(32), prompt: '已停止的提醒', status: 'SUCCEEDED',
      schedule_id: 'a'.repeat(32), repeat_interval_seconds: 86400, repeat_enabled: false,
    }] });
    if (url.includes('/jobs/')) return Response.json({ job: {
      prompt: '已停止的提醒', status: 'SUCCEEDED', repeatIntervalSeconds: 86400, repeatEnabled: false,
    }, attempts: [], history: [] });
    throw new Error('未设置离线请求：' + url);
  }));
  render(<ConfigProvider theme={{ token: { motion: false } }}><AutomaticTasks token="offline" /></ConfigProvider>);
  expect(await screen.findByText('已停止的提醒')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /详\s*情/ }));
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByText('已停止')).toBeInTheDocument());
}, 20000);

it('定时任务显示状态与详情，取消绑定所见状态，总暂停只改当前配置', async () => {
  const writes = server();
  render(<ConfigProvider theme={{ token: { motion: false } }}><AutomaticTasks token="offline" /></ConfigProvider>);
  const preview = await screen.findByText('定时整理资料并生成每');
  expect(preview).toBeVisible();
  expect(screen.queryByText('定时整理资料并生成每日摘要')).toBeNull();
  fireEvent.mouseEnter(preview);
  expect(await screen.findByRole('tooltip')).toHaveTextContent('定时整理资料并生成每日摘要');
  expect(await screen.findByText('0 次 · 待执行 1')).toBeVisible();
  expect(within(screen.getByRole('tabpanel', { name: 'Job 定时调用' })).getAllByText('待执行')).toHaveLength(2);
  expect(screen.getByText('2026/11/6 12:00:00')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /详\s*情/ }));
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByText('任务原文')).toBeVisible(), { timeout: 5000 });
  expect(within(screen.getByRole('dialog')).getByText('执行历史（0）')).toBeVisible();
  expect(within(screen.getByRole('dialog')).getByText('待执行')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  fireEvent.click(screen.getByRole('button', { name: '取消任务' }));
  fireEvent.click(await screen.findByRole('button', { name: 'OK' }));
  await waitFor(() => expect(writes[0]).toEqual({ url: '/api/v1/jobs/' + 'a'.repeat(32) + '/cancel', body: { expected_status: 'PENDING' } }));
  expect(await screen.findByText('已取消')).toBeVisible();
  expect(within(screen.getByRole('tabpanel', { name: 'Job 定时调用' })).getByText('已结束')).toBeVisible();
  fireEvent.click(screen.getByRole('switch', { name: '主动行动总暂停' }));
  await waitFor(() => expect(writes[1]).toEqual({ url: '/api/v1/settings', body: { expected_revision: 7, values: { chat_active_actions_paused: true } } }));
}, 20000);

it('独立入口只加载本地任务，审批带版本且新建目标交给持久队列', async () => {
  const writes = server();
  render(<ConfigProvider theme={{ token: { motion: false } }}><AutomaticTasks token="offline" localOnly /></ConfigProvider>);
  expect(await screen.findByText('核对资料')).toBeVisible();
  expect(screen.queryByRole('tab', { name: 'Job 定时调用' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '批准计划' }));
  await waitFor(() => expect(writes[0]).toEqual({ url: '/api/v1/autonomy/profiles/local-one/tasks/task-one/decision', body: { expected_revision: 3, approve: true } }));
  fireEvent.change(screen.getByRole('textbox', { name: '自动任务目标' }), { target: { value: '研究新资料' } });
  fireEvent.click(screen.getByRole('button', { name: '新建目标' }));
  await waitFor(() => expect(writes[1]).toMatchObject({ url: '/api/v1/autonomy/profiles/local-one/tasks', body: { goal: '研究新资料', run_at: null } }));
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/jobs'))).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: /详\s*情/ }));
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByText(/核对资料/)).toBeVisible(), { timeout: 5000 });
}, 20000);
