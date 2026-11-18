import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiClient } from '../api';
import { MediaApi } from '../media-api';
import { BilibiliDynamicForm } from './BilibiliDynamicForm';
import { BilibiliPublications } from './BilibiliPublications';

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('多张图文按选择顺序上传并用同一会话与请求号提交一次', async () => {
  const upload = vi.spyOn(MediaApi.prototype, 'upload').mockImplementation(async file => ({
    id: file.name === 'one.png' ? 'a'.repeat(32) : 'b'.repeat(32),
    purpose: 'input', mime_type: file.type, size_bytes: 10, sha256: '', status: 'ready',
    created_at: '', expires_at: '',
  }));
  const fetcher = vi.fn(async () => Response.json({ dynamic_id: '123', status: 'submitted' }));
  vi.stubGlobal('fetch', fetcher);
  const done = vi.fn();
  render(<BilibiliDynamicForm api={new ApiClient('offline')} token="offline" onPublished={done} />);
  fireEvent.change(screen.getByLabelText('动态正文'), { target: { value: '两张图片' } });
  fireEvent.change(screen.getByLabelText('添加图文图片'), { target: { files: [
    new File(['one'], 'one.png', { type: 'image/png' }),
    new File(['two'], 'two.jpg', { type: 'image/jpeg' }),
  ] } });
  await waitFor(() => expect(screen.getByText('two.jpg · 已上传')).toBeVisible());
  fireEvent.click(screen.getByRole('button', { name: '发布图文' }));
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
  expect(upload).toHaveBeenCalledTimes(2);
  expect(fetcher).toHaveBeenCalledTimes(1);
  const [url, options] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
  expect(url).toBe('/api/v1/bilibili/dynamics');
  expect(JSON.parse(String(options.body))).toEqual({ text: '两张图片',
    image_asset_ids: ['a'.repeat(32), 'b'.repeat(32)],
    session_id: expect.any(String), request_id: expect.any(String) });
});

it('结果未知时停止提交，保留已经上传的图片供用户核对', async () => {
  vi.spyOn(MediaApi.prototype, 'upload').mockResolvedValue({
    id: 'a'.repeat(32), purpose: 'input', mime_type: 'image/png', size_bytes: 10,
    sha256: '', status: 'ready', created_at: '', expires_at: '',
  });
  const fetcher = vi.fn(async () => Response.json({ code: 'BILIBILI_RESULT_UNKNOWN',
    message: '请先在B站核对' }, { status: 409 }));
  vi.stubGlobal('fetch', fetcher);
  render(<BilibiliDynamicForm api={new ApiClient('offline')} token="offline" onPublished={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('动态正文'), { target: { value: '待核对' } });
  fireEvent.change(screen.getByLabelText('添加图文图片'), { target: { files: [
    new File(['one'], 'one.png', { type: 'image/png' }),
  ] } });
  await screen.findByText('one.png · 已上传');
  fireEvent.click(screen.getByRole('button', { name: '发布图文' }));
  expect(await screen.findByText('当前草稿不可再次提交。', { exact: false })).toBeVisible();
  expect(screen.getByRole('button', { name: '发布图文' })).toBeDisabled();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('发布记录区分成功与结果未知，分页只由当前页面请求读取', async () => {
  const fetcher = vi.fn(async (url: string) => Response.json({ page: Number(new URL(url, 'http://offline').searchParams.get('page')),
    page_size: 2, total: 3, items: String(url).includes('page=2') ? [{
      kind: 'video', status: 'completed', created_at: 1700000002,
      result: { bvid: 'BV17x411w7KC' }, publication: { title: '离线视频' },
    }] : [{ kind: 'dynamic', status: 'completed', created_at: 1700000000,
      result: { dynamic_id: '123' }, publication: { text: '两张图片', image_count: 2 } },
    { kind: 'video', status: 'pending', created_at: 1700000001,
      result: null }] }));
  vi.stubGlobal('fetch', fetcher);
  render(<BilibiliPublications api={new ApiClient('offline')} />);
  expect(await screen.findByRole('link', { name: '查看 123' })).toHaveAttribute('href', 'https://t.bilibili.com/123');
  expect(screen.getByText('结果待核对')).toBeVisible();
  expect(screen.getByText('两张图片')).toBeVisible();
  expect(screen.getByText('2 张图片')).toBeVisible();
  expect(screen.getAllByRole('link')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  expect(await screen.findByRole('link', { name: '查看 BV17x411w7KC' })).toHaveAttribute('href',
    'https://www.bilibili.com/video/BV17x411w7KC');
  expect(screen.getByText('离线视频')).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(2);
});
