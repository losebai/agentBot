import { ConfigProvider, theme } from 'antd';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { AgentToolSteps } from './AgentToolSteps';
import type { RunStep } from '../agent-types';

function expandTrace() {
  fireEvent.click(screen.getByText('执行轨迹'));
}

it('五种轨迹角色颜色互不相同，并随浅色和深色主题切换', () => {
  const trace = <AgentToolSteps steps={[]} />;
  const view = render(<ConfigProvider theme={{ algorithm: theme.defaultAlgorithm }}>{trace}</ConfigProvider>);
  const properties = ['user', 'assistant', 'model', 'tool', 'secondary'];
  const palette = () => {
    const style = screen.getByRole('region', {name: '按轮执行详情'}).style;
    return properties.map(role => style.getPropertyValue(`--trace-${role}`));
  };
  const light = palette();
  view.rerender(<ConfigProvider theme={{ algorithm: theme.darkAlgorithm }}>{trace}</ConfigProvider>);
  const dark = palette();
  for (const colors of [light, dark]) {
    expect(colors).not.toContain('');
    expect(new Set(colors).size).toBe(properties.length);
  }
  expect(dark.every((color, index) => color !== light[index])).toBe(true);
});

it('按调用 ID 配对入参和返回，两个同名工具不会相互覆盖', () => {
  const common = { execution_id: 'a'.repeat(32), turn: 1, tool: 'lookup', duration_ms: 10, summary: '' };
  const steps = [
    { ...common, sequence: 1, call_id: 'c1', kind: 'tool_start', status: 'started', arguments: { city: '上海' }, result: null },
    { ...common, sequence: 2, call_id: 'c1', kind: 'tool_result', status: 'completed', arguments: { city: '上海' }, result: { content: '{"temperature":23}', is_error: false } },
    { ...common, sequence: 3, call_id: 'c2', kind: 'tool_start', status: 'started', arguments: { city: '北京' }, result: null },
    { ...common, sequence: 4, call_id: 'c2', kind: 'tool_result', status: 'failed', arguments: { city: '北京' }, result: { content: '服务拒绝请求', is_error: true } },
  ] as RunStep[];
  render(<AgentToolSteps steps={steps} />);
  expandTrace();
  fireEvent.click(screen.getByText(/^第 1 轮/));
  const [newer, older] = screen.getAllByText('lookup');
  fireEvent.click(older);
  const shanghai = within(older.closest('details')!);
  expect(shanghai.getByText(/"city": "上海"/)).toBeVisible();
  expect(shanghai.getByText(/"temperature": 23/)).toBeVisible();
  expect(shanghai.getByText('调用 ID：c1')).toBeVisible();
  expect(newer.closest('details')).not.toHaveAttribute('open');
  fireEvent.click(newer);
  const beijing = within(newer.closest('details')!);
  expect(beijing.getByText(/"city": "北京"/)).toBeVisible();
  expect(beijing.getByText('服务拒绝请求')).toBeVisible();
  expect(beijing.getByText('调用 ID：c2')).toBeVisible();
});

it('历史未保存或工具未返回时明确显示缺失，不制造空对象返回', () => {
  render(<AgentToolSteps steps={[{ execution_id: 'a'.repeat(32), sequence: 1, turn: 1,
    tool: 'old', call_id: 'legacy', kind: 'tool_result', status: 'unknown', summary: '', duration_ms: 0,
    arguments: null, result: null }]} />);
  expandTrace();
  fireEvent.click(screen.getByText('第 1 轮'));
  expect(screen.getByText(/未记录可读的思考过程/)).toBeVisible();
  fireEvent.click(screen.getByText('old'));
  expect(screen.getByText('未保存入参')).toBeVisible();
  expect(screen.getByText('未记录返回值')).toBeVisible();
});

it('预检失败明确展示工具未执行、错误字段与规则，同批跳过不会显示成功', () => {
  render(<AgentToolSteps steps={[{
    execution_id: 'a'.repeat(32), sequence: 4, turn: 3, kind: 'tool_result', tool: 'web_search',
    call_id: 'invalid', status: 'failed', duration_ms: 0, summary: 'AGENT_TOOL_ARGUMENTS_INVALID',
    arguments: {numResults: 99}, result: {phase: 'validation', executed: false,
      validation_errors: [{field: 'numResults', rule: 'maximum', message: '不能大于 5'}]},
  }, {
    execution_id: 'a'.repeat(32), sequence: 5, turn: 3, kind: 'tool_result', tool: 'read_url',
    call_id: 'skipped', status: 'failed', duration_ms: 0, summary: 'AGENT_TOOL_BATCH_REJECTED',
    result: {phase: 'validation', executed: false, validation_errors: []},
  }]} />);
  expandTrace();
  fireEvent.click(screen.getByText(/^第 3 轮/));
  expect(screen.getByText(/参数校验失败/)).toBeVisible();
  expect(screen.getByText(/同批取消/)).toBeVisible();
  fireEvent.click(screen.getByText('web_search'));
  fireEvent.click(screen.getByText('read_url'));
  expect(screen.getAllByText(/工具未执行/)).toHaveLength(2);
  expect(screen.getByText('numResults · maximum：不能大于 5')).toBeVisible();
  expect(screen.queryByText(/已完成/)).not.toBeInTheDocument();
});

it('按轮展示思考和工具，并保留没有思考或工具的最终回复正文', () => {
  render(<AgentToolSteps steps={[{
    execution_id: 'a'.repeat(32), sequence: 1, turn: 2, kind: 'model_end', tool: null,
    call_id: null, status: 'completed', duration_ms: 0, summary: '', arguments: null,
    result: { thinking: '先核对工具返回，再组织答案。' },
  }, {
    execution_id: 'a'.repeat(32), sequence: 2, turn: 2, kind: 'tool_start', tool: 'lookup',
    call_id: 'c1', status: 'started', duration_ms: 0, summary: '', arguments: {city: '上海'}, result: null,
  }, {
    execution_id: 'a'.repeat(32), sequence: 3, turn: 2, kind: 'tool_result', tool: 'lookup',
    call_id: 'c1', status: 'completed', duration_ms: 10, summary: '', arguments: {city: '上海'},
    result: {content: '晴', is_error: false},
  }, {
    execution_id: 'a'.repeat(32), sequence: 4, turn: 3, kind: 'model_start', tool: null,
    call_id: null, status: 'started', duration_ms: 0, summary: '',
  }, {
    execution_id: 'a'.repeat(32), sequence: 5, turn: 3, kind: 'model_end', tool: null,
    call_id: null, status: 'completed', duration_ms: 0, summary: '',
    result: { content: '这是工具执行后的最终回答。' },
  }]} />);
  expandTrace();
  const list = screen.getAllByRole('list')[0] as HTMLOListElement;
  expect(list.reversed).toBe(true);
  expect(list).not.toHaveAttribute('start');
  expect(list.children[0]).toHaveTextContent('第 3 轮');
  expect(list.children[1]).toHaveTextContent('第 2 轮');
  const summary = screen.getByText(/^第 2 轮/);
  const round = summary.closest('details');
  expect(round).not.toHaveAttribute('open');
  fireEvent.click(summary);
  fireEvent.click(within(round!).getByText('模型输出'));
  expect(within(round!).getByText('思考过程')).toBeVisible();
  expect(within(round!).getByText('先核对工具返回，再组织答案。')).toBeVisible();
  expect(screen.getByText(/^第 3 轮/).closest('details')).not.toHaveAttribute('open');
  // 最终轮只有正文时也必须有输出节点，不能误标为工具调用前的说明。
  fireEvent.click(screen.getByText('第 3 轮'));
  const finalRound = within(screen.getByRole('list', {name: '第 3 轮轨迹'}));
  fireEvent.click(finalRound.getByText('模型输出'));
  expect(finalRound.getByText('回复正文')).toBeVisible();
  expect(finalRound.getByText('这是工具执行后的最终回答。', {selector: 'pre'})).toBeVisible();
  expect(finalRound.getByText('本轮未记录可读的思考过程。')).toBeVisible();
  expect(finalRound.queryByText('工具调用前的模型说明')).not.toBeInTheDocument();
  fireEvent.click(summary);
  expect(round).not.toHaveAttribute('open');
});

it('乱序事件倒序展示，工具合并后保留在发起位置', () => {
  render(<AgentToolSteps steps={[{
    execution_id: 'a'.repeat(32), sequence: 6, turn: 1, kind: 'tool_result', tool: 'lookup',
    call_id: 'c1', status: 'completed', duration_ms: 15, summary: '', result: {content: '晴'},
  }, {
    execution_id: 'a'.repeat(32), sequence: 3, turn: 1, kind: 'model_end', tool: null,
    call_id: null, status: 'completed', duration_ms: 0, summary: '', arguments: null,
    result: {thinking: '先检查状态。'},
  }, {
    execution_id: 'a'.repeat(32), sequence: 5, turn: 1, kind: 'warning', tool: null,
    call_id: null, status: 'unknown', duration_ms: 0, summary: '上下文提示', arguments: null,
    result: null,
  }, {
    execution_id: 'a'.repeat(32), sequence: 4, turn: 1, kind: 'tool_start', tool: 'lookup',
    call_id: 'c1', status: 'started', duration_ms: 0, summary: '', arguments: {city: '上海'}, result: null,
  }]} />);
  expandTrace();
  fireEvent.click(screen.getByText('第 1 轮'));
  const list = screen.getByRole('list', {name: '第 1 轮轨迹'}) as HTMLOListElement;
  expect(list.reversed).toBe(true);
  expect(list).not.toHaveAttribute('start');
  const lane = within(list);
  const nodes = lane.getAllByRole('listitem');
  expect(nodes).toHaveLength(3);
  expect(nodes[0]).toHaveTextContent('系统警告');
  expect(nodes[1]).toHaveTextContent('工具lookup');
  expect(nodes[1]).toHaveTextContent('已完成 · 15 ms');
  expect(nodes[2]).toHaveTextContent('模型输出');
  fireEvent.click(lane.getByText('lookup'));
  expect(within(nodes[1]).getByText(/"city": "上海"/)).toBeVisible();
  expect(within(nodes[1]).getByText('晴')).toBeVisible();
});
