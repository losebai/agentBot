import { Alert, Button, Empty, Spin, Tag } from 'antd';
import { useEffect, useState } from 'react';
import { ApiClient, errorMessage } from '../api';

export interface BilibiliPublicationPage {
  page: number; page_size: number; total: number;
  items: Array<{ kind: 'dynamic' | 'video'; status: 'pending' | 'completed'; created_at: number;
    result: { dynamic_id?: string; aid?: number; bvid?: string; url?: string } | null;
    publication?: { text?: string; title?: string; image_count?: number } | null }>;
}

/** 仅在打开记录页时读取当前登录账号的本地投稿，不把待确认操作标为成功。 */
export function BilibiliPublications({ api }: { api: ApiClient }) {
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [records, setRecords] = useState<BilibiliPublicationPage>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    api.bilibiliPublications(page, controller.signal).then(value => {
      if (!controller.signal.aborted) setRecords(value);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(errorMessage(failure));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [api, page, revision]);

  return <section className="bilibili-publications" aria-label="B站发布记录">
    <div className="bilibili-record-heading"><p>本地记录包含通过本站提交的图文与视频；平台审核与其他设备发布的内容请以 B站为准。</p>
      <Button disabled={loading} onClick={() => setRevision(value => value + 1)}>刷新记录</Button></div>
    {error && <Alert className="notice" type="error" showIcon message={error} />}
    {loading ? <div className="loading"><Spin /></div> : !error && <>
      {!records?.items.length ? <Empty description="当前账号暂无发布记录" /> : <div className="bilibili-record-list">
        {records.items.map((item, index) => {
          // 跳转地址只由已完成操作的合法平台 ID 构造，不信任数据库中的任意 URL。
          const id = item.kind === 'dynamic' ? item.result?.dynamic_id : item.result?.bvid;
          const url = item.status === 'completed' && typeof id === 'string'
            && (item.kind === 'dynamic' ? /^[1-9][0-9]{0,29}$/.test(id) : /^BV[0-9A-Za-z]{10}$/.test(id))
            ? item.kind === 'dynamic' ? `https://t.bilibili.com/${id}` : `https://www.bilibili.com/video/${id}` : undefined;
          return <article className="bilibili-record" key={`${item.created_at}-${index}`}>
            <div><strong>{item.kind === 'dynamic' ? '图文动态' : '视频投稿'}</strong>
              <span>{new Date(item.created_at * 1000).toLocaleString('zh-CN')}</span>
              {item.publication?.image_count && <span>{item.publication.image_count} 张图片</span>}
              {(item.publication?.text || item.publication?.title) && <span className="bilibili-record-summary">
                {item.publication.text || item.publication.title}</span>}</div>
            <div><Tag color={item.status === 'completed' ? 'green' : 'orange'}>
              {item.status === 'completed' ? '已提交' : '结果待核对'}</Tag>
              {url && <a href={url} target="_blank" rel="noopener noreferrer">查看 {id}</a>}</div>
          </article>;
        })}
      </div>}
      <div className="bilibili-record-pagination"><span>共 {records?.total ?? 0} 条 · 第 {page} 页</span>
        <Button disabled={page === 1} onClick={() => setPage(value => value - 1)}>上一页</Button>
        <Button disabled={!records || page * records.page_size >= records.total}
          onClick={() => setPage(value => value + 1)}>下一页</Button></div>
    </>}
  </section>;
}
