-- 用途：已有完整 0.5.5–0.5.9 库的一次性 Comfy 插件选择兼容增量，无结构变更。
-- 顺序：结构迁移后、运行配置读取前，由 comfy-plugin-v1 流水在同一事务内执行。
-- 影响：仅旧业务开关为 true 且未启用 comfy 时补入插件选择并增加配置版本；不改密钥或工作流。
-- 禁止脱离已登记迁移流水反复手工执行，否则会覆盖用户后续主动停用的选择。
UPDATE chat_setting_revision SET revision=revision+1
WHERE id=1
  AND EXISTS (SELECT 1 FROM chat_setting
              WHERE config_key='chat_local_workflow_enabled' AND json_type(config_value)='true')
  AND NOT EXISTS (SELECT 1 FROM chat_setting, json_each(chat_setting.config_value)
                  WHERE config_key='app_enabled_plugins' AND json_each.value='comfy');

-- 缺失插件选择时沿用原默认 QQBot；显式空列表保留其语义，只添加 Comfy。
INSERT INTO chat_setting(config_key,config_value,description)
SELECT 'app_enabled_plugins','["qqbot","comfy"]','启动时加载的内置插件，修改后手动重启'
WHERE EXISTS (SELECT 1 FROM chat_setting
              WHERE config_key='chat_local_workflow_enabled' AND json_type(config_value)='true')
  AND NOT EXISTS (SELECT 1 FROM chat_setting WHERE config_key='app_enabled_plugins');

UPDATE chat_setting SET config_value=json_insert(config_value,'$[#]','comfy')
WHERE config_key='app_enabled_plugins'
  AND EXISTS (SELECT 1 FROM chat_setting
              WHERE config_key='chat_local_workflow_enabled' AND json_type(config_value)='true')
  AND NOT EXISTS (SELECT 1 FROM json_each(chat_setting.config_value) WHERE value='comfy');
