-- 用途：已有完整 0.5.5–0.5.9 MySQL 库的一次性 Comfy 插件选择兼容增量，无结构变更。
-- 顺序：结构迁移后、运行配置读取前，由 comfy-plugin-v1 流水在同一事务内执行。
-- 影响：仅旧业务开关为 true 且未启用 comfy 时补入插件选择并增加配置版本；不改密钥或工作流。
-- 禁止脱离已登记迁移流水反复手工执行，否则会覆盖用户后续主动停用的选择。
UPDATE chat_setting_revision SET revision=revision+1
WHERE id=1
  AND EXISTS (SELECT 1 FROM chat_setting WHERE config_key='chat_local_workflow_enabled'
              AND JSON_TYPE(config_value)='BOOLEAN' AND JSON_UNQUOTE(config_value)='true')
  AND NOT EXISTS (SELECT 1 FROM chat_setting WHERE config_key='app_enabled_plugins'
                  AND JSON_CONTAINS(config_value,JSON_QUOTE('comfy'))=1);

-- 缺失插件选择时沿用原默认 QQBot；显式空列表保留其语义，只添加 Comfy。
INSERT INTO chat_setting(config_key,config_value,description)
SELECT 'app_enabled_plugins','["qqbot","comfy"]','启动时加载的内置插件，修改后手动重启'
WHERE EXISTS (SELECT 1 FROM chat_setting WHERE config_key='chat_local_workflow_enabled'
              AND JSON_TYPE(config_value)='BOOLEAN' AND JSON_UNQUOTE(config_value)='true')
  AND NOT EXISTS (SELECT 1 FROM chat_setting WHERE config_key='app_enabled_plugins');

-- 自连接避免在更新目标表的子查询中再次读取它，兼容 MySQL 的目标表限制。
UPDATE chat_setting AS plugins
JOIN chat_setting AS workflow ON workflow.config_key='chat_local_workflow_enabled'
SET plugins.config_value=JSON_ARRAY_APPEND(plugins.config_value,'$','comfy')
WHERE plugins.config_key='app_enabled_plugins'
  AND JSON_TYPE(workflow.config_value)='BOOLEAN' AND JSON_UNQUOTE(workflow.config_value)='true'
  AND JSON_CONTAINS(plugins.config_value,JSON_QUOTE('comfy'))=0;
