import type { EvolutionCheck, EvolutionResearch } from './evolution-api';
import { ApiClient } from './api';

export type Action = 'plan' | 'recall' | 'draft' | 'consolidate' | 'review' | 'report' | 'reflect';
export interface PersistentIdentity { name: string; role: string; style: string; relationships: string; boundaries: string }
export interface AutonomyPolicy {
  experience_learning?: boolean;
  paused: boolean; self_cycle_enabled?: boolean; self_intent_discovery?: boolean; self_reflection_interval_seconds?: number; agent_code?: string | null; allowed_tools?: ('read_url' | 'knowledge_search')[]; model: string; allowed_actions: Action[]; discover_tasks: boolean;
  auto_consolidate: boolean; auto_correct: boolean; notify_qq: boolean;
  max_model_calls_per_day: number; daily_cost_limit: number; input_cost_per_million: number | null;
  output_cost_per_million: number | null; max_attempts: number; min_report_interval_seconds: number;
  max_reports_per_day: number; quiet_start_hour: number; quiet_end_hour: number; episode_retention_days: number;
}
export interface LocalOwner { channel: 'local'; agent_key: string; participant_id: string; session_id: string }
export interface LegacyOwner { channel?: 'qq'; bot_id: string; session_id: string; sender_id: string; scene: 'private' | 'group'; group_id: string | null }
export type AutonomyOwner = LocalOwner | LegacyOwner;
/** 按渠道展示参与者，独立身份不需要平台号码。 */
export function participant(owner: AutonomyOwner) { return owner.channel === 'local' ? owner.participant_id : owner.sender_id; }
export interface Profile {
  id: string; revision: number; identity: PersistentIdentity; policy: AutonomyPolicy;
  owner: AutonomyOwner;
  state: { current_goal: string; current_task: string | null; activity: string; emotion: string; recent_errors: string[]; latest_reflection?: string; reflection_focus?: string; uncertainties?: string[]; next_intent?: string; last_reflection_at?: string | null };
  usage: { model_calls?: number; reserved_cost?: number; reports?: number };
}
export interface AutonomousTask {
  id: string; revision: number; request_id?: string; goal: string; status: string; cursor: number; attempts: number;
  next_run_at?: string;
  created_at?: string; completed_at?: string | null;
  steps: { action: Action; text: string; tags: string[] }[]; outputs: unknown[]; error_code: string | null; kind?: string;
  reflection_context?: ReflectionContext;
  reflection_setup?: { identity: PersistentIdentity; agent_role: string; agent_personality: string; habits: string };
  reflection_result?: { outcome: 'sleep' | 'task_created' | 'intent_disabled' | 'decision_denied' | 'awaiting_user'; task_id: string | null; next_wake_at: string };
}
/** 历史详情只展示实际送入模型的资料，不以当前查询结果补造当时上下文。 */
export interface ReflectionContext {
  observed_at: string;
  state?: { latest_reflection: string; reflection_focus: string; next_intent: string; recent_errors: string[] };
  experience_sources?: { task_id: string; goal: string; status: string; evidence: string; attempted_steps: { action: Action; text: string }[] }[];
  recent_events?: { id: string; text: string; source: string; occurred_at: string; truncated?: boolean }[];
  recent_memory?: { id: number; content: string; kind: string; topic: string; tags: string[] }[];
  conversation?: { role: string; content: string }[];
  open_intents?: { id: string; goal: string; status: string; cursor: number; steps: number; error_code: string | null }[];
  recent_results?: { task_id: string; goal: string; status: string; evidence: string }[];
}
export interface MemoryProposal {
  id: string; revision: number; status: string; episode_id: string;
  document: { fact: { content: string; excerpt: string; kind: string; correction_id?: number | null;
    expected_revision?: number | null; duplicate_id?: number | null }; result: unknown; approved: boolean };
}
export interface AuditEntry { id: string; kind: string; created_at: string; subject_id: string | null; document_json: unknown }
export interface ConversationEntry {
  id: string; created_at: string; source_expired: boolean; task: AutonomousTask | null;
  episode: { id: string; text: string; source: 'self_report' | 'third_party'; occurred_at: string; summary: string | null } | null;
}
export interface ConversationPage { items: ConversationEntry[]; next_before: string | null }

export interface TaskExperience {
  source_task_id: string; source_goal: string; source_status: string; revision: number;
  applicability: string; method: string[]; caution: string; evidence_excerpt: string;
  status: 'candidate' | 'confirmed' | 'retired'; completed: number; failed: number;
}

/** 持续身份接口只提交有界数据和审核意图，页面不能调用系统命令或控制进程。 */
export class AutonomyApi extends ApiClient {
  /** 经验有独立来源校验，不从身份快照直接读取过期内容。 */
  experiences(id: string, signal?: AbortSignal) { return this.request<TaskExperience[]>(`autonomy/profiles/${id}/experiences`, 'GET', undefined, signal); }
  /** 反馈绑定经验版本，确认有效、停用或重新试用都留下审计。 */
  decideExperience(id: string, item: TaskExperience, decision: 'useful' | 'retire' | 'retest', signal?: AbortSignal) {
    return this.request<TaskExperience>(`autonomy/profiles/${id}/experiences/${item.source_task_id}/decision`, 'POST', { expected_revision: item.revision, decision }, signal);
  }
  /** 单页使用稳定主键游标，调用者显式加载下一页。 */
  profiles(after = '', signal?: AbortSignal) { return this.request<Profile[]>(`autonomy/profiles?limit=50&after=${after}`, 'GET', undefined, signal); }
  /** 只创建明确绑定，默认保持宿主暂停。 */
  create(body: { owner: Profile['owner']; identity?: PersistentIdentity; policy?: Partial<AutonomyPolicy> }) { return this.request<Profile>('autonomy/profiles', 'POST', body); }
  /** 按所见版本保存身份、策略或状态，绝不自行重试陈旧覆盖。 */
  update(profile: Profile, changes: Partial<Pick<Profile, 'identity' | 'policy' | 'state'>> & { confirm_agent_binding?: boolean }) {
    return this.request<Profile>(`autonomy/profiles/${profile.id}`, 'PATCH', { expected_revision: profile.revision, ...changes });
  }
  /** 紧急暂停无需读取版本；全局入口暂停当前命名空间全部身份。 */
  pause(id?: string) { return this.request<void>(id ? `autonomy/profiles/${id}/pause` : 'autonomy/pause', 'POST'); }
  /** 查看已保存的自我演讲，不触发模型调用。 */
  reflection(id: string, signal?: AbortSignal) { return this.request<{ state: Profile['state']; context: unknown }>(`autonomy/profiles/${id}/reflection`, 'GET', undefined, signal); }
  /** 提前唤醒下一轮循环，实际行动仍由后台 worker 和策略裁定。 */
  wake(id: string) { return this.request<void>(`autonomy/profiles/${id}/wake`, 'POST'); }
  /** 任务按服务端页码查询，只加载当前页并返回该身份的总条数。 */
  taskPage(id: string, page = 1, limit = 10, signal?: AbortSignal) { return this.request<{ items: AutonomousTask[]; total: number }>(`autonomy/profiles/${id}/tasks?page=${page}&limit=${limit}`, 'GET', undefined, signal); }
  /** 自动任务汇总仍可按原游标读取，避免与页码查询混用。 */
  tasks(id: string, after = '', signal?: AbortSignal) { return this.request<AutonomousTask[]>(`autonomy/profiles/${id}/tasks?limit=50&after=${after}`, 'GET', undefined, signal); }
  /** 创建持久目标，不在网页中启动执行器。 */
  createTask(id: string, goal: string, run_at: string | null) { return this.request<AutonomousTask>(`autonomy/profiles/${id}/tasks`, 'POST', { request_id: crypto.randomUUID(), goal, run_at }); }
  /** 计划审核绑定当前版本，取消后迟到执行结果会被数据库拒绝。 */
  decideTask(id: string, task: AutonomousTask, approve: boolean) { return this.request(`autonomy/profiles/${id}/tasks/${task.id}/decision`, 'POST', { expected_revision: task.revision, approve }); }
  /** 原始事件由管理员确认来源，模型摘要不能通过此接口伪造事件。 */
  ingest(id: string, text: string, task_requested: boolean, source: string) { return this.request(`autonomy/profiles/${id}/events`, 'POST', { event_id: crypto.randomUUID(), occurred_at: new Date().toISOString(), text, task_requested, source }); }
  /** 返回待审和已处理结论，事实正文与证据分开。 */
  proposals(id: string, after = '', signal?: AbortSignal) { return this.request<MemoryProposal[]>(`autonomy/profiles/${id}/proposals?limit=50&after=${after}`, 'GET', undefined, signal); }
  /** 提案审批不扩大事实作用域，也不跳过原事实版本校验。 */
  decideProposal(id: string, item: MemoryProposal, approve: boolean) { return this.request(`autonomy/profiles/${id}/proposals/${item.id}/decision`, 'POST', { expected_revision: item.revision, approve }); }
  /** 分层检索会核对授权和有效期，摘要保持独立标识。 */
  memories(id: string, query: string, signal?: AbortSignal) { return this.request<Record<string, unknown[]>>(`autonomy/profiles/${id}/memories?query=${encodeURIComponent(query)}`, 'GET', undefined, signal); }
  /** 审计不可在页面删除，分页游标由服务端提供。 */
  audit(id: string, before = '', signal?: AbortSignal) { return this.request<{ items: AuditEntry[]; next_before: string | null }>(`autonomy/profiles/${id}/audit?limit=50${before ? `&before=${before}` : ''}`, 'GET', undefined, signal); }
  /** 从创建审计恢复对话目录，当前步骤和投递状态始终来自持久记录。 */
  conversations(id: string, before = '', signal?: AbortSignal) { return this.request<ConversationPage>(`autonomy/profiles/${id}/conversations?limit=20${before ? `&before=${encodeURIComponent(before)}` : ''}`, 'GET', undefined, signal); }
  /** 独立网页消息只入队，后台执行器继续处理并持久化回复。 */
  send(id: string, text: string, requestId: string) { return this.request<AutonomousTask>(`autonomy/profiles/${id}/messages`, 'POST', { request_id: requestId, text }); }
  /** 状态刷新仅查询已保存画像，不登记证据或触发演进。 */
  evolutionStatus(id: string, signal?: AbortSignal) { return this.request<{ research: EvolutionResearch | null; check?: EvolutionCheck | null }>(`autonomy/profiles/${id}/evolution`, 'GET', undefined, signal); }
  /** 独立身份自动定位自身演进画像，页面不能指定其他参与者的画像。 */
  evolution(id: string, signal?: AbortSignal) { return this.request<{ research: EvolutionResearch | null }>(`autonomy/profiles/${id}/evolution/research`, 'POST', undefined, signal); }
  advanceEvolution(id: string, value: EvolutionResearch) { return this.request(`autonomy/profiles/${id}/evolution`, 'POST', { expected_revision: value.revision, preview_key: value.preview_key }); }
  /** 固定机制验收只使用临时库，不调用付费模型。 */
  evaluate(id: string) { return this.request<Record<string, unknown>>(`autonomy/profiles/${id}/evaluate`, 'POST'); }
}
