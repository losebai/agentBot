-- 用途：已有SQLite模型单表结构升级；不重建数据库，不改模型ID或其他表。
-- 起点：当前0.5.4完整模型表；先停服、备份并用显式CLI完成引用预检。
-- 顺序：优先使用migrate_model_identity.py统一执行；本脚本仅为独立结构增量。
-- 数据影响：保留全部模型与旧别名，允许新模型别名为空，添加保真联合唯一约束。
-- 自定义列、索引或触发器的部署请使用CLI保留原DDL，不直接运行本固定基线脚本。
-- 执行后必须运行CLI --apply转换配置并--verify-only核验，不能只执行DDL就启动服务。
PRAGMA foreign_keys=OFF;
BEGIN IMMEDIATE;
-- 临时检查表只在本连接存在，任何联合重复或canonical命名空间冲突在DDL前失败。
CREATE TEMP TABLE model_identity_preflight (conflicts INTEGER CHECK(conflicts=0));
INSERT INTO model_identity_preflight SELECT COUNT(*) FROM (
    SELECT 1 FROM agent_bot_ai_model GROUP BY provider_id,upstream_model HAVING COUNT(*)>1
);
INSERT INTO model_identity_preflight SELECT COUNT(*) FROM agent_bot_ai_model
WHERE alias='model:' || CAST(CAST(SUBSTR(alias,7) AS INTEGER) AS TEXT)
  AND CAST(SUBSTR(alias,7) AS INTEGER)>0 AND alias<>'model:' || id;
INSERT INTO model_identity_preflight SELECT COUNT(*) FROM pragma_foreign_key_check;
-- 结构增量同样拒绝不存在或不是字符串的非空配置，不能先改DDL再发现选中模型丢失。
WITH model_settings AS (
    SELECT config_key,
           CASE WHEN json_valid(config_value) THEN json_extract(config_value,'$')
                ELSE config_value END AS reference,
           CASE WHEN json_valid(config_value) THEN json_type(config_value)
                ELSE 'text' END AS value_type
    FROM chat_setting WHERE config_key IN (
        'chat_model','chat_vision_model','chat_image_model','chat_tts_model',
        'chat_memory_embedding_model'
    )
)
INSERT INTO model_identity_preflight SELECT COUNT(*) FROM model_settings
WHERE value_type NOT IN ('text','null') OR (
    reference IS NOT NULL AND reference<>'' AND NOT EXISTS (
        SELECT 1 FROM agent_bot_ai_model
        WHERE alias=model_settings.reference OR 'model:' || id=model_settings.reference
    )
);
-- 保留已删除模型的自增高水位，避免历史ID被重新使用。
CREATE TEMP TABLE model_identity_sequence AS
SELECT seq FROM sqlite_sequence WHERE name='agent_bot_ai_model';
CREATE TABLE agent_bot_ai_model_identity_upgrade (
    -- 自增主键
    id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (id >= 0),
    -- 历史别名仅供兼容，新模型为空
    alias TEXT NULL,
    -- 上游实际模型标识
    upstream_model TEXT NOT NULL,
    -- 所属供应商主键
    provider_id INTEGER NOT NULL CHECK (provider_id >= 0),
    -- 是否启用：零禁用，一启用
    enabled INTEGER NOT NULL DEFAULT 0,
    -- 乐观锁版本，每次修改递增
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 0),
    -- 创建时间，协调世界时
    created_at DATETIME NOT NULL,
    -- 更新时间，协调世界时
    updated_at DATETIME NOT NULL,
    -- 外键保护引用完整性，保留级联删除规则。
    CONSTRAINT fk_agent_bot_model_provider FOREIGN KEY (provider_id) REFERENCES agent_bot_ai_provider (id)
);
INSERT INTO agent_bot_ai_model_identity_upgrade
    (id,alias,upstream_model,provider_id,enabled,revision,created_at,updated_at)
SELECT id,alias,upstream_model,provider_id,enabled,revision,created_at,updated_at
FROM agent_bot_ai_model;
-- SQLite不支持直接移除NOT NULL，必须在同一事务内替换单表。
DROP TABLE agent_bot_ai_model;
ALTER TABLE agent_bot_ai_model_identity_upgrade RENAME TO agent_bot_ai_model;
-- 保留旧别名唯一性仅供兼容；业务身份由供应商与保留大小写的模型共同定义。
CREATE UNIQUE INDEX uq_model_alias ON agent_bot_ai_model(alias);
CREATE UNIQUE INDEX uq_model_provider_upstream ON agent_bot_ai_model(provider_id,upstream_model);
DELETE FROM sqlite_sequence WHERE name='agent_bot_ai_model';
INSERT INTO sqlite_sequence(name,seq)
SELECT 'agent_bot_ai_model',seq FROM model_identity_sequence;
INSERT INTO model_identity_preflight SELECT COUNT(*) FROM pragma_foreign_key_check;
DROP TABLE model_identity_sequence;
DROP TABLE model_identity_preflight;
COMMIT;
PRAGMA foreign_keys=ON;
