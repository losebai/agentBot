import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { AutonomyApi } from '../autonomy-api';
import type { TaskExperience } from '../autonomy-api';
import { AutonomyExperiences } from './AutonomyExperiences';

const item: TaskExperience = {
  source_task_id: 'a'.repeat(32), source_goal: '整理部署资料', source_status: 'succeeded',
  revision: 1, status: 'candidate', applicability: '部署资料整理',
  method: ['先核对资料来源'], caution: '不能推测缺失信息', evidence_excerpt: '已核对来源',
  completed: 1, failed: 0,
};

it('经验保持待验证，人工反馈绑定版本且冲突不自动覆盖', async () => {
  const api = new AutonomyApi('offline');
  vi.spyOn(api, 'experiences').mockResolvedValue([item]);
  const decide = vi.spyOn(api, 'decideExperience').mockRejectedValueOnce(new Error('版本已变化'));
  render(<AutonomyExperiences api={api} id="alice" />);
  expect(await screen.findByText('待验证')).toBeVisible();
  expect(screen.getByText('已核对来源')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '确认有用' }));
  await waitFor(() => expect(decide).toHaveBeenCalledWith('alice', item, 'useful', expect.any(AbortSignal)));
  expect(await screen.findByText('版本已变化')).toBeVisible();
  expect(screen.getByText('待验证')).toBeVisible();
  expect(decide).toHaveBeenCalledTimes(1);
});

it('停用后可重新试用，切换身份取消旧响应避免内容串用', async () => {
  const api = new AutonomyApi('offline');
  const read = vi.spyOn(api, 'experiences').mockResolvedValueOnce([item]);
  let complete!: (value: TaskExperience) => void;
  const decide = vi.spyOn(api, 'decideExperience').mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  const view = render(<AutonomyExperiences api={api} id="alice" />);
  await screen.findByText('待验证');
  fireEvent.click(screen.getByRole('button', { name: '停用经验' }));
  await waitFor(() => expect(decide).toHaveBeenCalledTimes(1));
  read.mockResolvedValue([]);
  view.rerender(<AutonomyExperiences api={api} id="bob" />);
  await act(async () => complete({ ...item, status: 'retired', revision: 2 }));
  expect(decide.mock.calls[0][3]?.aborted).toBe(true);
  await waitFor(() => expect(screen.queryByText('部署资料整理')).toBeNull());
});
