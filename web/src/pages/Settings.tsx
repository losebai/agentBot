import { ChoiceSelect } from '../components/ChoiceSelect';
import { Alert, Button, Collapse, Empty, Input, Spin, Switch, Tabs, Tag } from 'antd';
import { ReloadOutlined, SaveOutlined, SearchOutlined } from '@ant-design/icons';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { ApiClient, errorMessage } from '../api';
import type { JsonValue, SettingField, SettingsSnapshot } from '../types';
import { ComfyWorkflows } from './ComfyWorkflows';
import { QueueMaintenance } from './QueueMaintenance';
import { modelSettingNames, SettingsModelSelect, useSettingsModels } from '../components/SettingsModelSelect';
import { SettingsAgentSelect } from '../components/SettingsAgentSelect';
import { useRunningPlugins } from '../plugin-runtime';
import { quickSettingGroups, quickSettingNames } from './quick-settings';
import { restartNotice } from '../restartFields';

// 分类仅改变展示，共享同一草稿与版本；按字段用途归类，不用描述文本猜测。
const categories = [
  { key: 'quick', label: '快速设置', description: '集中修改常用模型、提示词、功能开关与访问权限，保存后同步到对应分类。' },
  { key: 'decision', label: '自动决策', description: '统一判断是否自动回复、主动发言、执行任务、归纳记忆、反思和吸取经验。选择独立模型并开启后热更新。' },
  { key: 'basic', label: '基础设置', description: '服务资源、会话与其他基础配置。' },
  { key: 'llm', label: 'LLM设置', description: '模型、Agent、推理、图片理解与生成和提示词。' },
  { key: 'memory', label: '记忆设置', description: '会话心智记忆、标签记忆、历史保留、自动压缩和向量检索。' },
  { key: 'qq', label: 'QQ', description: 'OneBot 接入、机器人名称、账号与访问权限。' },
  { key: 'reply', label: '自动回复设置', description: '关键词回复、回复限制、群聊上下文、主动发言与定时任务。' },
  { key: 'games', label: '游戏资讯设置', description: '永劫无间账号凭据、服务器、赛季与查询限制。' },
  { key: 'comfy', label: 'Comfy', description: '本地 ComfyUI 连接和工作流。' },
  { key: 'stickers', label: '表情包设置', description: '图库上传识图模型、自定义识图要求与识图超时。' },
  { key: 'gpt_sovits', label: 'GPT-SoVITS', description: '固定参考音色、语言、语速、输出目录和请求限制。' },
] as const;
type Category = typeof categories[number]['key'];
const pluginCategoryKeys = new Set<Category>(['qq', 'games', 'comfy', 'stickers', 'gpt_sovits']);
// null 仅表示显式清除可空密钥，空字符串仍是表单输入或静态密钥的保留操作。
type DraftValue = string | boolean | null;
const llmSettingNames = new Set([
  'chat_system_prompt', 'chat_mcp_services',
  'chat_image_recognition_enabled', 'chat_max_images_per_message',
]);
const qqSettingNames = new Set([
  'nickname', 'superusers', 'command_start', 'command_sep', 'api_timeout',
  'session_expire_timeout', 'chat_allow_all', 'chat_mention_tool_enabled',
]);
const replySettingNames = new Set([
  'chat_priority', 'chat_reset_priority', 'chat_keyword_at_replies',
  'chat_cooldown_seconds', 'chat_chunk_chars', 'chat_max_reply_chars',
]);
// GPT-SoVITS 插件只接管固定音色 HTTP 客户端参数；原生音频模型、音色和格式仍属于媒体服务。
const gptSoVitsSettingNames = new Set([
  'chat_tts_enabled', 'chat_tts_url', 'chat_tts_speed', 'chat_tts_timeout_seconds',
  'chat_tts_max_input_chars', 'chat_tts_max_audio_bytes', 'chat_tts_reference_audio_path',
  'chat_tts_reference_text', 'chat_tts_reference_language', 'chat_tts_text_language',
  'chat_tts_output_directory',
]);
const nativeAudioSettingNames = new Set([
  'chat_tts_token', 'chat_tts_model', 'chat_tts_voice', 'chat_tts_response_format',
]);
// 兼容旧服务端快照：菜单开关、内部搜索预算和旧全局模型均不能编辑或提交。
const hiddenSettingNames = new Set(['app_enabled_plugins', 'chat_web_search_max_steps', 'chat_auto_decision_prompt',
  'chat_allowed_groups',
  'chat_model', 'chat_vision_model', 'chat_image_model',
  'onebot_v11_access_token', 'onebot_v11_secret', 'onebot_v11_ws_urls', 'onebot_v11_api_roots',
  'onebot_v11_account_tokens', 'onebot_v11_accounts']);

/** 仅展示当前决策方式的依赖，切换方式时不删除另一方式的草稿或已存值。 */
function visibleDecisionField(name: string, backend: string, unified = false): boolean {
  // 总决策只替换模型与后端；原回复提示词继续生效并保持可编辑。
  if (unified && name === 'chat_auto_speak_llm_prompt') return true;
  if (unified && ['chat_auto_speak_decision_backend', 'chat_auto_speak_decision_model',
    'chat_auto_speak_mcp_code', 'chat_auto_speak_laya_prompt'].includes(name)) return false;
  if (['chat_auto_speak_mcp_code', 'chat_auto_speak_laya_prompt'].includes(name)) return backend === 'laya';
  if (['chat_auto_speak_decision_model', 'chat_auto_speak_llm_prompt'].includes(name)) return backend === 'llm';
  return true;
}

/** 仅展示当前触发模式的时间配置，隐藏字段仍保留已有草稿供切换和保存。 */
function visibleTriggerField(name: string, mode: string): boolean {
  if (['chat_auto_speak_interval_seconds', 'chat_auto_speak_initial_delay_seconds'].includes(name)) return mode === 'interval';
  if (name === 'chat_auto_speak_message_interval_seconds') return mode === 'message';
  return true;
}

/** 按用途分类；记忆及历史独立归类，记忆向量模型也遵循该分类。 */
function fieldCategory(field: SettingField): Category {
  const name = field.name;
  if (name.startsWith('chat_auto_decision_')) return 'decision';
  if (name === 'chat_tagged_memory_enabled'
    || ['chat_memory_', 'chat_history_'].some(prefix => name.startsWith(prefix))) return 'memory';
  if (name.startsWith('chat_naraka_')) return 'games';
  if (name.startsWith('chat_sticker_')) return 'stickers';
  if (gptSoVitsSettingNames.has(name)) return 'gpt_sovits';
  if (replySettingNames.has(name) || [
    'chat_auto_', 'chat_greeting_', 'chat_group_', 'chat_user_message_', 'chat_job_', 'chat_multi_reply_',
  ].some(prefix => name.startsWith(prefix))) return 'reply';
  if (name.startsWith('agent_bot_napcat_') || qqSettingNames.has(name) || [
    'onebot_', 'chat_allowed_', 'chat_blocked_',
  ].some(prefix => name.startsWith(prefix))) return 'qq';
  if (nativeAudioSettingNames.has(name) || llmSettingNames.has(name) || [
    'chat_llm_', 'chat_python_', 'chat_agent_', 'chat_web_search_',
    'chat_image_',
  ].some(prefix => name.startsWith(prefix))) return 'llm';
  // 启动文件字段和运行连接共用 Comfy 草稿；静态写入权限仍由服务端决定。
  if (name.startsWith('chat_local_workflow_') || name.startsWith('agent_bot_comfy_')) return 'comfy';
  return 'basic';
}

/** 完整机器人配置只保留平台字段，插件启停和插件字段由插件入口管理。 */
function isPlatformSetting(field: SettingField): boolean {
  return field.name !== 'app_enabled_plugins' && !pluginCategoryKeys.has(fieldCategory(field));
}

/** 结构值使用 JSON 编辑器，兼容旧接口对泛型类型的误判；密钥保留脱敏控件。 */
function settingKind(field: SettingField): SettingField['kind'] {
  if (field.kind !== 'secret' && field.value !== null && typeof field.value === 'object') return 'json';
  return field.kind;
}

/** 静态权限以服务端明确授权为准，缺少授权信息时不能编辑启动文件。 */
function isReadOnly(field: SettingField): boolean {
  if (field.scope === 'static') return field.read_only !== false;
  return field.read_only === true;
}

/** 统一表单与搜索的展示名称；上下文预算在页面以 K 编辑。 */
function settingLabel(field: SettingField): string {
  if (field.name === 'chat_python_agent_code') return '角色 选择';
  if (field.name === 'chat_llm_context_max_chars') return 'LLM 上下文限制 (K)';
  return field.description;
}

/** 格式化结构值及 K 单位预算，读取旧字符配置时不改变实际限制。 */
function initialValue(field: SettingField): string | boolean {
  // 空布尔值表示不传该参数，不能折叠为 false；密钥不回填实际内容。
  if (field.value === null) return '';
  if (settingKind(field) === 'boolean') return field.value === true;
  if (field.name === 'chat_llm_context_max_chars') return String(Number(field.value) / 1000);
  // 名称列表按行展示，管理员无需编辑 JSON。
  if (field.name === 'nickname') return (field.value as string[]).join('\n');
  if (field.name === 'chat_greeting_groups') return (field.value as string[]).join('\n');
  return settingKind(field) === 'json' ? JSON.stringify(field.value, null, 2) : String(field.value);
}

/** 解析草稿并将 K 还原为字符预算；只提交编辑值，保留配置版本边界。 */
function patchValue(field: SettingField, value: DraftValue): JsonValue {
  // 只转换被编辑的运行字段，完整约束与版本冲突由服务端校验。
  if (value === null || (value === '' && field.nullable)) return null;
  const kind = settingKind(field);
  if (kind === 'boolean') return value === true;
  if (field.name === 'nickname') {
    // 留空明确关闭名称触发；名称在后端统一去重并随运行快照生效。
    return String(value).split(/\r?\n/).map(name => name.trim()).filter(Boolean);
  }
  if (field.name === 'chat_greeting_groups') {
    // 每行或逗号填写一个群号；只提交当前字段，服务端负责去重及合法性校验。
    return String(value).split(/[\s,，]+/).map(id => id.trim()).filter(Boolean);
  }
  if (kind === 'number') {
    if (String(value).trim() === '' || !Number.isFinite(Number(value))) throw new Error(`${settingLabel(field)}需要填写数字`);
    if (field.name === 'chat_llm_context_max_chars') {
      // 支持旧配置精确到单字符，并消除十进制 K 乘法的浮点尾差。
      const chars = Math.round(Number(value) * 1000);
      if (chars <= 0 || Number(value) !== chars / 1000) throw new Error('LLM 上下文限制需为正数，最多保留三位小数');
      return chars;
    }
    return Number(value);
  }
  if (kind === 'json') return JSON.parse(String(value)) as JsonValue;
  return String(value);
}

/** 完整机器人配置可编辑非插件字段，沿用现有草稿、字段权限和版本校验。 */
export function Settings({ token, onPlugins, categoryKeys, embedded = false, title = '机器人配置', description, active = true, complete = false }: {
  token: string; onPlugins?: () => void; categoryKeys?: readonly Category[];
  embedded?: boolean; title?: string; description?: string; active?: boolean; complete?: boolean;
}) {
  const api = useMemo(() => new ApiClient(token), [token]);
  const [snapshot, setSnapshot] = useState<SettingsSnapshot>();
  const [draft, setDraft] = useState<Record<string, DraftValue>>({});
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState('');
  const [category, setCategory] = useState<Category>(categoryKeys?.[0] || (complete ? 'quick' : 'basic'));
  // 默认只展开最常用的模型、角色、提示词和接入配置，减少快速入口的首屏负担。
  const [quickOpenGroups, setQuickOpenGroups] = useState<string[]>(['identity', 'prompts', 'onebot']);
  const [pluginsRevision, setPluginsRevision] = useState(0);
  const { runningPlugins, pluginsError } = useRunningPlugins(token, pluginsRevision);
  const qqRunning = runningPlugins.has('qqbot');
  const gptSoVitsRunning = runningPlugins.has('gpt_sovits');
  const visibleCategories = categories.filter(item => (!categoryKeys || categoryKeys.includes(item.key))
    && (complete ? !pluginCategoryKeys.has(item.key) : (qqRunning || !['qq', 'games'].includes(item.key))
      && (item.key !== 'stickers' || runningPlugins.has('stickers'))
      && (item.key !== 'gpt_sovits' || gptSoVitsRunning)));
  const currentCategory = visibleCategories.some(item => item.key === category) ? category : visibleCategories[0]?.key;
  const [comfyTab, setComfyTab] = useState('connection');
  const [workflowBusy, setWorkflowBusy] = useState(false);
  const [settingsRefreshing, setSettingsRefreshing] = useState(false);
  const unifiedDecision = (draft.chat_auto_decision_enabled
    ?? snapshot?.fields.find(field => field.name === 'chat_auto_decision_enabled')?.value) === true;
  const decisionBackend = String(draft.chat_auto_speak_decision_backend
    ?? snapshot?.fields.find(field => field.name === 'chat_auto_speak_decision_backend')?.value ?? 'laya');
  // 优先响应未保存的模式选择；旧快照缺少该字段时沿用定时模式，不生成草稿。
  const triggerMode = String(draft.chat_auto_speak_trigger_mode
    ?? snapshot?.fields.find(field => field.name === 'chat_auto_speak_trigger_mode')?.value ?? 'interval');
  // 按当前草稿显示定时字段，切回消息模式不清除已保存的 Cron。
  const memoryTriggerMode = draft.chat_auto_decision_memory_trigger_mode
    ?? snapshot?.fields.find(field => field.name === 'chat_auto_decision_memory_trigger_mode')?.value;
  /** 快速入口只扩展可见字段，不改变服务端只读、密钥和启动文件版本约束。 */
  function inCurrentCategory(field: SettingField): boolean {
    return currentCategory === 'quick' ? quickSettingNames.has(field.name) : fieldCategory(field) === currentCategory;
  }
  /** 使用中的模型仍可从目录选择；未启用的决策模型保留原始引用供编辑。 */
  function usesModelPicker(field: SettingField): boolean {
    return modelSettingNames.has(field.name) && visibleDecisionField(field.name, decisionBackend, unifiedDecision);
  }
  const showModels = !!snapshot?.fields.some(field => inCurrentCategory(field) && usesModelPicker(field));
  const models = useSettingsModels(token, showModels);
  const load = useCallback(async (refreshPlugins = true) => {
    if (refreshPlugins) setPluginsRevision(previous => previous + 1);
    setLoading(true); setError('');
    try { setSnapshot(await api.settings()); setDraft({}); setSaved(false); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setLoading(false); }
  }, [api]);
  useEffect(() => { void load(false); }, [load]);

  /** 默认工作流已单独保存：刷新配置版本，移除旧默认键草稿并保留其他修改。 */
  const workflowSettingsChanged = useCallback(async () => {
    setSettingsRefreshing(true); setSaved(false);
    setDraft(previous => {
      const updated = { ...previous };
      delete updated.chat_local_workflow_default_key;
      return updated;
    });
    try { setSnapshot(await api.settings()); }
    finally { setSettingsRefreshing(false); }
  }, [api]);

  /** 动态草稿写入数据库，静态草稿带启动文件版本保存，等待用户手动重启。 */
  async function save() {
    // 仅提交实际编辑且允许修改的字段，不将完整快照中的陈旧静态值写回文件。
    if (!snapshot || saving || workflowBusy || settingsRefreshing) return;
    setError(''); setSaved(false); setSaving(true);
    try {
      const values: Record<string, JsonValue> = {};
      let startupChanged = false;
      for (const field of snapshot.fields) {
        if ((!categoryKeys || categoryKeys.includes(fieldCategory(field))
          || (categoryKeys.includes('quick') && quickSettingNames.has(field.name)))
          && (complete ? isPlatformSetting(field) : !hiddenSettingNames.has(field.name))
          && !isReadOnly(field) && Object.hasOwn(draft, field.name)) {
          values[field.name] = patchValue(field, draft[field.name]);
          if (field.scope === 'static') startupChanged = true;
        }
      }
      setSnapshot(await api.updateSettings(snapshot.database_revision, values,
        startupChanged ? snapshot.startup_revision : undefined));
      setDraft({}); setSaved(true);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSaving(false); }
  }

  // 完整编辑保留平台级字段及未启用模式的已存值；插件字段由独立插件页管理。
  const fields = snapshot?.fields.filter(field => (complete ? isPlatformSetting(field) : !hiddenSettingNames.has(field.name)) && inCurrentCategory(field)
    && (field.name !== 'chat_auto_decision_memory_cron' || memoryTriggerMode === 'cron')
    && (complete || (visibleDecisionField(field.name, decisionBackend, unifiedDecision)
      && visibleTriggerField(field.name, triggerMode)))
    && `${field.name} ${settingLabel(field)} ${field.description}`.toLowerCase().includes(filter.toLowerCase()))
    // 名称是群聊触发入口，在 QQ 分类中优先展示。
    .sort((left, right) => Number(right.name === 'nickname') - Number(left.name === 'nickname')) || [];
  /** 原分类和快速分组使用同一控件，避免同字段的草稿、单位或权限行为分叉。 */
  function renderField(field: SettingField) {
    const kind = settingKind(field);
    const value = Object.hasOwn(draft, field.name) ? draft[field.name] ?? '' : initialValue(field);
    const readOnly = isReadOnly(field);
    // 静态密钥手动留空保留原值；显式清除按钮使用 null，避免两种操作混淆。
    const change = (next: DraftValue) => {
      if (!readOnly) setDraft(previous => {
        const updated = { ...previous };
        if (field.scope === 'static' && kind === 'secret' && next === '') delete updated[field.name];
        else updated[field.name] = next;
        return updated;
      });
    };
    // 完整配置与分类表单可同时保留，标签不能关联到隐藏的另一份控件。
    const id = `setting-${complete ? 'complete-' : ''}${field.name}`;
    // 后端按消息数裁到半容量，一轮仅按两条消息估算；实际还受字符与活动请求约束。
    const retainedHistoryMessages = field.name === 'chat_history_turns'
      ? Math.max(0, Math.floor(Number(value))) : 0;
    // 可选模型用空字符串表示未配置，清空选择不会把字符串字段改成 null。
    const modelCanClear = field.nullable || ['chat_memory_embedding_model', 'chat_sticker_model'].includes(field.name);
    return <div className="setting-row" key={field.name}>
      <div className="setting-description"><label htmlFor={id}>{settingLabel(field)}</label>{field.restart_required && <Tag>重启生效</Tag>}{currentCategory !== 'quick' && <code>{field.name}</code>}</div>
      <div className="setting-control">
        {field.name === 'chat_python_agent_code' ? <SettingsAgentSelect token={token} id={id} value={String(value)} readOnly={readOnly} onChange={change} />
          : field.name === 'chat_auto_speak_decision_backend' ? <ChoiceSelect id={id} disabled={readOnly}
          value={String(value)} onChange={change}>
          <option value="laya">Laya</option><option value="llm">LLM</option>
        </ChoiceSelect>
          : field.name === 'chat_auto_speak_trigger_mode' ? <ChoiceSelect id={id} disabled={readOnly}
          value={String(value)} onChange={change}>
          <option value="interval">定时模式</option><option value="message">消息模式</option>
        </ChoiceSelect>
          : field.name === 'chat_auto_decision_memory_trigger_mode' ? <ChoiceSelect id={id} disabled={readOnly}
          value={String(value)} onChange={change}>
          <option value="message">消息模式</option><option value="cron">定时模式</option>
        </ChoiceSelect>
          : field.name === 'chat_greeting_frequency' ? <ChoiceSelect id={id} disabled={readOnly}
          value={String(value)} onChange={change}>
          <option value="off">关闭</option><option value="low">低频（1 小时）</option>
          <option value="medium">中频（30 分钟）</option><option value="high">高频（10 分钟）</option>
        </ChoiceSelect>
          : usesModelPicker(field) ? <SettingsModelSelect id={id} value={String(value)}
          readOnly={readOnly} nullable={modelCanClear}
          directory={models} onChange={change} vision={field.name === 'chat_sticker_model'} />
          : field.name === 'nickname' ? <Input.TextArea id={id} disabled={readOnly}
          value={String(value)} placeholder="每行填写一个名称或别名，如：桃桃"
          autoSize={{minRows: 2, maxRows: 6}} onChange={event => change(event.target.value)} />
          : field.name === 'chat_greeting_groups' ? <Input.TextArea id={id} disabled={readOnly}
          value={String(value)} placeholder="每行填写一个群号，最多 20 个"
          autoSize={{minRows: 2, maxRows: 6}} onChange={event => change(event.target.value)} />
          : field.name === 'chat_llm_reasoning_effort' ? <ChoiceSelect id={id} disabled={readOnly}
          value={String(value)} onChange={change}>
          <option value="">未设置（使用模型默认）</option>
          <option value="none">关闭推理</option><option value="minimal">最小</option>
          <option value="low">低</option><option value="medium">中</option>
          <option value="high">高</option><option value="xhigh">极高</option>
        </ChoiceSelect>
          : kind === 'boolean' && field.nullable ? <ChoiceSelect id={id} disabled={readOnly}
          value={String(value)} onChange={event => change(event === '' ? '' : event === 'true')}>
          <option value="">未设置（不传此参数）</option><option value="true">启用</option><option value="false">禁用</option>
        </ChoiceSelect>
          : kind === 'boolean' ? <Switch id={id} disabled={readOnly} checked={value === true} onChange={change} />
          : kind === 'secret' ? <Input.Password id={id} disabled={readOnly} value={String(value)} placeholder={field.secret_is_set ? readOnly ? '已设置' : '已设置 · 留空保持原值' : '未设置'} autoComplete="new-password" onChange={event => change(event.target.value)} />
          : kind === 'json' || ['chat_system_prompt', 'chat_auto_speak_llm_prompt', 'chat_auto_speak_laya_prompt', 'chat_auto_speak_prompt', 'chat_greeting_prompt', 'chat_multi_reply_prompt', 'chat_sticker_vision_prompt'].includes(field.name) || (kind === 'string' && String(value).length > 160) ? <Input.TextArea id={id} disabled={readOnly} value={String(value)} autoSize={{ minRows: 2, maxRows: 8 }} onChange={event => change(event.target.value)} />
          : <Input id={id} disabled={readOnly} type={kind === 'number' ? 'number' : 'text'}
          min={field.name === 'chat_llm_context_max_chars' ? 0.001
            : field.name === 'chat_llm_context_compression_threshold_percent' ? 0 : undefined}
          max={field.name === 'chat_llm_context_compression_threshold_percent' ? 100 : undefined}
          step={field.name === 'chat_llm_context_max_chars' ? 0.001 : 'any'}
          value={String(value)} onChange={event => change(event.target.value)} />}
        {field.name === 'chat_llm_context_max_chars' && <small>1K = 1000 字符，默认 120K，可保留三位小数。保存后热更新；此预算按字符计算。</small>}
        {field.name === 'chat_llm_context_compression_threshold_percent' && <small>默认 95%，范围大于 0 且不超过 100%。开启“会话自动压缩”后，历史字符数达到上下文限制的此比例时批量裁到半容量；是否生成摘要由“会话心智记忆”独立控制。关闭自动压缩后仍执行历史轮数和字符上限。</small>}
        {field.name === 'chat_memory_enabled' && <small>控制旧消息被压缩或强制裁剪时的摘要生成，以及向模型提供会话摘要。关闭后保留已有摘要，但不生成或使用；不影响自动压缩和独立的标签记忆工具。</small>}
        {field.name === 'chat_memory_compression_enabled' && <small>独立控制是否按上下文百分比阈值提前压缩到半容量，不要求开启会话心智记忆。关闭后仍按历史轮数和字符上限强制裁剪；裁剪时是否生成摘要由“会话心智记忆”决定。</small>}
        {field.name === 'chat_history_turns' && <small>存储上限 {String(value)} 轮（每轮按 2 条消息估算）；超限批量裁切后目标为 {retainedHistoryMessages} 条消息，约 {retainedHistoryMessages / 2} 轮。字符上限可能使实际更少；单次请求还受 100 条消息总上限约束，含系统、摘要与当前输入。正在处理的输入保留到请求结束。设为 0 不保留近期历史。</small>}
        {field.name === 'chat_history_max_chars' && <small>历史字符上限，独立于轮数；开启自动压缩时，裁到此上限与上下文压缩阈值中较小者的一半；关闭时只按此上限的一半裁切。是否生成摘要由“会话心智记忆”独立控制。</small>}
        {field.name === 'nickname' && <small>每行一个名称或别名，保存后热更新；留空关闭名字触发。</small>}
        {field.name === 'chat_auto_decision_enabled' && <small>开启后自动行为先用统一模型判断，允许才执行；QQ 表情也由此模型决定是否发送及选取哪张。功能开关、暂停、黑名单和权限限制仍先检查。关闭时不会自动发送表情。</small>}
        {field.name === 'chat_auto_decision_knowledge_enabled' && <small>独立开关，默认关闭。开启后，每次模型调用结束及自我演变发生时，后台使用下方决策模型判断是否值得新增知识条目。只收录有来源、可复用的通用知识，拒绝个人资料与无依据结论；不控制回复、任务执行或人格变化。判断本身不会递归触发收录，结果在来源调用记录中查看。</small>}
        {field.name === 'chat_auto_decision_mood_enabled' && <small>默认开启。关闭后不再评分，自动发言使用原配置间隔；自动回复、主动问候和人物档案不受影响。</small>}
        {field.name === 'chat_auto_decision_person_profile_enabled' && <small>默认开启。关闭后停止更新，保留已有档案，不影响心情和自我演讲。</small>}
        {field.name === 'chat_auto_decision_memory_trigger_mode' && <small>适用于人物档案和自动自我演讲。消息模式在真人互动后触发；定时模式按北京时间运行。手动唤醒不受此设置影响。</small>}
        {field.name === 'chat_auto_decision_memory_cron' && <small>定时模式必填：分 时 日 月 周。例如 0 3 * * * 表示每天北京时间 03:00。</small>}
        {field.name === 'chat_auto_decision_model' && <small>自动行为和 QQ 表情是否发送、选择候选共用此模型；表情语境检索仍使用下方独立模型。生成回复和执行任务仍使用原模型。模型错误、超时或返回无效结果时停止本次自动动作，不切换模型；依据和结果在调用记录的系统调用中查看。</small>}
        {field.name === 'chat_sticker_model' && <small>选择已启用且开启视觉能力的模型，仅用于上传识图。聊天表情检索由当前 Agent 调用图库工具完成；留空仍可手动填写图库说明。</small>}
        {field.name === 'chat_sticker_vision_prompt' && <small>可补充希望识别的细节或表达风格；留空使用默认识图要求，自定义标签不会被识图覆盖。</small>}
        {field.name === 'superusers' && <small>填写主人 QQ 号的 JSON 数组，如 ["123456789"]；保存后热刷新生效。QQ 用户均可使用配置查询工具，配置修改工具仅主人可用，留空数组不授权修改；密钥请在管理页面编辑。</small>}
        {field.name === 'chat_agent_max_steps' && <small>按实际工具调用次数计数，所有 Agent 和联网请求共用。默认 5，可填写任意正整数；留空不限次数，仍遵守请求超时。</small>}
        {field.name === 'chat_auto_speak_llm_prompt' && <small>{unifiedDecision
          ? '自动回复和主动发言沿用此提示词；任务、记忆、学习与知识收录分别使用各自规则。仅共用总决策模型，程序统一处理许可输出格式。'
          : <>使用独立决策模型和此提示词，结合当前收到的消息及近期群聊进行单次普通调用；不读取会话记忆、历史轮次或 Agent 人设。仅返回 {`{"choice":"speak"}`} 或 {`{"choice":"silent"}`}。</>}</small>}
        {['chat_greeting_time_range', 'chat_auto_speak_time_range'].includes(field.name) && <small>每天按北京时间生效，填写 HH:MM-HH:MM（如 09:00-22:00）；支持跨午夜（如 22:00-06:00），留空表示全天。包含开始、不包含结束，起止不能相同。主动问候与自动回复分别保存；不影响私聊、@、名称呼叫及关键词回复。</small>}
        {field.name === 'chat_auto_speak_trigger_mode' && <small>定时模式按周期检查；消息模式由群消息触发检查。两种模式分别保留时间配置。</small>}
        {field.name === 'chat_auto_speak_interval_seconds' && <small>仅定时模式使用，设置周期检查的间隔秒数。</small>}
        {field.name === 'chat_auto_speak_initial_delay_seconds' && <small>仅定时模式使用，设置启动后首次检查的延迟秒数。</small>}
        {field.name === 'chat_auto_speak_message_interval_seconds' && <small>仅消息模式使用，按群限制两次决策检查的最短间隔，单位秒；0 不限制，不影响定时模式。</small>}
        {field.name === 'chat_auto_speak_prompt' && <small>留空沿用人设与自动回复规则。message 使用触发时消息，interval 使用群里最新有效消息，无需填写生成引导句。</small>}
        {field.name === 'chat_greeting_frequency' && <small>启用后按频率向主人 QQ 和目标群发送问候；发送机器人离线时保留本轮，恢复在线后继续调度。</small>}
        {field.name === 'chat_greeting_bot_id' && <small>填写实际在线的发送机器人 QQ 号；问候复用普通会话队列和当前角色配置。</small>}
        {field.name === 'chat_greeting_owner_id' && <small>填写接收私聊问候的主人 QQ 号；也可以只填写下方目标群。</small>}
        {field.name === 'chat_greeting_prompt' && <small>问候任务会把此提示词交给当前 Agent；系统仍会限制为一条简短问候，不暴露定时任务和内部配置。</small>}
        {field.name === 'chat_greeting_groups' && <small>每行填写一个 QQ 群号，最多 20 个；可与主人私聊同时启用，留空则不向群发送。</small>}
        {field.name === 'onebot_v11_access_token' && <small>{readOnly
          ? '当前字段由启动环境覆盖或缺少启动文件，请检查启动配置；与 NapCat Token 保持一致。'
          : '静态启动配置，可在这里保存；手动“服务→重启后端”后生效，请与 NapCat Token 保持一致。留空不修改。'}</small>}
        {field.scope === 'static' && readOnly && field.name !== 'onebot_v11_access_token' && <small>此字段由启动环境提供或缺少启动文件，请检查启动配置。</small>}
        {field.name === 'chat_session_secret' && <small>修改并重启后会使用新的会话与身份命名空间；旧历史和记忆数据保留，供应商与 MCP 密钥不受影响。留空不修改。</small>}
        {field.scope === 'static' && draft[field.name] === null && <small>已标记清除此密钥，保存后重启生效。</small>}
        {!readOnly && field.kind === 'secret' && field.nullable && field.secret_is_set && <Button size="small" type="text" danger onClick={() => change(field.scope === 'static' ? null : '')}>清除此密钥</Button>}
      </div>
    </div>;
  }

  const quickGroups = quickSettingGroups.map(group => ({ ...group,
    fields: group.fields.flatMap(name => fields.filter(field => field.name === name)),
  })).filter(group => group.fields.length > 0);

  return <div className={embedded ? 'plugin-settings' : 'page-content'}>
    <div className={embedded ? 'settings-toolbar' : 'page-heading'}>
      {!embedded && <div><p className="eyebrow">CONFIGURATION</p>
        <h1>{title}</h1>
        <p>{description || '按用途调整配置，切换分类保留草稿，保存时统一提交所有修改。'}</p></div>}
      <div className="heading-actions"><Button icon={<ReloadOutlined />} onClick={() => void load()} loading={loading} disabled={saving || workflowBusy || settingsRefreshing}>
        {Object.keys(draft).length ? '放弃修改并重新加载' : '重新加载'}</Button>
        <Button type="primary" icon={<SaveOutlined aria-hidden />} loading={saving} disabled={!Object.keys(draft).length || loading || workflowBusy || settingsRefreshing} onClick={() => void save()}>保存修改</Button></div>
    </div>
    {complete && <Alert message="管理员可修改并保存机器人通用配置；密钥不回显，填写新值即可更换。" type="info" showIcon className="notice" />}
    {error && <Alert message={error} type="error" showIcon className="notice" />}
    {pluginsError && <Alert message={'插件状态读取失败：' + pluginsError} type="error" showIcon className="notice" />}
    {saved && <Alert message="配置已保存；请查看应用版本与重启提示。" type="success" showIcon className="notice" />}
    {snapshot && <div className="version-strip"><span>数据库版本 {snapshot.database_revision} · 运行时版本 {snapshot.applied_revision}</span>
      <Tag color={snapshot.database_revision === snapshot.applied_revision && !snapshot.restart_required_fields.length ? 'green' : 'gold'}>
        {snapshot.restart_required_fields.length ? restartNotice(snapshot.restart_required_fields, true) : snapshot.database_revision !== snapshot.applied_revision ? '等待热刷新' : '已应用'}</Tag></div>}
    <div className={`settings-layout${embedded && visibleCategories.length <= 1 ? ' settings-layout-single' : ''}`}>
      {(!embedded || visibleCategories.length > 1) && <nav className="settings-navigation" aria-label="机器人配置分类">
        {visibleCategories.map(item => <button key={item.key} type="button"
          disabled={workflowBusy || settingsRefreshing}
          className={item.key === currentCategory ? 'active' : ''}
          aria-current={item.key === currentCategory ? 'page' : undefined}
          onClick={() => setCategory(item.key)}>{item.label}</button>)}
      </nav>}
      <section className="settings-category" aria-label={categories.find(item => item.key === currentCategory)?.label}>
        {!embedded && <div className="settings-category-heading">
          <h2>{categories.find(item => item.key === currentCategory)?.label}</h2>
          <p>{categories.find(item => item.key === currentCategory)?.description}</p>
        </div>}
        {!complete && currentCategory === 'comfy' && <Tabs activeKey={comfyTab} onChange={setComfyTab} items={[
          { key: 'connection', label: '连接设置', disabled: workflowBusy || settingsRefreshing },
          { key: 'workflows', label: '工作流管理', disabled: loading || saving },
        ]} />}
        {!complete && currentCategory === 'comfy' && comfyTab === 'workflows'
          // 离开插件页取消工作流读取，连接表单仍挂载以保留未保存草稿。
          ? active && <ComfyWorkflows token={token} disabled={loading || saving || settingsRefreshing}
            onSettingsChanged={workflowSettingsChanged} onBusyChange={setWorkflowBusy} />
          : <>
    {currentCategory === 'basic' && onPlugins && <Button type="link" onClick={onPlugins}>管理内置插件</Button>}
    {qqRunning && (categoryKeys ? categoryKeys.includes('qq') && currentCategory === 'qq'
      : currentCategory === 'basic') && <QueueMaintenance token={token} />}
    {fields.some(field => field.scope === 'static' && field.restart_required) && <Alert message="标记为“重启生效”的启动配置保存后需手动“服务→重启后端”；其他可热刷新的启动配置会在保存后生效。环境变量覆盖或缺少启动文件的字段只读。" type="info" showIcon className="notice" />}
    {currentCategory === 'reply' && fields.some(field => field.name === 'chat_multi_reply_enabled') && <Alert
      message="自动多条回复开启后，由模型按语义决定消息边界，短回答可只发送一条；最多条数、发送间隔和分条提示词可在下方调整。"
      type="info" showIcon className="notice" />}
    <Input prefix={<SearchOutlined />} placeholder="搜索设置名称或描述" aria-label="搜索配置" value={filter} onChange={event => setFilter(event.target.value)} className="settings-search" />
    {showModels && models.error && <Alert message={`模型列表读取失败：${models.error}`} type="error" showIcon className="notice" />}
    {loading ? <div className="loading"><Spin /></div> : currentCategory === 'quick'
      ? fields.length ? <Collapse className="quick-settings" activeKey={filter ? quickGroups.map(group => group.key) : quickOpenGroups}
        onChange={keys => setQuickOpenGroups(typeof keys === 'string' ? [keys] : keys)}
        items={quickGroups.map(group => ({ key: group.key, label: group.label,
          children: <><p className="quick-settings-description">{group.description}</p>{group.fields.map(renderField)}</>,
        }))} /> : <Empty description="没有可显示的配置" />
      : <div className="settings-card">{!fields.length && <Empty description="没有可显示的配置" />}{fields.map(renderField)}</div>}
          </>}
      </section>
    </div>
  </div>;
}
