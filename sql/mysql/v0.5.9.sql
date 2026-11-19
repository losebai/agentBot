-- 用途：0.5.9 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN comfy-plugin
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

-- END comfy-plugin

-- BEGIN material-classification
-- 用途：为持久素材新增多对多来源类型和规范化标签，供管理与会话工具精确筛选。
-- 顺序：适用于已具备 chat_material 的 0.5.5 至 0.5.9 部署，由 material-classification-v1 登记后执行。
-- 数据影响：仅新增关联表和索引，不改写旧素材，不猜测或回填历史分类和标签。
CREATE TABLE IF NOT EXISTS chat_material_category (
    material_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '所属持久素材 ID',
    category VARCHAR(16) COLLATE utf8mb4_bin NOT NULL COMMENT '来源类型 received、sent、generated 或 uploaded',
    -- 同一素材保留多个来源，复用原件不会覆盖先前分类。
    PRIMARY KEY (material_id,category),
    -- 类型在前支持精确类型筛选，素材在后供 EXISTS 关联和覆盖读取。
    KEY idx_material_category_lookup (category,material_id),
    -- 外键保证每个来源类型都归属于真实素材。
    CONSTRAINT fk_material_category_material FOREIGN KEY (material_id) REFERENCES chat_material(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='持久素材与实际来源类型关联';

CREATE TABLE IF NOT EXISTS chat_material_tag (
    material_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '所属持久素材 ID',
    tag VARCHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '经 NFKC、去首尾空白和大小写折叠的主题标签',
    -- 同一素材标签唯一，应用层限制完整标签组最多八个。
    PRIMARY KEY (material_id,tag),
    -- 标签在前支持精确筛选，避免多标签 JOIN 导致分页和计数重复。
    KEY idx_material_tag_lookup (tag,material_id),
    -- 外键保证标签不能引用不存在的素材。
    CONSTRAINT fk_material_tag_material FOREIGN KEY (material_id) REFERENCES chat_material(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='持久素材与可编辑主题标签关联';

-- END material-classification

