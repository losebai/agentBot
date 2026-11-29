import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PersonStatePanel } from './PersonState';

/** 共享档案保持相同，切换 Agent 立即移除旧心情并展示新分数。 */
it('随 Agent 切换显示独立心情', async () => {
  const fetchState = vi.fn(async (url: string) => Response.json({
    profile: [{ name: '小林', entries: ['喜欢种花'] }],
    mood: url.endsWith('agent_id=1') ? 80 : url.endsWith('agent_id=2') ? 0 : 65,
  }));
  vi.stubGlobal('fetch', fetchState);
  const view = render(<PersonStatePanel token="offline" agentId={1}>
    {(mood, profile) => <>{mood}{profile}</>}
  </PersonStatePanel>);
  const high = await screen.findByRole('progressbar', { name: '当前心情', value: { now: 80 } });
  expect(high).toBeVisible();
  expect(high.textContent).toBe('');
  expect(screen.getByText('80').parentElement).toHaveTextContent('80 / 100');
  expect(high).toHaveAttribute('aria-valuetext', '活跃，80 / 100');
  expect(screen.getByRole('complementary', { name: '当前心情' })).toHaveTextContent(/抑郁\s*活跃/);
  view.rerender(<PersonStatePanel token="offline" agentId={2}>
    {(mood, profile) => <>{mood}{profile}</>}
  </PersonStatePanel>);
  expect(screen.queryByRole('progressbar', { value: { now: 80 } })).not.toBeInTheDocument();
  expect(screen.queryByText('80')).not.toBeInTheDocument();
  const low = await screen.findByRole('progressbar', { name: '当前心情', value: { now: 0 } });
  expect(screen.getByText('0').parentElement).toHaveTextContent('0 / 100');
  expect(low).toHaveAttribute('aria-valuetext', '抑郁，0 / 100');
  view.rerender(<PersonStatePanel token="offline" agentId={3}>
    {(mood, profile) => <>{mood}{profile}</>}
  </PersonStatePanel>);
  const mid = await screen.findByRole('progressbar', { name: '当前心情', value: { now: 65 } });
  expect(screen.getByText('65').parentElement).toHaveTextContent('65 / 100');
  expect(screen.getByText('平平常常')).toBeVisible();
  expect(mid).toHaveAttribute('aria-valuetext', '平平常常，65 / 100');
  expect(screen.getByText('喜欢种花')).toBeVisible();
});

/** 默认可看首项；切换人物只替换右栏，不触发心情或档案重读。 */
it('点击人物后只展示所选人物的整理条目', async () => {
  const fetchState = vi.fn(async () => Response.json({ profile: [
    { name: '小林', entries: ['喜欢种花', '养了一只猫'] },
    { name: '小周', entries: ['在学书法'] },
  ], mood: null }));
  vi.stubGlobal('fetch', fetchState);
  render(<PersonStatePanel token="offline" agentId={null}>
    {(_mood, profile) => profile}
  </PersonStatePanel>);
  const people = await screen.findByRole('list', { name: '人物列表' });
  expect(within(people).getByRole('button', { name: '小林', pressed: true })).toBeVisible();
  const first = within(screen.getByRole('list', { name: '小林的档案条目' }));
  expect(first.getAllByRole('listitem').map(entry => entry.textContent)).toEqual(['喜欢种花', '养了一只猫']);
  expect(screen.queryByText('在学书法')).not.toBeInTheDocument();
  fireEvent.click(within(people).getByRole('button', { name: '小周' }));
  expect(within(people).getByRole('button', { name: '小周', pressed: true })).toBeVisible();
  expect(within(screen.getByRole('list', { name: '小周的档案条目' })).getByRole('listitem')).toHaveTextContent('在学书法');
  expect(screen.queryByText('喜欢种花')).not.toBeInTheDocument();
  expect(fetchState).toHaveBeenCalledTimes(1);
});

/** 无效响应应报告读取失败，不能冒充空档案或中断页面。 */
it('档案响应缺少列表时显示格式错误', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ mood: null })));
  render(<PersonStatePanel token="offline" agentId={null}>
    {(_mood, profile) => profile}
  </PersonStatePanel>);
  expect(await screen.findByRole('alert')).toHaveTextContent('人物档案响应格式无效。');
  expect(screen.queryByText('暂无人物档案。')).not.toBeInTheDocument();
});
