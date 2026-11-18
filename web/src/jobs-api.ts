import { ApiClient } from './api';

export interface ScheduledJob {
  id: string; prompt: string; status: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  bot_id: string; sender_id: string; session_id: string; scene: string; group_id: string | null;
  agent_code: string | null; model: string; error_code: string | null; run_at: string;
  created_at: string; started_at: string | null; completed_at: string | null; delivered_at: string | null;
  schedule_id: string | null; repeat_interval_seconds: number | null; repeat_enabled: boolean;
  mention_target_id: string | null; execution_count?: number; pending_count?: number;
  last_execution_id?: string; last_execution_status?: string;
}
export interface JobDetail {
  job: { id?: string; prompt: string; result: string | null; status: string; errorCode: string | null;
    scheduleId: string | null; repeatIntervalSeconds: number | null; repeatEnabled: boolean;
    mentionTargetId: string | null };
  delivered_at: string | null;
  next_run_at?: string | null;
  attempts: { job_id: string; status: string; started_at: string;
    completed_at: string | null; error_code: string | null }[];
  history?: { id: string; status: string; run_at: string; created_at: string;
    started_at: string | null; completed_at: string | null; delivered_at: string | null;
    result: string | null; error_code: string | null }[];
}

/** 管理接口只查看和取消已有定时任务，不授予网页模型或工具执行权。 */
export class JobsApi extends ApiClient {
  /** 分页和状态筛选均交由数据库完成。 */
  jobs(page: number, limit: number, status: string, signal?: AbortSignal) {
    const query = new URLSearchParams({ page: String(page), limit: String(limit) });
    if (status) query.set('status', status);
    return this.request<{ items: ScheduledJob[]; total: number }>(`jobs?${query}`, 'GET', undefined, signal);
  }
  /** 查看历史不改变任务或投递状态。 */
  detail(id: string, signal?: AbortSignal) { return this.request<JobDetail>(`jobs/${id}`, 'GET', undefined, signal); }
  /** 所见状态参与取消校验，失败不能假装取消成功。 */
  cancel(job: ScheduledJob) { return this.request(`jobs/${job.id}/cancel`, 'POST', { expected_status: job.status }); }
}
