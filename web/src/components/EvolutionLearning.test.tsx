import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { EvolutionApi } from '../evolution-api';
import { EvolutionLearning } from './EvolutionLearning';

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

const item = { id: 5, create_time: '2026-11-10T12:00:00', type: 'ordinary', source: 'offline',
  call_status: 'completed', review: { status: 'rejected', reason: '内容只有个人偏好' } };

it('没有习惯画像也显示未收录及失败原因，切页仍只读来源记录', async () => {
  const learning = vi.spyOn(EvolutionApi.prototype, 'learning').mockImplementation(async (_signal, page) => ({
    enabled: true, paused: false, total: 11, summary: { rejected: 10, failed: 1 },
    items: page === 2 ? [{ ...item, id: 1, review: { status: 'failed', reason: 'AI_TIMEOUT' } }] : [item],
  }));
  render(<EvolutionLearning token="offline" />);
  const region = screen.getByRole('region', { name: '知识学习记录' });
  expect(await within(region).findByText('内容只有个人偏好')).toBeVisible();
  expect(within(region).getByText(/已收录 0 · 不收录 10 · 判断失败 1/)).toBeVisible();
  fireEvent.click(within(region).getByTitle('Next Page'));
  expect(await within(region).findByText('AI_TIMEOUT')).toBeVisible();
  expect(learning).toHaveBeenLastCalledWith(expect.any(AbortSignal), 2, 10);
});

it('关闭开关时说明零记录条件，不把运行时长当成知识学习成功', async () => {
  vi.spyOn(EvolutionApi.prototype, 'learning').mockResolvedValue({
    enabled: false, paused: true, total: 0, summary: {}, items: [],
  });
  render(<EvolutionLearning token="offline" />);
  expect(await screen.findByText(/知识收录判断未开启/)).toBeVisible();
  expect(screen.getByText(/主动行动总暂停中/)).toBeVisible();
  expect(screen.getByText(/运行时长本身不会生成知识/)).toBeVisible();
});

it('后台结果定时只读刷新，离开页面取消请求且停止轮询', async () => {
  vi.useFakeTimers();
  const learning = vi.spyOn(EvolutionApi.prototype, 'learning').mockResolvedValue({
    enabled: true, paused: false, total: 1, summary: { pending: 1 },
    items: [{ ...item, review: { status: 'pending', reason: '' } }],
  });
  const view = render(<EvolutionLearning token="offline" />);
  await act(async () => { await Promise.resolve(); });
  expect(learning).toHaveBeenCalledTimes(1);
  learning.mockResolvedValue({ enabled: true, paused: false, total: 1, summary: { accepted: 1 },
    items: [{ ...item, review: { status: 'accepted', reason: '可复用方法' } }],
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
