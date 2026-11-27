import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PersonStatePanel } from './PersonState';

/** 共享档案保持相同，切换 Agent 立即移除旧心情并展示新分数。 */
it('随 Agent 切换显示独立心情', async () => {
  const fetchState = vi.fn(async (url: string) => Response.json({
    profile: '喜欢种花', mood: url.endsWith('agent_id=1') ? 80 : url.endsWith('agent_id=2') ? 0 : 65,
  }));
  vi.stubGlobal('fetch', fetchState);
  const view = render(<PersonStatePanel token="offline" agentId={1}>
    {(mood, profile) => <>{mood}{profile}</>}
  </PersonStatePanel>);
  const high = await screen.findByRole('progressbar', { name: '当前心情', value: { now: 80 } });
  expect(high).toBeVisible();
  expect(high.textContent).toBe('');
  expect(screen.getByText('80 / 100')).toHaveTextContent('活跃 80 / 100');
  expect(screen.getByRole('complementary', { name: '当前心情' })).toHaveTextContent(/抑郁\s*活跃/);
  expect(high.querySelector('.ant-progress-bg')).toHaveStyle({ background: '#24836b' });
  view.rerender(<PersonStatePanel token="offline" agentId={2}>
    {(mood, profile) => <>{mood}{profile}</>}
  </PersonStatePanel>);
  expect(screen.queryByRole('progressbar', { value: { now: 80 } })).not.toBeInTheDocument();
  expect(screen.queryByText('80 / 100')).not.toBeInTheDocument();
  const low = await screen.findByRole('progressbar', { name: '当前心情', value: { now: 0 } });
  expect(screen.getByText('0 / 100')).toHaveTextContent('抑郁 0 / 100');
  expect(low.querySelector('.ant-progress-bg')).toHaveStyle({ background: '#d64550' });
  view.rerender(<PersonStatePanel token="offline" agentId={3}>
    {(mood, profile) => <>{mood}{profile}</>}
  </PersonStatePanel>);
  const mid = await screen.findByRole('progressbar', { name: '当前心情', value: { now: 65 } });
  expect(screen.getByText('65 / 100')).toHaveTextContent('平平常常 65 / 100');
  expect(mid.querySelector('.ant-progress-bg')).toHaveStyle({ background: '#b86b15' });
  expect(screen.getByText('喜欢种花')).toBeVisible();
});
