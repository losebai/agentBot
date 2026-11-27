import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PersonStatePanel } from './PersonState';

/** 共享档案保持相同，切换 Agent 立即移除旧心情并展示新分数。 */
it('随 Agent 切换显示独立心情', async () => {
  const fetchState = vi.fn(async (url: string) => Response.json({
    profile: '喜欢种花', mood: url.endsWith('agent_id=1') ? 80 : 0,
  }));
  vi.stubGlobal('fetch', fetchState);
  const view = render(<PersonStatePanel token="offline" agentId={1} />);
  expect(await screen.findByText('80 / 100')).toBeVisible();
  view.rerender(<PersonStatePanel token="offline" agentId={2} />);
  expect(screen.queryByText('80 / 100')).toBeNull();
  expect(await screen.findByText('0 / 100')).toBeVisible();
  expect(screen.getByText('喜欢种花')).toBeVisible();
});
