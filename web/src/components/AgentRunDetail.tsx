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
import { MarkdownRenderer } from './MarkdownRenderer';

export const runNames={running:'运行中',completed:'已完成',failed:'失败',cancelled:'已取消'};
/** 独立执行详情保留附件，并分页读取已归档步骤。 */
export function AgentRunDetail({api,id,onClose}: {api: AgentApi; id: string; onClose: () => void}) {
  const [detail,setDetail]=useState<RunDetail>(),[steps,setSteps]=useState<RunStep[]>([]),[total,setTotal]=useState(0),[pageNumber,setPageNumber]=useState(1),[pageSize,setPageSize]=useState(10),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const controller=useRef<AbortController>();
  useEffect(() => {
    const abort = new AbortController();
    controller.current = abort; setBusy(true); setError('');
    const run = detail ? Promise.resolve(detail) : api.getRun(id, abort.signal);
    Promise.all([run, api.stepPage(id, pageNumber, pageSize, abort.signal)]).then(([value, stepPage]) => {
      if (abort.signal.aborted) return;
      setDetail(value);
      setSteps(stepPage.items); setTotal(stepPage.total);
      const last = Math.max(1, Math.ceil(stepPage.total / pageSize));
      if (pageNumber > last) setPageNumber(last);
    }).catch(error => { if (!abort.signal.aborted) setError(errorMessage(error)); })
      .finally(() => { if (!abort.signal.aborted) setBusy(false); });
    return () => abort.abort();
  }, [api, id, pageNumber, pageSize]);
  return <DetailDialog title="Agent 执行详情" loading={busy&&!detail} error={error} onClose={()=>{controller.current?.abort();onClose();}}>{detail&&<>
      <p>执行标识：{id}</p><p>状态：<Tag>{runNames[detail.status]}</Tag>{detail.error_code}</p>
      {detail.status==='running'&&<p>运行中记录可能来自尚未结束或服务中断的请求，请结合服务状态确认。</p>}
      <h3>当前输入提示词</h3><pre>{detail.prompt}</pre>
      <h3>模型输出</h3><MarkdownRenderer content={detail.status === 'failed' ? displayModel(detail.content) : detail.content} />
      <AgentToolSteps steps={steps} />
      <RecordPagination current={pageNumber} pageSize={pageSize} total={total} loading={busy} hasNext={pageNumber*pageSize<total} onChange={(number,size)=>{setPageNumber(number);setPageSize(size);}}/>
      {detail.attachments?.map(asset=><MediaAttachment key={asset.id} api={api.media} asset={asset}/>)}
  </>}</DetailDialog>;
}
