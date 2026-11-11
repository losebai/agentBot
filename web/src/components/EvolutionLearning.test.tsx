import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { EvolutionApi } from '../evolution-api';
import { EvolutionLearning } from './EvolutionLearning';

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

const item = { id: 5, create_time: '2026-11-10T12:00:00', type: 'ordinary', source: 'offline',
  call_status: 'completed', review: { status: 'accepted', reason: '可复用的事务处理方法', knowledge_id: 8 } };

it('显示已收录来源及原因，切页沿用服务端筛选后的总数', async () => {
  const learning = vi.spyOn(EvolutionApi.prototype, 'learning').mockImplementation(async (_signal, page) => ({
    enabled: true, paused: false, total: 11, summary: { accepted: 11 },
    items: page === 2 ? [{ ...item, id: 1, review: { ...item.review, reason: '来源具有通用性' } }] : [item],
  }));
  render(<EvolutionLearning token="offline" />);
  const region = screen.getByRole('region', { name: '知识学习记录' });
  expect(await within(region).findByText('可复用的事务处理方法')).toBeVisible();
  expect(within(region).getByText('知识 #8')).toBeVisible();
  expect(within(region).getByRole('status', { name: '分页信息' })).toHaveTextContent('共 11 条');
  expect(within(region).queryByText('判断状态')).not.toBeInTheDocument();
  expect(within(region).getByRole('region', { name: '已收录知识记录' })).toHaveAttribute('tabindex', '0');
  fireEvent.click(within(region).getByTitle('Next Page'));
  expect(await within(region).findByText('来源具有通用性')).toBeVisible();
  expect(learning).toHaveBeenLastCalledWith(expect.any(AbortSignal), 2, 10);
});

it('关闭或暂停时显示设置说明和空状态，只展示已收录统计', async () => {
  vi.spyOn(EvolutionApi.prototype, 'learning').mockResolvedValue({
    enabled: false, paused: true, total: 0, summary: {}, items: [],
  });
  render(<EvolutionLearning token="offline" />);
  expect(await screen.findByText(/知识收录判断未开启/)).toBeVisible();
  expect(screen.getByText(/主动行动总暂停中/)).toBeVisible();
  expect(screen.getByText('暂无已收录的知识学习记录。')).toBeVisible();
  expect(screen.queryByText(/等待判断|不收录|判断失败/)).not.toBeInTheDocument();
});

it('后台结果定时只读刷新，离开页面取消请求且停止轮询', async () => {
  vi.useFakeTimers();
  const learning = vi.spyOn(EvolutionApi.prototype, 'learning').mockResolvedValue({
    enabled: true, paused: false, total: 0, summary: { accepted: 0 }, items: [],
  });
  const view = render(<EvolutionLearning token="offline" />);
  await act(async () => { await Promise.resolve(); });
  expect(learning).toHaveBeenCalledTimes(1);
  expect(screen.getByText('暂无已收录的知识学习记录。')).toBeVisible();
  learning.mockResolvedValue({ enabled: true, paused: false, total: 1, summary: { accepted: 1 },
    items: [{ ...item, review: { ...item.review, reason: '可复用方法' } }],
  });
  await act(async () => { vi.advanceTimersByTime(10000); });
  expect(screen.getByText('可复用方法')).toBeVisible();
  expect(learning).toHaveBeenCalledTimes(2);
  const signal = learning.mock.calls[1][0];
  view.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => { vi.advanceTimersByTime(20000); });
  expect(learning).toHaveBeenCalledTimes(2);
});
