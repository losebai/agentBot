/** 快速设置只汇集常用字段，配置值、权限和保存协议始终复用完整设置。 */
export const quickSettingGroups = [
  { key: 'identity', label: '模型与身份', description: '选择机器人名称、角色和常用模型。', fields: [
    'nickname', 'chat_python_agent_code', 'chat_model', 'chat_vision_model', 'chat_image_model',
  ] },
  { key: 'prompts', label: '常用提示词', description: '调整日常回复与多条消息的表达规则。', fields: [
    'chat_system_prompt', 'chat_multi_reply_prompt',
  ] },
  { key: 'onebot', label: 'OneBot 与访问权限', description: '配置 QQ 接入、主人账号和黑名单；启动配置需重启生效。', fields: [
    'onebot_v11_access_token', 'onebot_v11_ws_urls', 'onebot_v11_api_roots',
    'superusers', 'chat_allow_all', 'chat_allowed_users',
    'chat_blocked_groups', 'chat_blocked_users',
  ] },
  { key: 'switches', label: '常用开关', description: '调整常用能力；更多选项在对应完整分类中设置。', fields: [
    'chat_multi_reply_enabled', 'chat_memory_enabled', 'chat_memory_compression_enabled', 'chat_tagged_memory_enabled',
    'chat_image_recognition_enabled', 'chat_tts_enabled', 'chat_mcp_enabled',
  ] },
] as const;

export const quickSettingNames: ReadonlySet<string> = new Set(quickSettingGroups.flatMap(group => [...group.fields]));
