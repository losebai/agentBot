-- 用途：把已有MySQL模型目录升级为供应商与上游模型联合身份。
-- 起点：已完成0.5.4结构升级的业务库；先停服并备份，再使用migrate_model_identity.py预检。
-- 顺序：推荐显式CLI统一执行结构和配置引用升级；本脚本仅提供独立结构增量。
-- 数据影响：不删除、合并或改写模型，保留ID、外键与旧别名；新模型别名允许为空。
-- MySQL DDL隐式提交；脚本支持中断后重跑，配置引用必须随后用CLI --apply转换并--verify-only核验。
-- 执行前停止所有写入，避免预检与DDL之间出现并发目录修改。
DELIMITER $$
-- 上次预检失败可能保留过程定义；只替换迁移过程，不影响业务数据。
DROP PROCEDURE IF EXISTS agent_bot_upgrade_model_identity$$
CREATE PROCEDURE agent_bot_upgrade_model_identity()
BEGIN
    IF EXISTS (SELECT 1 FROM agent_bot_ai_model
               GROUP BY provider_id, upstream_model HAVING COUNT(*) > 1) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Duplicate provider/model; inspect model IDs first';
    END IF;
    IF EXISTS (SELECT 1 FROM agent_bot_ai_model
               WHERE alias REGEXP '^model:[1-9][0-9]*$'
               AND BINARY alias <> BINARY CONCAT('model:', id)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Legacy alias occupies canonical model namespace';
    END IF;
    -- 配置只能指向明确存在的旧别名或稳定ID；只预检，不在DDL隐式提交中修改配置。
    IF EXISTS (
        SELECT 1 FROM (
            SELECT CASE WHEN JSON_VALID(config_value)
                        THEN CASE WHEN JSON_TYPE(config_value)='NULL' THEN NULL
                                  ELSE JSON_UNQUOTE(config_value) END
                        ELSE config_value END AS reference,
                   CASE WHEN JSON_VALID(config_value) THEN JSON_TYPE(config_value)
                        ELSE 'STRING' END AS value_type
            FROM chat_setting WHERE config_key IN (
                'chat_model','chat_vision_model','chat_image_model','chat_tts_model',
                'chat_memory_embedding_model'
            )
        ) AS model_settings
        WHERE value_type NOT IN ('STRING','NULL') OR (
            reference IS NOT NULL AND reference<>'' AND NOT EXISTS (
                SELECT 1 FROM agent_bot_ai_model
                WHERE BINARY alias=BINARY model_settings.reference
                   OR BINARY CONCAT('model:',id)=BINARY model_settings.reference
            )
        )
    ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Invalid or missing model in runtime settings';
    END IF;
    -- 历史别名保留二进制唯一约束，仅供旧客户端和既有数据兼容。
    ALTER TABLE agent_bot_ai_model MODIFY COLUMN alias
        VARCHAR(200) COLLATE utf8mb4_bin NULL COMMENT '历史别名仅供兼容，新模型为空',
        COMMENT='模型目录，稳定主键定义引用身份';
    IF NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                   WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_ai_model'
                   AND INDEX_NAME='uq_model_provider_upstream') THEN
        -- 上游标识原字段为utf8mb4_bin，联合约束保留原大小写和原值。
        CREATE UNIQUE INDEX uq_model_provider_upstream
            ON agent_bot_ai_model(provider_id, upstream_model);
    END IF;
END$$
CALL agent_bot_upgrade_model_identity()$$
DROP PROCEDURE agent_bot_upgrade_model_identity$$
DELIMITER ;
