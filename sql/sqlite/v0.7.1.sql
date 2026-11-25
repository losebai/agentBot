-- 用途：0.7.1 版本的 SQLite 增量合集，创建记忆缓冲表。
-- 顺序：已有库完成历史迁移后，由启动升级器按清单执行本版片段。
-- 数据影响：仅新增空表及索引，保留业务数据和历史迁移流水。

-- BEGIN memory-buffer-v1
-- 用途：创建记忆漏斗临时缓冲表。
-- 顺序：启动核验旧库后执行，完成后登记迁移流水。
-- 数据影响：只创建空表及索引，不复制、改写或删除历史消息和长期记忆。
CREATE TABLE IF NOT EXISTS chat_memory_buffer (
    -- 缓冲记录标识。
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 宿主计算的隔离范围。
    scope_id TEXT NOT NULL,
    -- 话题 topic、消息 message 或实时内容 ttl。
    buffer_type TEXT NOT NULL,
    -- 消息所属话题，其余类型为空。
    topic_id INTEGER NULL,
    -- 实际来源事件，话题行为空。
    source_event_id TEXT NULL,
    -- 话题标题，消息和实时内容为空。
    title TEXT NULL,
    -- 消息或实时内容，话题行为空。
    content TEXT NULL,
    -- 原始事件 UTC 时间，话题行为空。
    observed_at TEXT NULL,
    -- UTC 入库时间，用于计算最大保留期。
    created_at TEXT NOT NULL,
    -- UTC 到期时间，达到该时间即不可读取。
    expires_at TEXT NOT NULL,
    -- 话题获得晋级资格的 UTC 时间，非话题行为空。
    promoted_at TEXT NULL,
    -- 关联必须使用话题所在的范围，来源唯一约束同时覆盖消息与 TTL。
    CONSTRAINT uk_memory_buffer_scope_id UNIQUE (scope_id, id),
    CONSTRAINT uk_memory_buffer_source UNIQUE (scope_id, source_event_id),
    CONSTRAINT fk_memory_buffer_scope_topic FOREIGN KEY (scope_id, topic_id)
        REFERENCES chat_memory_buffer (scope_id, id),
    -- 类型限定来源及可用字段；实时记录和普通消息均不能标记为已晋级。
    CONSTRAINT chk_memory_buffer_kind CHECK (
        (buffer_type = 'topic' AND topic_id IS NULL AND title IS NOT NULL
            AND content IS NULL AND source_event_id IS NULL AND observed_at IS NULL)
        OR (buffer_type IN ('message', 'ttl') AND title IS NULL AND content IS NOT NULL
            AND source_event_id IS NOT NULL AND observed_at IS NOT NULL AND promoted_at IS NULL
            AND ((buffer_type = 'message' AND topic_id IS NOT NULL)
                OR (buffer_type = 'ttl' AND topic_id IS NULL)))
    )
);

-- 按范围读活跃记录，按话题查消息，按到期时间批量清理。
CREATE INDEX IF NOT EXISTS idx_memory_buffer_active
    ON chat_memory_buffer (scope_id, buffer_type, expires_at, id);
CREATE INDEX IF NOT EXISTS idx_memory_buffer_topic ON chat_memory_buffer (scope_id, topic_id, id);
CREATE INDEX IF NOT EXISTS idx_memory_buffer_expiry ON chat_memory_buffer (expires_at, id);
-- END memory-buffer-v1
