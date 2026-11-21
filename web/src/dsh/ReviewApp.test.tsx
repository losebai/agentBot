import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import ReviewApp from './ReviewApp';

const item = {
  id: '0123456789abcdef0123456789abcdef', summary: '<script>外部提案</script>',
  source: 'dsh', status: 'pending_review', decision_note: null, verification: null,
};
const proposals = '/dsh/manage/v1/proposals';

afterEach(() => vi.unstubAllGlobals());

it('登录失败不会显示提案或处置操作', async () => {
  const fetchMock = vi.fn(async () => Response.json({}, { status: 401 }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReviewApp />);
  fireEvent.change(screen.getByLabelText('taobot 管理员密码'), { target: { value: 'invalid' } });
  fireEvent.click(screen.getByRole('button', { name: '登录审查' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('管理员密码无效');
  expect(screen.queryByRole('heading', { name: '最近提案' })).not.toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('提案以纯文本展示，确认后只登记审查决定', async () => {
  const fetchMock = vi.fn(async (_url: string, init: RequestInit) => init.method === 'POST'
    ? Response.json({ proposal: { ...item, status: 'accepted' } })
    : Response.json({ items: [item] }));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(<ReviewApp />);
  expect(fetchMock).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('taobot 管理员密码'), { target: { value: 'offline-admin' } });
  fireEvent.click(screen.getByRole('button', { name: '登录审查' }));
  expect(await screen.findByText(item.summary)).toBeVisible();
  expect(container.querySelector('script')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '接受提案' }));
  expect(fetchMock).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '确认接受提案' }));
  expect(await screen.findByText('已接受 · DSH')).toBeVisible();
  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(fetchMock).toHaveBeenLastCalledWith(`${proposals}/${item.id}/decision`, expect.objectContaining({
    method: 'POST', mode: 'same-origin', redirect: 'error', body: JSON.stringify({ decision: 'accept' }),
    headers: { Authorization: 'Bearer offline-admin', 'Content-Type': 'application/json' },
  }));
  fireEvent.click(screen.getByRole('button', { name: '退出审查' }));
  expect(screen.queryByText(item.summary)).not.toBeInTheDocument();
  expect(screen.getByLabelText('taobot 管理员密码')).toHaveValue('');
});
