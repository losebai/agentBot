import { Alert, Button } from 'antd';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiClient, ApiFailure, errorMessage } from '../api';
import { MediaApi } from '../media-api';
import type { MediaAsset } from '../media-types';
import { MediaUpload } from './MediaUpload';

const imageTypes = ['image/png', 'image/jpeg'];

/** 管理端显式提交一组有序图片，结果未知时保留请求号并停止再次提交。 */
export function BilibiliDynamicForm({ api, token, onPublished }: {
  api: ApiClient; token: string; onPublished: () => void;
}) {
  const media = useMemo(() => new MediaApi(token), [token]);
  const [session, setSession] = useState(() => crypto.randomUUID());
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [text, setText] = useState('');
  const [images, setImages] = useState<MediaAsset[]>([]);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [error, setError] = useState('');
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  /** 成功后开启新会话；已提交的远端请求不会因为离开页面而自动重试。 */
  async function publish() {
    if (submitting || uploading || unknown || !text.trim() || !images.length) return;
    setSubmitting(true); setError('');
    try {
      await api.bilibiliPublishDynamic({ text: text.trim(), image_asset_ids: images.map(item => item.id),
        session_id: session, request_id: requestId });
      if (mounted.current) {
        setSession(crypto.randomUUID()); setRequestId(crypto.randomUUID()); setText('');
        setImages([]); onPublished();
      }
    } catch (failure) {
      if (mounted.current) {
        setError(errorMessage(failure));
        // 仅外部写入结果未知或已有占位时禁止重发；登录失效等错误允许原请求重试。
        if (failure instanceof ApiFailure && ['BILIBILI_RESULT_UNKNOWN',
          'BILIBILI_OPERATION_PENDING'].includes(failure.code)) setUnknown(true);
      }
    } finally {
      if (mounted.current) setSubmitting(false);
    }
  }

  return <section className="bilibili-dynamic-form" aria-label="发布图文动态">
    <p>填写正文并按顺序添加 1 至 9 张 PNG/JPEG 图片，发布后请在 B站核对审核状态。</p>
    <label htmlFor="bilibili-dynamic-text">动态正文</label>
    <textarea id="bilibili-dynamic-text" value={text} maxLength={2000} rows={5}
      disabled={submitting || unknown} onChange={event => setText(event.target.value)} />
    <MediaUpload key={session} api={media} sessionId={session} maximumCount={9}
      label="添加图文图片" imageTypes={imageTypes} hint="按选择顺序发布；单张不超过 10 MiB，合计不超过 20 MiB。"
      disabled={submitting || unknown} onChange={setImages} onBusyChange={setUploading} />
    {error && <Alert className="notice" type={unknown ? 'warning' : 'error'} showIcon message={error} />}
    {unknown && <p>提交结果未知，请先在 B站核对；当前草稿不可再次提交。</p>}
    <Button type="primary" loading={submitting} disabled={uploading || unknown || !text.trim() || !images.length}
      onClick={() => void publish()}>发布图文</Button>
  </section>;
}
