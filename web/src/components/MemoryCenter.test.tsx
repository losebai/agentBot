import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ConfigProvider } from 'antd';
import { expect, it, vi } from 'vitest';
import type { MemoryEntry } from '../knowledge-types';
import { chooseSelect } from '../test-select';
import { MemoryCenter } from './MemoryCenter';

/** 概况保留统计，展开后只读记忆归档并沿用真实流程详情。 */
it('在基础概况汇总召回指标、记忆决策与日志', async () => {
  const queries: URL[] = [];
  const log = {id: 12, source: 'python:agent_bot_memory_log', type: 'unknown',
    session_Id: 'qq-session', status: 'completed', duration: null,
    data: {source_event_id: 'qq:offline:12', result: 'discarded', action: 'drop'}};
  const decision = {...log, id: 13, source: 'python:agent_bot_ai_session', type: 'ordinary',
    call_origin: 'automatic_decision', decision_action: 'summarize_memory', model: 'offline-model'};
  const compression = {...log, id: 14, source: decision.source, type: 'ordinary',
    request_id: 'qq-memory-offline', session_Id: 'qq-session:memory'};
  vi.stubGlobal('fetch', vi.fn(async url => {
    const request = new URL(String(url), 'http://offline');
    if (request.pathname.endsWith('/status')) return Response.json({memory_statistics: {
      memory_count: 12, recall_count: 4, recall_hit_count: 1, recall_rate: 0.25,
    }});
    if (request.pathname.endsWith('/topics')) return Response.json({total: 2, items: []});
    queries.push(request);
    if (request.pathname.endsWith('/records/12')) return Response.json(log);
    expect(request.searchParams.get('category')).toBe('memory');
    const items = request.searchParams.has('call_source') ? [log] : [decision, compression, log];
    return Response.json(request.pathname.endsWith('/count') ? {total: items.length}
      : {items, next_cursor: null});
  }));
  render(<ConfigProvider theme={{token: {motion: false}}}><MemoryCenter token="offline" /></ConfigProvider>);
  const overview = within(screen.getByRole('tabpanel', {name: '基础概况'}));
  expect(await overview.findByText('25.0%')).toBeVisible();
  expect(overview.getByRole('region', {name: '记忆漏斗概要'})).toBeVisible();
  const logs = within(overview.getByRole('region', {name: '记忆决策与日志'}));
  expect(queries).toHaveLength(0);
  fireEvent.click(logs.getByRole('button', {name: '展开日志'}));
  expect(await logs.findByRole('cell', {name: '记忆归纳决策'})).toBeVisible();
  expect(logs.getByRole('cell', {name: '会话摘要生成'})).toBeVisible();
  await chooseSelect(logs.getByRole('combobox', {name: '来源'}), 'QQ 记忆漏斗日志');
  fireEvent.click(logs.getByRole('button', {name: /筛\s*选/}));
  await waitFor(() => expect(logs.getByRole('status', {name: '分页信息'})).toHaveTextContent('共 1 条'));
  const filtered = queries.filter(request => request.searchParams.get('call_source') === `archive:${log.source}`);
  expect(filtered.some(request => request.pathname.endsWith('/count'))).toBe(true);
  expect(filtered.some(request => request.searchParams.get('page') === '1')).toBe(true);
  fireEvent.click(await logs.findByRole('button', {name: '查看详情'}));
  const detail = within(await screen.findByRole('dialog', {name: '记忆日志 #12'}));
  await waitFor(() => expect(detail.getByText('来源事件：qq:offline:12')).toBeVisible());
  expect(detail.getByRole('region', {name: '记忆处理流程'})).toBeVisible();
});

/** 共享知识学习记录只在自己的页签内读取和展示。 */
it('在记忆中心按需加载知识学习记录', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input);
    if (path.endsWith('/status')) return Response.json({memory_statistics_error: 'MEMORY_UNAVAILABLE'});
    if (path.endsWith('/topics?page=1&limit=1')) return Response.json({items: [], total: 0});
    expect(path).toBe('/api/v1/evolution/learning?page=1&limit=10');
    return Response.json({enabled: true, paused: false, total: 1, summary: {accepted: 1}, items: [{
      id: 5, source: 'offline', type: 'ordinary', call_status: 'completed', create_time: null,
      review: {status: 'accepted', reason: '可复用的事务处理方法', knowledge_id: 8},
    }]});
  });
  vi.stubGlobal('fetch', fetcher);
  render(<MemoryCenter token="offline" />);
  expect(fetcher.mock.calls.some(([url]) => String(url).includes('/evolution/learning'))).toBe(false);
  fireEvent.click(screen.getByRole('tab', {name: '知识学习记录'}));
  const panel = within(screen.getByRole('tabpanel', {name: '知识学习记录'}));
  expect(await panel.findByText('可复用的事务处理方法')).toBeVisible();
  expect(panel.getByText('知识 #8')).toBeVisible();
  fireEvent.click(screen.getByRole('tab', {name: '基础概况'}));
  expect(screen.queryByRole('region', {name: '知识学习记录'})).not.toBeInTheDocument();
});

/** 长期记忆在同一栏目提供管理、来源证据与版本追溯。 */
it('在长期记忆栏目同时提供管理入口、来源证据和版本历史', async () => {
  const memory: MemoryEntry = {
    id: 42, key: '答复顺序', content: '默认先给结论', tags: ['表达'],
    scope: 'user', scope_id: 'a'.repeat(64), scope_title: '测试用户',
    revision: 2, kind: 'preference', topic: '表达方式', status: 'disputed',
    effective_status: 'disputed', conflict_set_id: 'test-conflict', source_kind: 'self_report',
    importance: 0.5, observed_at: '2026-11-24T09:00:00Z', valid_from: null,
    valid_until: null, last_used_at: null, updated_at: null,
    created_at: '2026-11-24T09:00:00Z', subject_type: 'user', subject_id: 'test-subject',
    sources: [{id: 1, source_kind: 'self_report', source_ref: 'qq:offline:78',
      source_time: '2026-11-24T09:00:00Z', excerpt: '以后回答我时先给结论'}],
  };
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(init?.method).toBe('GET');
    const {pathname, search} = new URL(String(input), 'http://offline');
    if (pathname.endsWith('/status')) return Response.json({memory_statistics: {
      memory_count: 12, recall_count: 8, recall_hit_count: 3, recall_rate: 0.375,
    }});
    if (pathname.endsWith('/topics')) {
      expect(search).toBe('?page=1&limit=1');
      return Response.json({items: [], total: 26, next_cursor: null});
    }
    if (pathname.endsWith('/memory-tags') || pathname.endsWith('/memory-scopes')) {
      return Response.json([]);
    }
    if (pathname.endsWith('/memories/42')) return Response.json(memory);
    if (pathname.endsWith('/memories/42/revisions')) {
      return Response.json({items: [{id: 7, revision: 1, operation: 'create',
        snapshot: {...memory, revision: 1, sources: []}, reason: '首次保存',
        created_at: memory.created_at}], total: 1, next_cursor: null});
    }
    expect(pathname).toMatch(/\/memories$/);
    return Response.json({items: [{...memory, sources: []}], total: 1, next_cursor: null});
  }));

  // 关闭 jsdom 无法播放的动画；弹窗仍需完成入场准备才会移除透明样式。
  render(<ConfigProvider theme={{ token: { motion: false } }}>
    <MemoryCenter token="offline" />
  </ConfigProvider>);
  expect(screen.getByRole('heading', {name: '记忆中心'})).toBeVisible();
  const tablist = within(screen.getByRole('tablist', {name: '记忆中心栏目'}));
  expect(tablist.getAllByRole('tab', {name: 'QQ 临时话题'})).toHaveLength(1);
  const overviewTab = tablist.getByRole('tab', {name: '基础概况', selected: true});
  const overview = within(screen.getByRole('tabpanel', {name: '基础概况'}));
  expect(await overview.findByText('37.5%')).toBeVisible();
  for (const value of ['12', '26', '8', '命中 3 次']) expect(overview.getByText(value)).toBeVisible();
  fireEvent.keyDown(overviewTab, {key: 'ArrowRight'});
  expect(tablist.getByRole('tab', {name: '长期记忆', selected: true})).toHaveFocus();
  const memories = within(screen.getByRole('tabpanel', {name: '长期记忆'}));
  expect(memories.getByRole('button', {name: '新增记忆'})).toBeVisible();
  expect(await memories.findByRole('button', {name: '编辑答复顺序'})).toBeEnabled();
  expect(memories.getByRole('button', {name: '遗忘答复顺序'})).toBeEnabled();
  fireEvent.click(await screen.findByRole('button', {name: '查看答复顺序'}));
  const detail = within(await screen.findByRole('dialog'));
  await waitFor(() => expect(detail.getByText('以后回答我时先给结论')).toBeVisible());
  expect(detail.getByText('来源引用：qq:offline:78')).toBeVisible();
  expect(detail.getByText('状态：有冲突')).toBeVisible();
  expect(detail.getByRole('button', {name: '查看冲突'})).toBeVisible();
  fireEvent.click(detail.getByRole('button', {name: '版本历史'}));
  expect(await detail.findByText('首次保存')).toBeVisible();
});

/** 即使两个话题都达标，也只有提供有效去向的一个可以继续打开正文。 */
it('分别显示临时话题晋级资格、原始消息和实际知识条目', async () => {
  const base = {created_at: '2026-11-25T00:00:00', expires_at: '2026-11-26T00:00:00',
    promoted_at: '2026-11-25T01:00:00'};
  const waiting = {...base, id: 1, title: '待审核话题'};
  const archived = {...base, id: 2, title: '归档话题'};
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(init?.method).toBe('GET');
    const {pathname, searchParams} = new URL(String(input), 'http://offline');
    if (pathname.endsWith('/status')) return Response.json({memory_statistics: null,
      memory_statistics_error: 'MEMORY_UNAVAILABLE'});
    if (pathname.endsWith('/topics')) return searchParams.get('limit') === '1'
      ? Response.json({items: [waiting], total: 2, next_cursor: null})
      : Response.json({items: [waiting, archived], total: 2, next_cursor: null});
    if (pathname.endsWith('/topics/1')) return Response.json({topic: waiting, messages: [], message_total: 0,
      memory_ids: [], knowledge_id: null, knowledge_status: 'pending'});
    if (pathname.endsWith('/topics/2')) return Response.json({topic: archived, messages: [
      {source_event_id: 'qq:offline:88', content: '群聊原始消息', observed_at: base.created_at}],
      message_total: 1, memory_ids: [], knowledge_id: 42, knowledge_status: 'accepted'});
    expect(pathname).toMatch(/\/knowledge\/42$/);
    return Response.json({id: 42, title: '条目标题', tags: ['方法'], content: '已收录的通用方法', created_at: base.created_at});
  }));
  render(<ConfigProvider theme={{ token: { motion: false } }}><MemoryCenter token="offline" /></ConfigProvider>);
  const overview = within(screen.getByRole('tabpanel', {name: '基础概况'}));
  const funnel = overview.getByRole('region', {name: '记忆漏斗概要'});
  expect(funnel).toHaveTextContent('不读取话题内的历史原话');
  expect(funnel).toHaveTextContent('送审不等于收录');
  expect(await overview.findByText('记忆统计不可用（MEMORY_UNAVAILABLE）。')).toBeVisible();
  expect(funnel).toBeVisible();
  expect(overview.getByText('2')).toBeVisible();
  expect(overview.queryByText('0')).toBeNull();
  fireEvent.click(screen.getByRole('tab', {name: 'QQ 临时话题'}));
  fireEvent.click(await screen.findByRole('button', {name: '查看话题 待审核话题'}));
  let dialog = within(await screen.findByRole('dialog', {name: '话题详情 #1'}));
  await waitFor(() => expect(dialog.getByText('知识库：等待审核')).toBeVisible());
  expect(dialog.getByText(/晋级资格：已达标/)).toBeVisible();
  expect(dialog.queryByRole('button', {name: /知识条目|长期记忆/})).toBeNull();
  fireEvent.click(dialog.getByRole('button', {name: '关闭详情'}));
  fireEvent.click(screen.getByRole('button', {name: '查看话题 归档话题'}));
  dialog = within(await screen.findByRole('dialog', {name: '话题详情 #2'}));
  await waitFor(() => expect(dialog.getByText('群聊原始消息')).toBeVisible());
  fireEvent.click(dialog.getByRole('button', {name: '知识条目 #42'}));
  const entry = within(await screen.findByRole('dialog', {name: '知识详情 #42'}));
  await waitFor(() => expect(entry.getByText('已收录的通用方法')).toBeVisible());
});
