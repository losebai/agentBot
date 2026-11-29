import type { BotInfo, ChatMessage, ChatResponse, ComfyStatus, DeadLetterClearResult, DeadLetterStatus, JsonValue, NapCatAccount, NapCatConnectionPatch, NapCatLogin, NapCatProfilePatch, NapCatStatus, PluginInfo, ServiceStatus, SettingsSnapshot } from './types';
import { readChatEvents } from './stream';
import type { BilibiliQr, BilibiliStatus } from './components/BilibiliPlugin';
import type { BilibiliPublicationPage } from './components/BilibiliPublications';
import { displayModel } from './model-display';

export class ApiFailure extends Error {
  constructor(message: string, public status: number, public code: string, public requestId?: string) {
    super(message);
  }
}

export class ApiClient {
  constructor(protected token: string) {}

  /** 工作台由浏览器附带 Cookie；只有显式凭据才发送 Bearer 认证头。 */
  protected authHeaders(credential = this.token): Record<string, string> {
    return credential ? { Authorization: `Bearer ${credential}` } : {};
  }

  /** 普通管理请求与登录请求共享错误解析。 */
  protected async request<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal, credential?: string): Promise<T> {
    const response = await fetch(`/api/v1/${path}`, {
      method,
      headers: { ...this.authHeaders(credential), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      signal,
    });
    if (response.status === 204) return undefined as T;
    const value = await response.json();
    if (!response.ok) throw new ApiFailure(value.message || '服务请求失败', response.status, value.code, value.request_id);
    return value as T;
  }

  /** 查询登录模式及当前 Cookie 剩余时长，不读取任何凭据。 */
  auth(signal?: AbortSignal) { return this.request<{ password_required: boolean; session_expires_in?: number }>('auth', 'GET', undefined, signal); }
  /** 密码只用于此次登录请求，不保存在管理客户端上。 */
  login(password: string) { return this.request<void>('auth', 'POST', undefined, undefined, password); }
  /** 由后端清除 HttpOnly Cookie。 */
  logout() { return this.request<void>('auth', 'DELETE'); }
  /** 概览按北京时间日期区间读取，取消旧请求以阻止过期统计覆盖新筛选。 */
  status(signal?: AbortSignal, range?: { start_date: string; end_date: string }) {
    const query = range ? `?${new URLSearchParams(range)}` : '';
    return this.request<ServiceStatus>(`status${query}`, 'GET', undefined, signal);
  }
  /** 真实 QQ 连接来自适配器，不能用 NapCat 进程状态替代。 */
  bots(signal?: AbortSignal) { return this.request<BotInfo[]>('bots', 'GET', undefined, signal); }
  /** 只读观察所属托管实例，不触发程序启动或重启。 */
  napcatStatus(signal?: AbortSignal) { return this.request<NapCatStatus>('napcat/status', 'GET', undefined, signal); }
  /** 读取 QQ 配置与桌面扫码能力，不回填密钥。 */
  napcatPlugin(signal?: AbortSignal) {
    return this.request<{ available: boolean; plugin_enabled: boolean; status: NapCatStatus; webui_port?: number | null; accounts?: NapCatAccount[] | null; startup_revision?: string | null; websocket_token_read_only?: boolean; connection_read_only?: boolean }>('napcat/plugin', 'GET', undefined, signal);
  }
  /** 读取总管理中已登记的多 QQ 实例，查询不会启动进程。 */
  napcatAccounts(signal?: AbortSignal) { return this.request<NapCatAccount[]>('napcat/accounts', 'GET', undefined, signal); }
  /** 外部 WS 不提交 QQ 号，由后端查询登录身份；扫码账号仍显式指定 QQ。 */
  addNapcatAccount(account_id: string | undefined, name: string, startup_revision: string, websocket_token?: string, connection?: NapCatConnectionPatch) {
    return this.request<NapCatAccount>('napcat/accounts', 'POST', { account_id, name, startup_revision, websocket_token, ...connection });
  }
  /** 地址、协议与密钥绑定同一 QQ 保存，不能提交其他账号的未编辑值。 */
  updateNapcatAccountConnection(account_id: string, changes: NapCatConnectionPatch, startup_revision: string) {
    return this.request<NapCatAccount>(`napcat/accounts/${encodeURIComponent(account_id)}/connection`, 'PATCH', { ...changes, startup_revision });
  }
  /** 卡片保存只包含已编辑字段，地址与密钥保持 QQ 归属。 */
  updateNapcatAccountProfile(account_id: string, changes: NapCatProfilePatch, startup_revision: string) {
    return this.request<NapCatAccount>(`napcat/accounts/${encodeURIComponent(account_id)}`, 'PATCH', { ...changes, startup_revision });
  }
  /** 删除账号和连接配置需要版本校验，不能误删其他窗口的修改。 */
  deleteNapcatAccount(account_id: string, startup_revision: string) {
    return this.request<{ deleted: boolean; account_id: string }>(`napcat/accounts/${encodeURIComponent(account_id)}`, 'DELETE', { startup_revision });
  }
  /** 掉线后明确重建所属扫码实例，避免复用已失效的二维码。 */
  reloginNapcatAccount(account_id: string) {
    return this.request<NapCatAccount>(`napcat/accounts/${encodeURIComponent(account_id)}/relogin`, 'POST', {});
  }
  /** 只提交目标账号的新密钥；响应不会回填秘密。 */
  updateNapcatAccountToken(account_id: string, websocket_token: string, startup_revision: string) {
    return this.request<NapCatAccount>(`napcat/accounts/${encodeURIComponent(account_id)}/token`, 'PATCH', { websocket_token, startup_revision });
  }
  /** 启动指定 QQ 的所属 NapCat 实例。 */
  startNapcatAccount(account_id: string) { return this.request<NapCatAccount>(`napcat/accounts/${encodeURIComponent(account_id)}/start`, 'POST', {}); }
  /** 显式把旧账号准备为本机扫码接入，端口、地址和密钥由后端管理。 */
  prepareNapcatAccountScan(account_id: string, startup_revision: string) {
    return this.request<NapCatAccount>(`napcat/accounts/${encodeURIComponent(account_id)}/scan`, 'POST', { startup_revision });
  }
  /** 用户显式启动所属 NapCat，不修改静态配置或重启后端。 */
  startNapcat() { return this.request<NapCatStatus>('napcat/start', 'POST', {}); }
  /** 只读探测 ComfyUI 服务，页面离开时取消读取。 */
  comfyStatus(signal?: AbortSignal) { return this.request<ComfyStatus>('comfy/status', 'GET', undefined, signal); }
  /** 只提交启动意图，实际解释器、目录和参数由后端有效配置决定。 */
  startComfy() { return this.request<ComfyStatus>('comfy/start', 'POST', {}); }
  /** 读取所属实例当前扫码状态，页面离开时取消，不更换已有二维码。 */
  napcatLogin(signal?: AbortSignal) { return this.request<NapCatLogin>('napcat/login', 'POST', {}, signal); }
  /** 用户显式换码，旧二维码不再保留在页面。 */
  refreshNapcatLogin(signal?: AbortSignal) { return this.request<NapCatLogin>('napcat/login/refresh', 'POST', {}, signal); }
  /** 读取指定 QQ 的扫码状态，不把二维码放入 URL。 */
  napcatAccountLogin(account_id: string, signal?: AbortSignal) {
    return this.request<NapCatLogin>(`napcat/accounts/${encodeURIComponent(account_id)}/login`, 'POST', {}, signal);
  }
  /** 仅用户点击刷新时更换指定 QQ 的二维码。 */
  refreshNapcatAccountLogin(account_id: string, signal?: AbortSignal) {
    return this.request<NapCatLogin>(`napcat/accounts/${encodeURIComponent(account_id)}/login/refresh`, 'POST', {}, signal);
  }
  /** 桌面读取密钥并构造 URL，交给默认浏览器，不接受页面传入地址。 */
  openNapcatAdmin() { return this.request<{ accepted: boolean }>('napcat/admin', 'POST', {}); }
  /** 页面卸载时取消读取，避免过期响应覆盖插件草稿。 */
  settings(signal?: AbortSignal) { return this.request<SettingsSnapshot>('settings', 'GET', undefined, signal); }
  /** 只读查询运行中的 QQ 队列；离开维护区时取消等待。 */
  deadLetters(signal?: AbortSignal) { return this.request<DeadLetterStatus>('queues/dead-letters', 'GET', undefined, signal); }
  /** 仅清除死信记录，复用管理认证与错误处理，不提交任何配置。 */
  clearDeadLetters(signal?: AbortSignal) { return this.request<DeadLetterClearResult>('queues/dead-letters', 'DELETE', undefined, signal); }
  /** 插件目录返回已保存选择及当前进程状态，不触发平台连接。 */
  plugins(signal?: AbortSignal) { return this.request<PluginInfo[]>('plugins', 'GET', undefined, signal); }
  /** 每次实际检查当前 B 站账号，不返回凭据。 */
  bilibiliStatus(signal?: AbortSignal) { return this.request<BilibiliStatus>('bilibili/status', 'GET', undefined, signal); }
  /** 新二维码替换旧扫码会话。 */
  bilibiliGenerateQr(signal?: AbortSignal) { return this.request<BilibiliQr>('bilibili/login/qr', 'POST', {}, signal); }
  /** 轮询本地会话 ID，平台扫码 key 仅留在后端。 */
  bilibiliPollQr(id: string, signal?: AbortSignal) { return this.request<Pick<BilibiliQr, 'status'>>(`bilibili/login/qr/${encodeURIComponent(id)}`, 'GET', undefined, signal); }
  /** 清除本地授权，不声称其他设备退出。 */
  bilibiliClearLogin() { return this.request<{ cleared: boolean }>('bilibili/login', 'DELETE'); }
  /** 当前登录账号的本地投稿记录，未知结果与已提交记录分开展示。 */
  bilibiliPublications(page: number, signal?: AbortSignal) {
    return this.request<BilibiliPublicationPage>(`bilibili/publications?page=${page}`, 'GET', undefined, signal);
  }
  /** 多张图文只提交同一会话的图片 ID，请求号固定到一次发布意图。 */
  bilibiliPublishDynamic(body: { text: string; image_asset_ids: string[]; session_id: string; request_id: string }) {
    return this.request<{ dynamic_id: string; url: string; status: string }>('bilibili/dynamics', 'POST', body);
  }
  /** 运行草稿使用数据库版本；包含静态修改时另传启动文件版本防止覆盖外部编辑。 */
  updateSettings(expected_revision: number, values: Record<string, JsonValue>, startup_revision?: string | null) {
    return this.request<SettingsSnapshot>('settings', 'PATCH', { expected_revision, values,
      ...(startup_revision === undefined ? {} : { startup_revision }) });
  }
  chat(prompt: string, session_id: string, messages: ChatMessage[], model?: string, signal?: AbortSignal) {
    return this.request<ChatResponse>('chat', 'POST', { prompt, session_id, messages, ...(model ? {model} : {}) }, signal);
  }
  async *streamChat(body: {prompt: string; session_id: string; messages: ChatMessage[]; model?: string}, signal: AbortSignal) {
    const response = await fetch('/api/v1/chat/stream', {method: 'POST', signal,
      headers: {...this.authHeaders(), 'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    if (!response.ok) { const value = await response.json(); throw new ApiFailure(value.message || '对话请求失败', response.status, value.code, value.request_id); }
    yield* readChatEvents(response, signal);
  }
}

export function errorMessage(error: unknown): string {
  // API 和流式模型错误可以带目录引用；页面仅显示可读的失败信息。
  return error instanceof Error ? displayModel(error.message) : '服务请求失败';
}
