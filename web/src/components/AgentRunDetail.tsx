import { Tag } from 'antd';
import { useEffect, useRef, useState } from 'react';
import type { AgentApi } from '../agent-api';
import type { RunDetail, RunStep } from '../agent-types';
import { errorMessage } from '../api';
import { MediaAttachment } from './MediaAttachment';
import { DetailDialog } from './DetailDialog';
import { AgentToolSteps } from './AgentToolSteps';
import { RecordPagination } from './RecordPagination';
import { displayModel } from '../model-display';

export const runNames={running:'运行中',completed:'已完成',failed:'失败',cancelled:'已取消'};
/** 弹窗读取工具入参与返回值，保留模型步骤；关闭时取消请求并卸载附件。 */
export function AgentRunDetail({api,id,recordSteps,recordContext,onClose}: {
  api: AgentApi; id: string; recordSteps?: RunStep[]; recordContext?: unknown; onClose: () => void;
}) {
  const [detail,setDetail]=useState<RunDetail>(),[steps,setSteps]=useState<RunStep[]>([]),[total,setTotal]=useState(0),[pageNumber,setPageNumber]=useState(1),[pageSize,setPageSize]=useState(10),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const controller=useRef<AbortController>();
  useEffect(() => {
    const abort = new AbortController();
    controller.current = abort; setBusy(true); setError('');
    const run = detail ? Promise.resolve(detail) : api.getRun(id, abort.signal);
    // 会话详情已有完整步骤，复用它以免分页拆开同一个工具的开始和返回事件。
    const page = recordSteps === undefined ? api.stepPage(id, pageNumber, pageSize, abort.signal) : undefined;
    Promise.all([run, page]).then(([value, stepPage]) => {
      if (abort.signal.aborted) return;
      setDetail(value);
      if (stepPage) {
        setSteps(stepPage.items); setTotal(stepPage.total);
        const last = Math.max(1, Math.ceil(stepPage.total / pageSize));
        if (pageNumber > last) setPageNumber(last);
      }
    }).catch(error => { if (!abort.signal.aborted) setError(errorMessage(error)); })
      .finally(() => { if (!abort.signal.aborted) setBusy(false); });
    return () => abort.abort();
  }, [api, id, pageNumber, pageSize, recordSteps]);
  return <DetailDialog title="Agent 执行详情" loading={busy&&!detail} error={error} onClose={()=>{controller.current?.abort();onClose();}}>{detail&&<>
    <p>执行标识：{id}</p><p>状态：<Tag>{runNames[detail.status]}</Tag>{detail.error_code}</p>
    {detail.status==='running'&&<p>运行中记录可能来自尚未结束或服务中断的请求，请结合服务状态确认。</p>}
    <h3>执行轨迹</h3>
    <AgentToolSteps steps={recordSteps ?? steps} prompt={detail.prompt} requestContext={recordContext}
      response={detail.status === 'failed' && detail.content ? displayModel(detail.content) : detail.content} />
    {recordSteps === undefined && <RecordPagination current={pageNumber} pageSize={pageSize} total={total} loading={busy} hasNext={pageNumber*pageSize<total} onChange={(number,size)=>{setPageNumber(number);setPageSize(size);}}/>}
    {(detail.attachments??[]).map(asset=><MediaAttachment key={asset.id} api={api.media} asset={asset}/>)}
  </>}</DetailDialog>;
}
