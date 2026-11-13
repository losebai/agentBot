import { chooseSelect, selectDisplay } from '../test-select';
import { useRunningPluginFixture } from '../test-plugins';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { Agents } from './Agents';
import { Settings } from './Settings';
import type { SettingField, SettingsSnapshot } from '../types';

useRunningPluginFixture();

const common = { nullable: false, secret_is_set: false, restart_required: false };
const agentFields: SettingField[] = [
  { ...common, name: 'chat_python_agent_code', description: '角色 选择', kind: 'string', value: 'helper', nullable: true },
  { ...common, name: 'chat_agent_max_steps', description: 'Agent 工具调用次数', kind: 'number', value: 5, nullable: true },
  { ...common, name: 'chat_llm_context_max_chars', description: 'LLM 上下文最大字符数', kind: 'number', value: 120000 },
  { ...common, name: 'chat_llm_context_compression_threshold_percent', description: '上下文压缩阈值 (%)', kind: 'number', value: 80 },
  { ...common, name: 'chat_mcp_services', description: '通用 MCP 服务', kind: 'json', value: ['memory'] },
  { ...common, name: 'chat_web_search_enabled', description: '联网搜索授权', kind: 'boolean', value: true },
  { ...common, name: 'chat_web_search_max_steps', description: '联网推理轮次', kind: 'number', value: 3 },
  { ...common, name: 'chat_mention_tool_enabled', description: '群成员提及工具授权', kind: 'boolean', value: false },
];
const snapshot: SettingsSnapshot = { database_revision: 4, applied_revision: 4, restart_required_fields: [], startup_revision: null, fields: [
  ...agentFields,
  { ...common, name: 'chat_model', description: '聊天模型', kind: 'string', value: 'local-model' },
  { ...common, name: 'port', description: '监听端口', kind: 'number', value: 8080, scope: 'static', read_only: true },
] };

it('机器人配置将模型和 Agent 归入 LLM，提及授权归入 QQ，端口在基础设置只读', async () => {
  vi.stubGlobal('fetch', vi.fn(async url => Response.json((String(url).includes('/ai/models?') || String(url).includes('/agents?'))
    ? { items: [], next_cursor: null } : snapshot)));
  render(<Settings token="offline" />);
  expect(await screen.findByLabelText('监听端口')).toBeDisabled();
  for (const field of agentFields) expect(screen.queryByLabelText(field.description)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  expect(screen.queryByLabelText('聊天模型')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('搜索 MCP 服务')).not.toBeInTheDocument();
  for (const field of agentFields.filter(field => !['chat_mention_tool_enabled', 'chat_web_search_max_steps', 'chat_llm_context_max_chars'].includes(field.name))) {
    expect(screen.getByLabelText(field.description)).toBeVisible();
  }
  expect(screen.getByLabelText('LLM 上下文限制 (K)')).toBeVisible();
  fireEvent.click(await screen.findByRole('button', { name: 'QQ' }));
  expect(screen.getByLabelText('群成员提及工具授权')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '基础设置' }));
  expect(await screen.findByLabelText('监听端口')).toBeDisabled();
});

it('在机器人配置修改 Agent 运行字段，保存保留原有版本边界', async () => {
  let submitted: unknown;
  vi.stubGlobal('fetch', vi.fn(async (url, init) => {
    if (String(url).endsWith('/settings')) {
      if (init?.method === 'PATCH') {
        submitted = JSON.parse(String(init.body));
        return Response.json({ ...snapshot, database_revision: 5 });
      }
      return Response.json(snapshot);
    }
    return Response.json({ items: [], next_cursor: null });
  }));
  render(<Settings token="offline" />);
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  expect(await screen.findByLabelText('角色 选择')).toBeVisible();
  expect(screen.queryByLabelText('启用 QQ Agent')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('搜索 MCP 服务')).not.toBeInTheDocument();
  for (const field of agentFields.filter(field => !['chat_mention_tool_enabled', 'chat_web_search_max_steps', 'chat_llm_context_max_chars'].includes(field.name))) {
    expect(screen.getByLabelText(field.description)).toBeVisible();
  }
  expect(screen.queryByLabelText('聊天模型')).not.toBeInTheDocument();
  await chooseSelect(screen.getByLabelText('角色 选择'), '未选择角色');
  fireEvent.change(screen.getByLabelText('Agent 工具调用次数'), { target: { value: '50' } });
  expect(screen.getByLabelText('LLM 上下文限制 (K)')).toHaveValue(120);
  expect(screen.getByLabelText('上下文压缩阈值 (%)')).toHaveValue(80);
  fireEvent.change(screen.getByLabelText('LLM 上下文限制 (K)'), { target: { value: '500' } });
  fireEvent.change(screen.getByLabelText('上下文压缩阈值 (%)'), { target: { value: '65.5' } });
  fireEvent.change(screen.getByLabelText('通用 MCP 服务'), { target: { value: '["memory", "tools"]' } });
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  await waitFor(() => expect(submitted).toEqual({ expected_revision: 4, values: {
    chat_python_agent_code: null, chat_agent_max_steps: 50,
    chat_llm_context_max_chars: 500000,
    chat_llm_context_compression_threshold_percent: 65.5,
    chat_mcp_services: ['memory', 'tools'],
  } }));
  expect(await screen.findByText(/数据库版本 5/)).toBeVisible();
  expect(screen.getByText('等待热刷新')).toBeVisible();
});

it('旧字符预算按 K 精确显示，小数 K 保存为整数且只提交编辑字段', async () => {
  let submitted: unknown;
  const legacySnapshot = { ...snapshot, fields: snapshot.fields.map(field => field.name === 'chat_llm_context_max_chars'
    ? { ...field, description: 'LLM 上下文最大字符数', value: 65536 } : field) };
  vi.stubGlobal('fetch', vi.fn(async (url, init) => {
    if (String(url).endsWith('/settings')) {
      if (init?.method === 'PATCH') submitted = JSON.parse(String(init.body));
      return Response.json(legacySnapshot);
    }
    return Response.json({ items: [], next_cursor: null });
  }));
  render(<Settings token="offline" />);
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  const limit = await screen.findByLabelText('LLM 上下文限制 (K)');
  expect(limit).toHaveValue(65.536);
  expect(screen.getByText(/1K = 1000 字符/)).toBeVisible();
  fireEvent.change(limit, { target: { value: '65.531' } });
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  await waitFor(() => expect(submitted).toEqual({ expected_revision: 4, values: {
    chat_llm_context_max_chars: 65531,
  } }));
});

it.each(['0', '-1', '0.0001', '1.2345', ''])('非法 K 预算 %s 不提交配置', async value => {
  const fetch = vi.fn(async (_url: RequestInfo | URL, _init?: RequestInit) => Response.json(snapshot));
  vi.stubGlobal('fetch', fetch);
  render(<Settings token="offline" />);
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  fireEvent.change(await screen.findByLabelText('LLM 上下文限制 (K)'), { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  expect(await screen.findByText(value === '' ? 'LLM 上下文限制 (K)需要填写数字'
    : 'LLM 上下文限制需为正数，最多保留三位小数')).toBeVisible();
  expect(fetch.mock.calls.every(([, init]) => (init as RequestInit | undefined)?.method !== 'PATCH')).toBe(true);
});

it('切换机器人配置分类保留 Agent 草稿，保存冲突仍保留输入', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url, init) => {
    if (String(url).endsWith('/settings')) return init?.method === 'PATCH'
      ? Response.json({ code: 'SETTINGS_CONFLICT', message: '配置已被修改，请重新加载' }, { status: 409 })
      : Response.json(snapshot);
    return Response.json({ items: String(url).includes('/agents?') ? [{id: 1, code: 'unsaved-agent', name: '待选角色', enabled: true}] : [], next_cursor: null });
  }));
  render(<Settings token="offline" />);
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  await chooseSelect(await screen.findByLabelText('角色 选择'), '待选角色（unsaved-agent）');
  fireEvent.click(await screen.findByRole('button', { name: 'QQ' }));
  expect(screen.getByLabelText('群成员提及工具授权')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  await waitFor(() => expect(selectDisplay(screen.getByLabelText('角色 选择'))).toHaveTextContent('待选角色（unsaved-agent）'));
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  expect(await screen.findByText('配置已被修改，请重新加载')).toBeVisible();
  await waitFor(() => expect(selectDisplay(screen.getByLabelText('角色 选择'))).toHaveTextContent('待选角色（unsaved-agent）'));
});

it('Agent 管理只提供预设编辑，不再重复展示运行配置', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ items: [], next_cursor: null })));
  render(<Agents token="offline" />);
  await waitFor(() => expect(screen.getByRole('button', { name: '新增 Agent' })).toBeEnabled());
  expect(screen.queryByRole('tab', { name: '运行配置' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '新增 Agent' }));
  expect(screen.queryByLabelText('工具轮次')).not.toBeInTheDocument();
  // 页内预设表单只说明预算入口，运行配置仍由机器人配置页面管理。
  expect(screen.getByText('工具调用次数在“机器人配置 → LLM设置”中统一调整。')).toBeInTheDocument();
});

it('清空工具调用次数提交 null，旧联网轮次不再展示', async () => {
  let submitted: unknown;
  vi.stubGlobal('fetch', vi.fn(async (url, init) => {
    if (String(url).endsWith('/settings')) {
      if (init?.method === 'PATCH') submitted = JSON.parse(String(init.body));
      return Response.json(snapshot);
    }
    return Response.json({ items: [], next_cursor: null });
  }));
  render(<Settings token="offline" />);
  fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
  fireEvent.change(await screen.findByLabelText('Agent 工具调用次数'), { target: { value: '' } });
  expect(screen.queryByLabelText('联网推理轮次')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  await waitFor(() => expect(submitted).toEqual({ expected_revision: 4, values: {
    chat_agent_max_steps: null,
  } }));
});
