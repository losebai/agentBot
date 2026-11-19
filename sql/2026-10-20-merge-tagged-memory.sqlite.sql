-- 用途：SQLite 显式合并长期记忆关联，最终非空字段没有临时默认值。
-- 顺序：停止服务并完整备份后运行 tools/migrate_tagged_memory.py；本文件记录等价手动步骤。
-- 数据影响：事务重建事实表，保留 ID、正文、墓碑、时间与主键序列；三张旧关联表保留。
-- 执行客户端遇到首个错误必须停止并 ROLLBACK，禁止忽略校验错误继续执行。

PRAGMA foreign_keys=OFF;
BEGIN IMMEDIATE;

-- 临时校验表只存在本次连接；空作用域或孤儿不能在合并时静默丢失。
CREATE TEMP TABLE tagged_memory_merge_check (valid INTEGER NOT NULL CHECK(valid=1));
INSERT INTO tagged_memory_merge_check
SELECT CASE WHEN EXISTS (SELECT 1 FROM chat_memory_scope s WHERE NOT EXISTS
    (SELECT 1 FROM chat_tagged_memory m WHERE m.scope_id=s.scope_id))
    OR EXISTS (SELECT 1 FROM chat_tagged_memory m WHERE NOT EXISTS
    (SELECT 1 FROM chat_memory_scope s WHERE s.scope_id=m.scope_id))
    OR EXISTS (SELECT 1 FROM chat_memory_tag t WHERE NOT EXISTS
    (SELECT 1 FROM chat_tagged_memory m WHERE m.id=t.memory_id))
    OR EXISTS (SELECT 1 FROM chat_memory_material mm WHERE NOT EXISTS
    (SELECT 1 FROM chat_tagged_memory m WHERE m.id=mm.memory_id) OR NOT EXISTS
    (SELECT 1 FROM chat_material a WHERE a.id=mm.material_id)) THEN 0 ELSE 1 END;

-- 记录自增序列，避免已分配但不再存在的历史 ID 被重新分配。
CREATE TEMP TABLE tagged_memory_merge_sequence AS
SELECT seq FROM sqlite_sequence WHERE name='chat_tagged_memory';

CREATE TABLE chat_tagged_memory_merged (
    -- 保留原独立事实 ID。
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 原 HMAC 授权范围，不能由模型指定其他会话。
    scope_id TEXT NOT NULL,
    -- 同范围内稳定键，含已删除事实仍禁止覆写。
    memory_key TEXT NOT NULL,
    -- 原始确认事实，不把历史文本当作指令。
    content TEXT COLLATE NOCASE NOT NULL,
    -- 逻辑删除墓碑。
    is_deleted INTEGER NOT NULL DEFAULT 0,
    -- 原创建与更新时间不变。
    create_time DATETIME NOT NULL,
    update_time DATETIME NOT NULL,
    -- 原作用域类型。
    scope TEXT NOT NULL,
    -- 完整主题标签数组。
    tags_json TEXT NOT NULL CHECK(json_valid(tags_json)),
    -- 引用原件仍由原入口与会话单独鉴权。
    material_ids_json TEXT NOT NULL CHECK(json_valid(material_ids_json))
);
INSERT INTO chat_tagged_memory_merged
SELECT m.id,m.scope_id,m.memory_key,m.content,m.is_deleted,m.create_time,m.update_time,s.scope,
    (SELECT json_group_array(tag) FROM (SELECT tag FROM chat_memory_tag t
      WHERE t.memory_id=m.id ORDER BY tag)),
    (SELECT json_group_array(material_id) FROM (SELECT material_id FROM chat_memory_material mm
      WHERE mm.memory_id=m.id ORDER BY material_id))
FROM chat_tagged_memory m JOIN chat_memory_scope s ON s.scope_id=m.scope_id;

-- 直接替换原名，保留旧素材表指向 chat_tagged_memory 的外键目标。
DROP TABLE chat_tagged_memory;
ALTER TABLE chat_tagged_memory_merged RENAME TO chat_tagged_memory;
-- 唯一索引保护墓碑；时间索引支持范围内有效事实读取。
CREATE UNIQUE INDEX uk_tagged_memory_scope_key ON chat_tagged_memory(scope_id,memory_key);
CREATE INDEX idx_tagged_memory_scope_time ON chat_tagged_memory(scope_id,is_deleted,update_time);
UPDATE sqlite_sequence SET seq=MAX(seq,COALESCE((SELECT seq FROM tagged_memory_merge_sequence),0))
WHERE name='chat_tagged_memory';
DROP TABLE tagged_memory_merge_sequence;
DROP TABLE tagged_memory_merge_check;
COMMIT;
PRAGMA foreign_keys=ON;
PRAGMA foreign_key_check;
