import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { Autonomy } from './Autonomy';

const profile = { id: 'profile-one', revision: 3, owner: { sender_id: '10002' },
  identity: { name: '阿澄', role: '长期助手', style: '简洁' },
  policy: { paused: true, allowed_actions: ['recall', 'report'] },
  state: { current_goal: '', current_task: null, activity: 'sleeping', emotion: 'neutral', recent_errors: [] }, usage: {} };
const settings = { database_revision: 7, fields: [
  { name: 'chat_active_actions_paused', value: false }, { name: 'chat_autonomy_capture_enabled', value: false },
] };

/** 持久身份页面始终使用离线响应，测试不启动后台执行器或连接真实机器人。 */
function mockApi(total = 1) {
  const writes: { url: string; body: unknown }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input, init) => {
    const url = String(input);
    if (init?.method && init.method !== 'GET') {
      writes.push({ url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      if (url.endsWith('/autonomy/pause')) return new Response(null, { status: 204 });
      return Response.json({ ...profile, revision: 4 });
    }
    if (url.includes('/agents?')) return Response.json({ items: [{ id: 1, code: 'helper', name: '助手', enabled: true }], next_cursor: null });
    if (url.includes('/ai/models')) return Response.json({ items: [], next_cursor: null });
    if (url.endsWith('/settings')) return Response.json(settings);
    if (url.includes('/autonomy/profiles?')) return Response.json([profile]);
    if (url.includes('/tasks?')) {
      const page = new URL(url, 'http://offline').searchParams.get('page');
      return Response.json({ items: [{ id: page === '2' ? 'task-two' : 'task-one', revision: 8, status: 'approval',
        created_at: '2026-11-10T02:03:04+00:00', completed_at: null,
        goal: page === '2' ? '第二页任务' : '整理资料后汇报', steps: [{ action: 'report' }], cursor: 0, outputs: [], error_code: 'REPORT_APPROVAL_REQUIRED' }], total });
    }
    if (url.includes('/conversations?')) return Response.json({ items: [], next_before: null });
    if (url.includes('/audit?')) return Response.json({ items: [], next_before: null });
    if (url.includes('/proposals?')) return Response.json([]);
    throw new Error('未设置的离线请求：' + url);
  }));
  return writes;
}

it('暂停使用专用无版本入口，宿主开关只提交当前修改字段', async () => {
  const writes = mockApi();
  render(<Autonomy token="offline" />);
  expect(await screen.findByRole('tab', { name: '当前状态' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /暂停全部身份/ }));
  await waitFor(() => expect(writes[0]).toEqual({ url: '/api/v1/autonomy/pause', body: undefined }));
  await waitFor(() => expect(screen.getByRole('switch', { name: '主动行动总暂停' })).toBeEnabled());
  fireEvent.click(screen.getByRole('switch', { name: '主动行动总暂停' }));
  await waitFor(() => expect(writes[1]).toEqual({ url: '/api/v1/settings',
    body: { expected_revision: 7, values: { chat_active_actions_paused: true } } }));
}, 20000);

it('计划审核提交所见任务版本，状态与身份设定分开呈现', async () => {
  const writes = mockApi();
  render(<Autonomy token="offline" />);
  expect(await screen.findByRole('tab', { name: '当前状态' })).toBeVisible();
  fireEvent.click(screen.getByRole('tab', { name: '当前状态' }));
  expect(screen.getByText('休眠')).toBeVisible();
  fireEvent.click(await screen.findByRole('tab', { name: '任务 (1)' }));
  expect(screen.getByRole('columnheader', { name: '创建时间（北京时间）' })).toBeVisible();
  expect(screen.getByRole('columnheader', { name: '完成时间（北京时间）' })).toBeVisible();
  expect(screen.getByText('2026/11/10 10:03:04')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '整理资料后汇报' }));
  // 弹窗进入动画期间已挂载但尚不可见，等动画结束后再检查真实展示。
  const dialog = await screen.findByRole('dialog', { name: '任务详情' });
  await waitFor(() => expect(dialog).toBeVisible());
  expect(screen.getByRole('heading', { name: '步骤 1 · 汇报' })).toBeVisible();
  expect(screen.queryByText(/原始记录|JSON|调试/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(dialog).not.toBeVisible());
  fireEvent.click(await screen.findByRole('button', { name: '批准当前计划' }));
  await waitFor(() => expect(writes[0]).toEqual({
    url: '/api/v1/autonomy/profiles/profile-one/tasks/task-one/decision',
    body: { expected_revision: 8, approve: true },
  }));
}, 20000);


it('宿主策略绑定角色并显式确认版本', async () => {
  const writes = mockApi();
  render(<Autonomy token="offline" />);
  await screen.findByRole('tab', { name: '当前状态' });
  fireEvent.click(await screen.findByRole('button', { name: '宿主策略' }));
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '绑定 Agent' }));
  fireEvent.click(await screen.findByText('助手 · helper'));
  fireEvent.click(await screen.findByRole('button', { name: 'OK' }));
  await waitFor(() => expect(writes[0]).toMatchObject({
    url: '/api/v1/autonomy/profiles/profile-one',
    body: { expected_revision: 3, confirm_agent_binding: true,
      policy: { agent_code: 'helper' } },
  }));
}, 20000);

it('绑定 Agent 后无需重复填写身份名称且保留独立参与者', async () => {
  const writes = mockApi();
  render(<Autonomy token="offline" />);
  await screen.findByRole('tab', { name: '当前状态' });
  fireEvent.click(await screen.findByRole('button', { name: /新建身份/ }));
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '绑定 Agent' }));
  fireEvent.click(await screen.findByText('助手 · helper'));
  expect(screen.getByRole('textbox', { name: '身份别名（可选）' })).toHaveAttribute('placeholder', '助手');
  fireEvent.click(await screen.findByRole('button', { name: 'OK' }));
  await waitFor(() => expect(writes[0]).toMatchObject({
    url: '/api/v1/autonomy/profiles',
    body: { owner: { channel: 'local', participant_id: 'owner' },
      policy: { agent_code: 'helper' } },
  }));
}, 20000);

it('任务按服务端总数分页，翻页替换任务且不重新读取身份目录', async () => {
  mockApi(21);
  render(<Autonomy token="offline" />);
  fireEvent.click(await screen.findByRole('tab', { name: '任务 (21)' }));
  expect(await screen.findByRole('button', { name: '整理资料后汇报' })).toBeVisible();
  const fetcher = vi.mocked(fetch);
  const directoryCalls = fetcher.mock.calls.filter(([url]) => String(url).includes('/agents?')).length;
  fireEvent.click(screen.getByTitle('2'));
  expect(await screen.findByRole('button', { name: '第二页任务' })).toBeVisible();
  expect(screen.queryByRole('button', { name: '整理资料后汇报' })).toBeNull();
  expect(fetcher.mock.calls.some(([url]) => String(url).includes('/tasks?page=2&limit=10'))).toBe(true);
  expect(fetcher.mock.calls.filter(([url]) => String(url).includes('/agents?'))).toHaveLength(directoryCalls);
  expect(screen.queryByRole('button', { name: '更多任务' })).toBeNull();
  fireEvent.click(screen.getByTitle('1'));
  expect(await screen.findByRole('button', { name: '整理资料后汇报' })).toBeVisible();
}, 20000);
