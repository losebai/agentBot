-- 用途：0.7.1 版本的 MySQL 增量合集，创建记忆缓冲表。
-- 顺序：已有库完成历史迁移后，由启动升级器按清单执行本版片段。
-- 数据影响：仅新增空表及索引，保留业务数据和历史迁移流水。

-- BEGIN memory-buffer-v1
-- 用途：创建记忆漏斗临时缓冲表。
-- 顺序：启动核验旧库后执行，完成后登记迁移流水。
-- 数据影响：只创建空表及索引，不复制、改写或删除历史消息和长期记忆。
CREATE TABLE IF NOT EXISTS chat_memory_buffer (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '缓冲记录标识',
    scope_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '宿主计算的隔离范围',
    buffer_type VARCHAR(8) COLLATE utf8mb4_bin NOT NULL COMMENT '话题 topic、消息 message 或实时内容 ttl',
    topic_id BIGINT UNSIGNED NULL COMMENT '消息所属话题，其余类型为空',
    source_event_id VARCHAR(200) COLLATE utf8mb4_bin NULL COMMENT '实际来源事件，话题行为空',
    title VARCHAR(80) NULL COMMENT '话题标题，消息和实时内容为空',
    content MEDIUMTEXT NULL COMMENT '消息或实时内容，话题行为空',
    observed_at DATETIME(6) NULL COMMENT '原始事件 UTC 时间，话题行为空',
    created_at DATETIME(6) NOT NULL COMMENT 'UTC 入库时间，用于计算最大保留期',
    expires_at DATETIME(6) NOT NULL COMMENT 'UTC 到期时间，达到该时间即不可读取',
    promoted_at DATETIME(6) NULL COMMENT '话题获得晋级资格的 UTC 时间，非话题行为空',
    PRIMARY KEY (id),
    -- 关联必须使用话题所在的范围，来源唯一约束同时覆盖消息与 TTL。
    UNIQUE KEY uk_memory_buffer_scope_id (scope_id, id),
    UNIQUE KEY uk_memory_buffer_source (scope_id, source_event_id),
    CONSTRAINT fk_memory_buffer_scope_topic FOREIGN KEY (scope_id, topic_id)
        REFERENCES chat_memory_buffer (scope_id, id),
    -- 按范围查活跃记录，按话题查消息，按到期时间批量清理。
    KEY idx_memory_buffer_active (scope_id, buffer_type, expires_at, id),
    KEY idx_memory_buffer_topic (scope_id, topic_id, id),
    KEY idx_memory_buffer_expiry (expires_at, id),
    -- 类型限定来源及可用字段；实时记录和普通消息均不能标记为已晋级。
    CONSTRAINT chk_memory_buffer_kind CHECK (
        (buffer_type = 'topic' AND topic_id IS NULL AND title IS NOT NULL
            AND content IS NULL AND source_event_id IS NULL AND observed_at IS NULL)
        OR (buffer_type IN ('message', 'ttl') AND title IS NULL AND content IS NOT NULL
            AND source_event_id IS NOT NULL AND observed_at IS NOT NULL AND promoted_at IS NULL
            AND ((buffer_type = 'message' AND topic_id IS NOT NULL)
                OR (buffer_type = 'ttl' AND topic_id IS NULL)))
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='记忆漏斗话题、消息及实时缓冲';
-- END memory-buffer-v1
