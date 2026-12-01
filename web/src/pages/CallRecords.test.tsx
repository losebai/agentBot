import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { CallRecords } from './CallRecords';
import { chooseSelect } from '../test-select';

const record = {
  id: 1, type: 'ordinary', session_Id: 'session', status: 'completed', model: 'model',
  provider_name: '测试供应商',
  duration: 20, create_time: '2026-10-15T12:00:00', source: 'python', source_id: '1',
  request_id: 'request', execution_id: null, content: '输入正文', replay_context: '回复正文',
  user_certificate: null, request_context: null, data: null,
  usage: { prompt_tokens: 1000, completion_tokens: 200, total_tokens: 1200,
    cached_tokens: 300, cache_prompt_tokens: 500 },
};

it('原调用详情单独展示知识判断结果和知识编号', async () => {
  const detail = { ...record, data: { knowledge_review: {
    status: 'accepted', knowledge_id: 42, reason: '包含可复用知识',
  } } };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [record], next_cursor: null } : detail)));
  render(<CallRecords token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  await waitFor(() => expect(screen.getByText(
    '知识收录判断：已收录 · 知识 #42 · 包含可复用知识')).toBeVisible());
});

it.each(['ordinary', 'agent'] as const)('%s 展示已归档的供应商响应，不把元数据或正文当成响应', async type => {
  const response = { choices: [{ message: { content: '供应商返回' } }] };
  const data = type === 'ordinary' ? {
    full_fields: { content: '超长输入' }, original_data: { llm_response: response, configured_model: '配置名' },
  } : { configured_model: '配置名' };
  const detail = { ...record, type, data,
    model_steps: type === 'agent' ? [{ kind: 'model_end', turn: 2, result: { llm_response: response } }] : [],
    related_records: [{ ...record, id: 2, data: { configured_model: '旧配置' } }],
  };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [detail], next_cursor: null } : detail)));
  render(<CallRecords token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const responseLabel = await screen.findByText('响应数据');
  fireEvent.click(responseLabel);
  expect(responseLabel.parentElement).toHaveTextContent('供应商返回');
  expect(responseLabel.parentElement).not.toHaveTextContent('配置名');
  if (type === 'agent') expect(responseLabel.parentElement).toHaveTextContent('"turn": 2');
  const metadataLabel = screen.getByText('记录元数据');
  fireEvent.click(metadataLabel);
  expect(metadataLabel.parentElement).toHaveTextContent('配置名');
  expect(metadataLabel.parentElement).not.toHaveTextContent('供应商返回');
  fireEvent.click(screen.getByText('关联响应数据'));
  expect(screen.getByText('未记录 LLM 响应')).toBeVisible();
});

it.each(['conversation', 'system'] as const)('%s 列表和详情显示 Token 用量，缓存率按已上报的输入计算', async category => {
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [record], next_cursor: null } : record)));
  render(<CallRecords token="offline" category={category} />);
  const button = await screen.findByRole('button', { name: '查看详情' });
  const row = within(button.closest('tr')!);
  expect(row.getByText('model').parentElement).toHaveTextContent('测试供应商');
  expect(row.getByText('输入').parentElement).toHaveTextContent('1,000');
  expect(row.getByText('输出').parentElement).toHaveTextContent('200');
  expect(row.getByText('缓存').parentElement).toHaveTextContent('300');
  expect(row.getByText('总计').parentElement).toHaveTextContent('1,200');
  expect(row.getByText('缓存命中率').parentElement).toHaveTextContent('60.0%');
  fireEvent.click(button);
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('Token 用量')).toBeVisible());
  expect(dialog.getByText('输入').parentElement).toHaveTextContent('1,000');
  expect(dialog.getByText('缓存命中率').parentElement).toHaveTextContent('60.0%');
  expect(dialog.getByText(/缓存统计覆盖的输入/)).toHaveTextContent('500');
  if (category === 'conversation') expect(dialog.queryByText('执行轨迹')).not.toBeInTheDocument();
});

it('明确零命中显示 0，未上报用量显示未知', async () => {
  const zero = { ...record, usage: { prompt_tokens: 100, completion_tokens: 0,
    total_tokens: 100, cached_tokens: 0, cache_prompt_tokens: 100 } };
  const unknown = { ...record, id: 2, usage: { prompt_tokens: null, completion_tokens: null,
    total_tokens: null, cached_tokens: null, cache_prompt_tokens: null } };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 2 } : { items: [zero, unknown], next_cursor: null })));
  render(<CallRecords token="offline" />);
  const buttons = await screen.findAllByRole('button', { name: '查看详情' });
  const zeroRow = within(buttons[0].closest('tr')!);
  expect(zeroRow.getByText('缓存').parentElement).toHaveTextContent('0');
  expect(zeroRow.getByText('缓存命中率').parentElement).toHaveTextContent('0.0%');
  const unknownRow = within(buttons[1].closest('tr')!);
  expect(unknownRow.getAllByText('—')).toHaveLength(5);
  expect(unknownRow.queryByText('0')).not.toBeInTheDocument();
});

it('数字页码可直接跳转，返回已读页复用缓存，刷新及更改页大小重新加载', async () => {
  const requests: URL[] = [];
  vi.stubGlobal('fetch', vi.fn(async url => {
    const request = new URL(String(url), 'http://offline');
    requests.push(request);
    if (request.pathname.endsWith('/count')) return Response.json({ total: 101 });
    const number = Number(request.searchParams.get('page') ?? 1);
    return Response.json({ items: [{ ...record, id: number }], next_cursor: 'more' });
  }));
  render(<CallRecords token="offline" />);
  await waitFor(() => expect(screen.getByRole('status', { name: '分页信息' })).toHaveTextContent('共 101 条'));
  const first = requests.find(request => !request.pathname.endsWith('/count'))!;
  expect(first.searchParams.get('limit')).toBe('10');
  // 公共分页已统一到组件库，使用真实页码、跳页输入及每页条数控件。
  const jumper = document.querySelector('.ant-pagination-options-quick-jumper input')!;
  fireEvent.change(jumper, { target: { value: '6' } });
  fireEvent.keyUp(jumper, { key: 'Enter', code: 'Enter', keyCode: 13 });
  await waitFor(() => expect(screen.getByText('#6')).toBeVisible());
  fireEvent.click(screen.getByTitle('1'));
  await waitFor(() => expect(screen.getByText('#1')).toBeVisible());
  fireEvent.click(screen.getByTitle('3'));
  await waitFor(() => expect(screen.getByText('#3')).toBeVisible());
  expect(requests.at(-1)?.searchParams.get('page')).toBe('3');
  expect(screen.getByTitle('3')).toHaveClass('ant-pagination-item-active');
  const readRequests = requests.length;
  fireEvent.click(screen.getByTitle('1'));
  await waitFor(() => expect(screen.getByText('#1')).toBeVisible());
  expect(requests).toHaveLength(readRequests);
  expect(requests.filter(request => request.pathname.endsWith('/count'))).toHaveLength(1);
  await chooseSelect(within(screen.getByRole('navigation', { name: '记录分页' })).getByRole('combobox'), /^50/);
  await waitFor(() => expect(requests.at(-1)?.searchParams.get('limit')).toBe('50'));
  fireEvent.click(screen.getByTitle('3'));
  await waitFor(() => expect(screen.getByText('#3')).toBeVisible());
  fireEvent.click(screen.getByRole('button', { name: /刷新记录/ }));
  await waitFor(() => expect(screen.getByText('#1')).toBeVisible());
  expect(requests.filter(request => request.pathname.endsWith('/count'))).toHaveLength(2);
});

it('总数统计未完成时即可查看首屏，长上下文只在展开后格式化', async () => {
  let resolveCount!: (response: Response) => void;
  vi.stubGlobal('fetch', vi.fn(async url => {
    const path = String(url);
    if (path.includes('/count?')) return new Promise<Response>(resolve => { resolveCount = resolve; });
    if (path.includes('?')) return Response.json({ items: [record], next_cursor: null });
    return Response.json({ ...record, request_context: { large: '长上下文只按需展示' },
      data: { large: '响应扩展只按需展示' } });
  }));
  render(<CallRecords token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('回复正文')).toBeVisible());
  expect(dialog.queryByText(/长上下文只按需展示/)).not.toBeInTheDocument();
  expect(dialog.queryByText(/响应扩展只按需展示/)).not.toBeInTheDocument();
  fireEvent.click(dialog.getByText('请求上下文'));
  expect(dialog.getByText(/长上下文只按需展示/)).toBeVisible();
  resolveCount(Response.json({ total: 1 }));
  await waitFor(() => expect(screen.getByRole('status', { name: '分页信息' })).toHaveTextContent('共 1 条'));
});

it('筛选重置页码和缓存，旧筛选迟到的计数不能覆盖当前总页数', async () => {
  let resolveOldCount!: (response: Response) => void;
  let oldCountSignal: AbortSignal | undefined;
  vi.stubGlobal('fetch', vi.fn(async (url, init) => {
    const request = new URL(String(url), 'http://offline');
    const filtered = request.searchParams.get('session_id') === 'new-session';
    if (request.pathname.endsWith('/count')) {
      if (filtered) return Response.json({ total: 1 });
      oldCountSignal = init?.signal;
      return new Promise<Response>(resolve => { resolveOldCount = resolve; });
    }
    return Response.json({ items: [{ ...record, id: filtered ? 300 : Number(request.searchParams.get('page')) }],
      next_cursor: filtered ? null : 'next' });
  }));
  render(<CallRecords token="offline" />);
  const next = document.querySelector('.ant-pagination-next button') as HTMLElement;
  await waitFor(() => expect(next).toBeEnabled());
  fireEvent.click(next);
  await waitFor(() => expect(screen.getByText('#2')).toBeVisible());
  fireEvent.change(screen.getByLabelText('会话 ID'), { target: { value: 'new-session' } });
  fireEvent.click(screen.getByRole('button', { name: /筛\s*选/ }));
  await waitFor(() => expect(screen.getByText('#300')).toBeVisible());
  await waitFor(() => expect(screen.getByRole('status', { name: '分页信息' })).toHaveTextContent('共 1 条'));
  expect(screen.getByTitle('1')).toHaveClass('ant-pagination-item-active');
  expect(oldCountSignal?.aborted).toBe(true);
  await act(async () => resolveOldCount(Response.json({ total: 999 })));
  expect(screen.getByRole('status', { name: '分页信息' })).toHaveTextContent('共 1 条');
  expect(next).toBeDisabled();
});

it.each([
  ['conversation', 'archive:python'], ['system', 'decision:agent_mood'],
] as const)('%s 来源筛选同时请求第一页和筛选后的总数', async (category, source) => {
  const requests: URL[] = [];
  vi.stubGlobal('fetch', vi.fn(async url => {
    const request = new URL(String(url), 'http://offline');
    requests.push(request);
    const selected = request.searchParams.get('call_source') === source;
    return Response.json(request.pathname.endsWith('/count') ? { total: selected ? 1 : 20 }
      : { items: category === 'conversation' ? [record] : [], next_cursor: null });
  }));
  render(<CallRecords token="offline" category={category} />);
  const submit = screen.getByRole('button', { name: /筛\s*选/ });
  await waitFor(() => expect(submit).toBeEnabled());
  if (category === 'system') {
    await chooseSelect(screen.getByRole('combobox', { name: '来源' }), '心情决策');
  } else {
    expect(await screen.findByRole('cell', { name: 'python' })).toBeVisible();
    fireEvent.change(screen.getByRole('textbox', { name: '来源' }), { target: { value: 'python' } });
  }
  fireEvent.click(submit);
  await waitFor(() => expect(screen.getByRole('status', { name: '分页信息' })).toHaveTextContent('共 1 条'));
  const filtered = requests.filter(request => request.searchParams.get('call_source') === source);
  expect(filtered.some(request => request.pathname.endsWith('/count'))).toBe(true);
  expect(filtered.some(request => request.searchParams.get('page') === '1')).toBe(true);
});

it('Agent 调用来源显示触发并保留原始归档标识', async () => {
  const detail = { ...record, type: 'agent', source: 'python:agent_bot_agent_run' };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [detail], next_cursor: null } : detail)));
  render(<CallRecords token="offline" />);
  const source = await screen.findByRole('cell', { name: '触发' });
  expect(source).toHaveAttribute('title', detail.source);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('来源：触发 · 原始 ID：1')).toBeVisible());
  expect(dialog.getByTitle(detail.source)).toHaveTextContent('来源：触发');
});

it('系统调用列表和详情用独立名称显示心情决策', async () => {
  const detail = { ...record, call_origin: 'automatic_decision', decision_action: 'agent_mood' };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [detail], next_cursor: null } : detail)));
  render(<CallRecords token="offline" category="system" />);
  const button = await screen.findByRole('button', { name: '查看详情' });
  expect(within(button.closest('tr')!).getByText('心情决策')).toBeVisible();
  fireEvent.click(button);
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('调用来源：心情决策')).toBeVisible());
});

/** 失败的语境模型仍保留来源、真实模型和错误码，配置引用仅留在诊断 JSON。 */
it('系统调用列表和失败详情显示语境来源与实际模型', async () => {
  const detail = { ...record, status: 'failed', model: 'fast/model-v2',
    call_origin: 'automatic_decision', decision_action: 'memory_context', system_kind: 'command',
    request_context: {model: 'model:60', messages: [
      {role: 'system', content: '已归档的分类规则'},
      {role: 'assistant', content: '已归档的历史回复'},
      {role: 'user', content: record.content},
    ]}, data: {error_code: 'AI_TIMEOUT'} };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [detail], next_cursor: null } : detail)));
  render(<CallRecords token="offline" category="system" />);
  const button = await screen.findByRole('button', { name: '查看详情' });
  const row = within(button.closest('tr')!);
  expect(screen.getByRole('columnheader', {name: '来源'})).toBeVisible();
  expect(row.getByText('语境分类')).toBeVisible();
  expect(row.getByText('fast/model-v2')).toBeVisible();
  fireEvent.click(button);
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('调用来源：语境分类')).toBeVisible());
  expect(dialog.getByText('模型：fast/model-v2 · 测试供应商')).toBeVisible();
  expect(dialog.getByText('原调用失败：AI_TIMEOUT')).toBeVisible();
  const summary = dialog.getByText('执行轨迹');
  const details = summary.closest('details')!;
  const trace = within(details);
  expect(details).not.toHaveAttribute('open');
  fireEvent.click(summary);
  const list = trace.getByRole('list') as HTMLOListElement;
  expect(list.reversed).toBe(true);
  expect(list).not.toHaveAttribute('start');
  expect(list.firstElementChild).toHaveTextContent('调用结果：失败 · 20 ms · AI_TIMEOUT');
  expect(Array.from(details.querySelectorAll('li > details > summary'), item => item.textContent))
    .toEqual(['助手消息', '系统提示词']);
  expect(trace.getByText('已归档的分类规则')).not.toBeVisible();
  fireEvent.click(trace.getByText('系统提示词'));
  expect(trace.getByText('已归档的分类规则')).toBeVisible();
  expect(trace.getByText('调用结果：失败 · 20 ms · AI_TIMEOUT')).toBeVisible();
  expect(trace.queryByText(record.content)).not.toBeInTheDocument();
  expect(trace.queryByText(record.replay_context)).not.toBeInTheDocument();
  fireEvent.click(dialog.getByText('请求上下文'));
  expect(dialog.getByText(/model:60/)).toBeVisible();
  expect(dialog.queryByText(/所选模型/)).not.toBeInTheDocument();
});

it('独立自动发言决策显示业务来源而不是内部存储标识', async () => {
  const detail = { ...record, type: 'auto_speak', system_kind: 'auto_speak',
    call_origin: 'auto_speak', source: 'python:agent_bot_ai_session' };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [detail], next_cursor: null } : detail)));
  render(<CallRecords token="offline" category="system" />);
  const button = await screen.findByRole('button', { name: '查看详情' });
  const row = within(button.closest('tr')!);
  expect(row.getByText('独立自动发言决策')).toBeVisible();
  fireEvent.click(button);
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('调用来源：独立自动发言决策')).toBeVisible());
  expect(dialog.queryByText('调用来源：python:agent_bot_ai_session')).not.toBeInTheDocument();
});

it('同次调用详情保留原始失败和独立失败说明，不把说明成功显示为任务成功', async () => {
  const explanation = { ...record, id: 2, request_id: 'request-failure',
    system_kind: 'command',
    replay_context: '这次模型返回格式错误，原请求没有完成。',
    request_context: { messages: [{ role: 'user', content: '原始用户问题' }] },
    data: { call_origin: 'failure_explanation', parent_request_id: 'request' } };
  const detail = { ...record, status: 'failed', content: '原始用户问题',
    replay_context: '原模型不合协议的输出', data: { error_code: 'AI_RESPONSE_INVALID' },
    related_records: [explanation] };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? { total: 1 } : String(url).includes('?') ? { items: [detail], next_cursor: null } : detail)));
  render(<CallRecords token="offline" />);
  fireEvent.click(await screen.findByRole('button', { name: '查看详情' }));
  const dialog = within(await screen.findByRole('dialog', { name: '调用详情 #1' }));
  await waitFor(() => expect(dialog.getByText('原调用失败：AI_RESPONSE_INVALID')).toBeVisible());
  expect(dialog.getByText('原模型不合协议的输出')).toBeVisible();
  const related = within(dialog.getByRole('region', { name: '原调用与失败记录' }));
  expect(related.getByRole('heading', { name: '失败说明 #2' })).toBeVisible();
  expect(related.getByText('这次模型返回格式错误，原请求没有完成。')).toBeVisible();
  expect(related.getByText(/请求 ID：request-failure/)).toBeVisible();
  fireEvent.click(related.getByText('执行轨迹'));
  expect(related.getByText('调用结果：已完成 · 20 ms')).toBeVisible();
  const contextSummary = related.getByText('关联请求上下文');
  fireEvent.click(contextSummary);
  expect(within(contextSummary.closest('details')!).getByText(/原始用户问题/)).toBeVisible();
});

it('配置刷新拒绝请求后结束加载，显示明确提示并允许手动刷新', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({code: 'RUNTIME_REFRESHING',
    message: '配置正在更新，请稍后刷新页面'}, {status: 503})));
  render(<CallRecords token="offline" />);
  expect(await screen.findAllByText(/配置正在更新/)).toHaveLength(2);
  await waitFor(() => expect(screen.getByRole('button', {name: '刷新记录'})).toBeEnabled());
  expect(screen.queryByRole('status', {name: '正在加载记录'})).not.toBeInTheDocument();
  expect(screen.getByRole('status', {name: '分页信息'})).toHaveTextContent('总条数暂不可用');
});


it('记忆日志筛选只请求漏斗记录，并展示实际送审结果', async () => {
  const log = {...record, id: 41, type: 'unknown', system_kind: 'command',
    source: 'python:agent_bot_memory_log', call_origin: 'memory_funnel', model: null,
    data: {source_event_id: 'qq:101', request_id: 'qq-101', action: 'new', result: 'buffered',
      topic_id: 12, first_promotion: true, knowledge_queued: true},
  };
  const fetch = vi.fn(async url => {
    const request = new URL(String(url), 'http://offline');
    if (!request.search) return Response.json(log);
    const filtered = request.searchParams.get('system_kind') === 'memory_log';
    if (request.pathname.endsWith('/count')) return Response.json({total: filtered ? 1 : 0});
    return Response.json({items: filtered ? [log] : [], next_cursor: null});
  });
  vi.stubGlobal('fetch', fetch);
  render(<CallRecords token="offline" category="system" />);
  await chooseSelect(screen.getByRole('combobox', {name: '类型'}), /^记忆日志$/);
  const submit = screen.getByRole('button', {name: /^筛\s*选$/});
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  fireEvent.click(await screen.findByRole('button', {name: '查看详情'}));
  const dialog = within(await screen.findByRole('dialog', {name: '记忆日志 #41'}));
  await waitFor(() => expect(dialog.getByText('话题 #12 · 首次达标')).toBeVisible());
  expect(dialog.getByText('调用来源：记忆漏斗')).toBeVisible();
  expect(dialog.getByText('知识审核：已送审')).toBeVisible();
  const flow = within(dialog.getByRole('region', {name: '记忆处理流程'}));
  expect(flow.getByText(/已送审（不等于已收录）/)).toBeVisible();
  expect(flow.getAllByRole('listitem').map(node => node.querySelector('strong')?.textContent))
    .toEqual(['检查来源', '写入缓冲', '知识送审', '处理结果']);
  expect(dialog.queryByText('模型回复')).not.toBeInTheDocument();
  fireEvent.click(dialog.getByText('执行轨迹'));
  expect(dialog.getByText(/记忆漏斗处理：已完成/)).toBeVisible();
  expect(dialog.queryByText('未保存请求消息。')).not.toBeInTheDocument();
  expect(fetch.mock.calls.some(([url]) => String(url).includes('/count?')
    && String(url).includes('system_kind=memory_log'))).toBe(true);
});

it.each([true, false])('分类失败的流程停止在模型节点（有归档：%s）', async archived => {
  const child = {...record, id: 101470, status: 'failed', decision_action: 'memory_context',
    request_id: 'memory-context-qq-1', model: 'classification-model',
    data: {error_code: 'AI_RESPONSE_INVALID'},
  };
  const log = {...record, id: 101469, type: 'unknown', source: 'python:agent_bot_memory_log',
    status: 'failed', model: null,
    data: {stage: 'classification', classification_request_id: child.request_id,
      error_code: 'AI_RESPONSE_INVALID'},
    related_records: archived ? [child] : [],
  };
  vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/count?')
    ? {total: 1} : String(url).includes('?') ? {items: [log], next_cursor: null} : log)));
  render(<CallRecords token="offline" category="system" />);
  fireEvent.click(await screen.findByRole('button', {name: '查看详情'}));
  const flow = within(await screen.findByRole('region', {name: '记忆处理流程'}));
  const nodes = flow.getAllByRole('listitem');
  expect(nodes.map(node => node.querySelector('strong')?.textContent)).toEqual([
    '检查来源', archived ? '语境分类 #101470' : '语境分类', '处理结果',
  ]);
  if (!archived) {
    expect(nodes[1]).toHaveTextContent('无可核实的模型归档');
    return;
  }
  const childNode = within(nodes[1]);
  expect(nodes[1]).toHaveTextContent('classification-model · 失败 · AI_RESPONSE_INVALID');
  const summary = childNode.getByText('语境分类 #101470').closest('summary')!;
  expect(summary.parentElement).not.toHaveAttribute('open');
  fireEvent.click(summary);
  await waitFor(() => expect(summary.parentElement).toHaveAttribute('open'));
  expect(childNode.getByText('输入正文')).toBeVisible();
  expect(screen.queryByRole('region', {name: '原调用与失败记录'})).not.toBeInTheDocument();
});
