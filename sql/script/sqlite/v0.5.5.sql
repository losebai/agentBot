-- 用途：汇集截至 0.5.5 的手动过渡脚本及迁移测试旧结构。
-- 起点：按所选片段的原说明核对旧库；各片段不构成连续升级顺序。
-- 执行：只选择所需片段；禁止整文件执行，禁止自动执行旧表退役片段。
-- 数据影响：原始语句不变；退役片段会删除旧表，须先完成数据迁移与核验。

-- BEGIN agent-model-routing
-- 用途：为既有 SQLite Agent 增加图片理解和显式错误转发模型。
-- 执行顺序：在 Agent、模型目录初始化后、启动新版本服务前执行一次。
-- 数据影响：增加可空列及引用约束，不删除或重建表，不修改历史模型绑定。
-- 执行时启用外键；初始化脚本与升级后有效列约束一致。
PRAGMA foreign_keys = ON;
-- 空图片模型继续使用 model_id，引用保护阻止模型被误删。
ALTER TABLE agent_bot_agent ADD COLUMN vision_model_id INTEGER DEFAULT NULL
  REFERENCES agent_bot_ai_model(id) CHECK (vision_model_id IS NULL OR vision_model_id >= 1);
-- 空备用模型禁用转发，运行时每请求最多接管一次。
ALTER TABLE agent_bot_agent ADD COLUMN fallback_model_id INTEGER DEFAULT NULL
  REFERENCES agent_bot_ai_model(id) CHECK (fallback_model_id IS NULL OR fallback_model_id >= 1);

-- END agent-model-routing

-- BEGIN ai-session-v1
-- 用途：保留普通调用旧执行表原结构，供显式迁移和隔离测试核对。
-- 执行顺序：仅旧数据迁移参考；当前新库不应执行，不含删除或改写。
-- 普通文本调用记录
CREATE TABLE IF NOT EXISTS agent_bot_ai_session (
    -- 执行标识，三十二位十六进制
    execution_id TEXT NOT NULL,
    -- 区分大小写的会话标识
    session_id TEXT NOT NULL,
    -- 调用方请求标识
    request_id TEXT COLLATE NOCASE NOT NULL,
    -- 请求指定的模型别名
    configured_model TEXT COLLATE NOCASE NOT NULL,
    -- 实际使用的模型标识
    model TEXT COLLATE NOCASE NOT NULL,
    -- 执行状态：运行中、完成、失败或取消
    status TEXT COLLATE NOCASE NOT NULL,
    -- 执行耗时，单位毫秒
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    -- 令牌用量统计
    `usage` TEXT COLLATE NOCASE NOT NULL CHECK (json_valid(usage)),
    -- 创建时间，协调世界时
    created_at DATETIME NOT NULL,
    -- 稳定错误代码
    error_code TEXT COLLATE NOCASE NULL,
    -- 用户输入文本
    prompt TEXT COLLATE NOCASE NOT NULL,
    -- 模型输出文本
    content TEXT COLLATE NOCASE NOT NULL,
    PRIMARY KEY (execution_id)
);
-- 联合索引支持过滤及排序。
CREATE INDEX IF NOT EXISTS idx_session_created ON agent_bot_ai_session (session_id, created_at, execution_id);
-- 联合索引支持过滤及排序。
CREATE INDEX IF NOT EXISTS idx_created ON agent_bot_ai_session (created_at, execution_id);

-- END ai-session-v1

-- BEGIN material-memory
-- 用途：新增持久图片/文件素材、接收来源和长期记忆素材关联。
-- 顺序：已有 SQLite 数据库备份后显式执行；依赖 chat_tagged_memory 已存在。
-- 数据影响：只新增表和索引，不重建旧表，不迁移或删除临时附件和历史记忆。
CREATE TABLE IF NOT EXISTS chat_material (
    -- 服务端生成的持久素材标识，消息和记忆共享稳定 ID。
    id TEXT PRIMARY KEY,
    -- 可信入口 qq 或 admin。
    entry TEXT NOT NULL,
    -- 匿名会话归属，查询及原件读取均校验。
    session_id TEXT NOT NULL,
    -- 原始文件显示名称，不参与构造磁盘路径。
    name TEXT NOT NULL,
    -- 素材类别 image 或 file。
    kind TEXT NOT NULL,
    -- 已验证的文件媒体类型。
    mime_type TEXT NOT NULL,
    -- 实际原件字节数。
    size_bytes INTEGER NOT NULL,
    -- 原件内容摘要，会话内复用相同文件。
    sha256 TEXT NOT NULL,
    -- 受限存储键，等于素材 ID。
    storage_key TEXT NOT NULL,
    -- 已有文字说明，不自动调用模型生成。
    description TEXT NOT NULL DEFAULT '',
    -- 创建时间，统一使用 UTC。
    created_at DATETIME NOT NULL
);
-- 去重限制在相同入口和会话，不能跨会话探测私有文件。
CREATE UNIQUE INDEX IF NOT EXISTS uk_material_owner_digest
ON chat_material(entry,session_id,sha256);
-- 支持会话内按类别和创建时间分页。
CREATE INDEX IF NOT EXISTS idx_material_owner_time
ON chat_material(entry,session_id,kind,created_at,id);

CREATE TABLE IF NOT EXISTS chat_material_source (
    -- 接收来源的可信入口。
    entry TEXT NOT NULL,
    -- 来源所属匿名会话。
    session_id TEXT NOT NULL,
    -- 机器人及原消息附件身份的 SHA256。
    source_key TEXT NOT NULL,
    -- 关联的持久素材 ID，外键保护来源不会悬空。
    material_id TEXT NOT NULL REFERENCES chat_material(id),
    -- 同一来源不可绑定到不同素材，引用直接复用此关联。
    PRIMARY KEY(entry,session_id,source_key)
);
-- 支持按素材检查来源。
CREATE INDEX IF NOT EXISTS idx_material_source_material ON chat_material_source(material_id);

CREATE TABLE IF NOT EXISTS chat_memory_material (
    -- 关联长期标签记忆，遗忘只软删除记忆。
    memory_id INTEGER NOT NULL REFERENCES chat_tagged_memory(id),
    -- 关联持久素材，外键确保原件登记真实存在。
    material_id TEXT NOT NULL REFERENCES chat_material(id),
    -- 同一记忆不重复关联同一素材。
    PRIMARY KEY(memory_id,material_id)
);
-- 支持按素材反查其记忆引用。
CREATE INDEX IF NOT EXISTS idx_memory_material_material ON chat_memory_material(material_id);

-- END material-memory

-- BEGIN memory-lifecycle
-- 用途：从已完成0.5.4迁移的业务库增加记忆生命周期。
-- 顺序：停服备份后执行本结构增量一次，再运行 migrate_memory_lifecycle.py 完成数据快照和摘要归档。
-- 影响：只增加列、索引和辅助表，不删除原始事实；不要执行到队列数据库。
-- 事实乐观锁版本
ALTER TABLE chat_tagged_memory ADD COLUMN revision INT NOT NULL DEFAULT 1;
-- 用于整理的规范主题
ALTER TABLE chat_tagged_memory ADD COLUMN topic VARCHAR(80) NOT NULL DEFAULT '';
-- 事实类型
ALTER TABLE chat_tagged_memory ADD COLUMN kind VARCHAR(20) NOT NULL DEFAULT 'fact';
-- 生命周期状态
ALTER TABLE chat_tagged_memory ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'active';
-- 被描述主体类型
ALTER TABLE chat_tagged_memory ADD COLUMN subject_type VARCHAR(16) NOT NULL DEFAULT 'unknown';
-- 匿名主体标识
ALTER TABLE chat_tagged_memory ADD COLUMN subject_id VARCHAR(64) NOT NULL DEFAULT '';
-- 最近确认的来源类型
ALTER TABLE chat_tagged_memory ADD COLUMN source_kind VARCHAR(24) NOT NULL DEFAULT 'legacy_unknown';
-- 重要性排序权重非正确概率
ALTER TABLE chat_tagged_memory ADD COLUMN importance DOUBLE NOT NULL DEFAULT 0.5;
-- 已知事实时间未知为空
ALTER TABLE chat_tagged_memory ADD COLUMN observed_at DATETIME NULL;
-- UTC有效区间起点含边界
ALTER TABLE chat_tagged_memory ADD COLUMN valid_from DATETIME NULL;
-- UTC有效区间终点不含边界
ALTER TABLE chat_tagged_memory ADD COLUMN valid_until DATETIME NULL;
-- 任务未完成完成或取消
ALTER TABLE chat_tagged_memory ADD COLUMN task_state VARCHAR(16) NULL;
-- 合并后的当前事实标识
ALTER TABLE chat_tagged_memory ADD COLUMN merged_into_id INT NULL;
-- 待解决冲突集合
ALTER TABLE chat_tagged_memory ADD COLUMN conflict_set_id VARCHAR(64) NULL;
-- 规范正文摘要用于精确去重候选
ALTER TABLE chat_tagged_memory ADD COLUMN content_fingerprint CHAR(64) NOT NULL DEFAULT '';
-- 实际采用时间不是事实时间
ALTER TABLE chat_tagged_memory ADD COLUMN last_used_at DATETIME NULL;
-- 幂等累计采用次数
ALTER TABLE chat_tagged_memory ADD COLUMN use_count INT NOT NULL DEFAULT 0;
-- 创建时间的UTC或旧未知时区依据
ALTER TABLE chat_tagged_memory ADD COLUMN created_time_basis VARCHAR(24) NOT NULL DEFAULT 'utc';
-- 更新时间的UTC或旧未知时区依据
ALTER TABLE chat_tagged_memory ADD COLUMN updated_time_basis VARCHAR(24) NOT NULL DEFAULT 'utc';
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_status ON chat_tagged_memory (scope_id,status);
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_fingerprint ON chat_tagged_memory (scope_id,subject_id,content_fingerprint);
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_topic ON chat_tagged_memory (scope_id,subject_id,topic);
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_merged ON chat_tagged_memory (merged_into_id);
-- 结构化摘要与旧摘要归档。
ALTER TABLE chat_session_context ADD COLUMN memory_facts_json TEXT NULL CHECK (memory_facts_json IS NULL OR json_valid(memory_facts_json));
ALTER TABLE chat_session_context ADD COLUMN legacy_memory_summary TEXT NULL;
-- 历史版本标识
-- 当前事实标识
-- 不可变事实版本
-- 变更操作
-- 完整事实与来源快照
-- 管理员用户或迁移来源
-- 变更理由不含内部推理
-- UTC版本提交时间
-- 如结构执行中断，勿整段重放ALTER；运行迁移工具--apply检查元数据后继续，不覆盖已有数据。
CREATE TABLE IF NOT EXISTS chat_memory_revision (
      -- 历史版本标识
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      -- 当前事实标识
      memory_id INT NOT NULL,
      -- 不可变事实版本
      revision INT NOT NULL,
      -- 变更操作
      operation VARCHAR(20) NOT NULL,
      -- 完整事实与来源快照
      snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
      -- 管理员用户或迁移来源
      actor_type VARCHAR(20) NOT NULL,
      -- 变更理由不含内部推理
      reason VARCHAR(300) NOT NULL,
      -- UTC版本提交时间
      created_at DATETIME NOT NULL,
      -- 主键稳定标识历史记录，联合唯一约束禁止覆盖同一事实版本。
      -- 唯一约束防止同版本或来源重复。
      UNIQUE (memory_id,revision),
      -- 外键防止历史版本脱离当前事实根记录。
      -- 外键保证辅助记录归属于已有事实。
      FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id)
    );

CREATE TABLE IF NOT EXISTS chat_memory_evidence (
      -- 来源证据标识
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      -- 归属事实
      memory_id INT NOT NULL,
      -- 首次纳入版本
      first_revision INT NOT NULL,
      -- 来源类别不由模型指定
      source_kind VARCHAR(24) NOT NULL,
      -- 可核对来源引用
      source_ref VARCHAR(200) NULL,
      -- 匿名发言人
      source_actor_id VARCHAR(64) NULL,
      -- 来源会话权限边界
      source_session_id VARCHAR(128) NULL,
      -- 真实来源事件引用
      source_event_id VARCHAR(200) NULL,
      -- 来源UTC时间未知为空
      source_time DATETIME NULL,
      -- 证据记录UTC时间
      recorded_at DATETIME NOT NULL,
      -- 真实片段不是可执行指令
      excerpt VARCHAR(300) NOT NULL,
      -- 独立来源去重摘要
      evidence_fingerprint CHAR(64) NOT NULL,
      -- 合并前原始事实
      original_memory_id INT NULL,
      -- 主键稳定标识证据，联合唯一约束防止同一来源反复佐证。
      -- 唯一约束防止同版本或来源重复。
      UNIQUE (memory_id,evidence_fingerprint),
      -- 来源撤回按事件和会话定向定位，避免锁定无关事实证据。
      -- 外键防止来源证据脱离当前事实根记录。
      -- 外键保证辅助记录归属于已有事实。
      FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id)
    );

CREATE TABLE IF NOT EXISTS chat_memory_operation (
      -- 写入权限作用域
      scope_id CHAR(64) NOT NULL,
      -- 原始请求标识
      request_id VARCHAR(128) NOT NULL,
      -- 幂等操作标识
      operation_id VARCHAR(128) NOT NULL,
      -- 参数摘要防止复用身份篡改
      arguments_digest CHAR(64) NOT NULL,
      -- 写入或采用操作
      operation_kind VARCHAR(20) NOT NULL,
      -- 仅状态和标识不复制正文
      result_json TEXT NOT NULL CHECK (json_valid(result_json)),
      -- 提交UTC时间
      created_at DATETIME NOT NULL,
      -- 复合主键在授权作用域内隔离请求与操作，防止重放写入。
      -- 复合主键隔离不同事实版本和请求。
      PRIMARY KEY (scope_id,request_id,operation_id)
    );

CREATE TABLE IF NOT EXISTS chat_memory_embedding (
      -- 事实标识
      memory_id INT NOT NULL,
      -- 向量对应的事实版本
      revision INT NOT NULL,
      -- 向量模型及配置版本
      model_key VARCHAR(200) NOT NULL,
      -- 有限数值向量数组
      vector_json TEXT NOT NULL CHECK (json_valid(vector_json)),
      -- 计算UTC时间
      created_at DATETIME NOT NULL,
      -- 复合主键禁止跨事实版本或模型版本复用向量。
      -- 复合主键隔离不同事实版本和请求。
      PRIMARY KEY (memory_id,revision,model_key),
      -- 外键保证向量仅附着于已有事实，遗忘仍由状态和版本筛选。
      -- 外键保证辅助记录归属于已有事实。
      FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id)
    );

-- 来源撤回按事件和会话定向定位，避免扫描并锁定无关证据。
CREATE INDEX IF NOT EXISTS idx_memory_evidence_event ON chat_memory_evidence (source_event_id,source_session_id);

-- END memory-lifecycle

-- BEGIN merge-ai-sessions
-- 用途：普通执行归档合并前，为统一调用记录补充原始 UTC 微秒和分页索引。
-- 执行顺序：先备份数据库，执行一次本脚本，再运行 records merge-ai-sessions。
-- 数据影响：只新增可空 UTC 字段和分页索引，保留原始数据；已含字段的新库不能重复执行。
BEGIN IMMEDIATE;
-- 原始执行 UTC 时间保留微秒，未迁移的其他来源允许为空。
ALTER TABLE agent_bot_call_record ADD COLUMN created_at_utc TEXT;
-- 固定普通来源按 UTC 微秒及执行 ID 分页。
CREATE INDEX idx_call_source_created ON agent_bot_call_record(source, created_at_utc, execution_id);
COMMIT;

-- END merge-ai-sessions

-- BEGIN merge-tagged-memory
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

-- END merge-tagged-memory

-- BEGIN model-identity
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

-- END model-identity

-- BEGIN retire-ai-session
-- 用途：移除已合并到统一调用归档的旧普通执行表。
-- 执行顺序：完成增量、records merge-ai-sessions、逐条全字段校验及完整备份，
-- 确认所有后台已切换新版且不再读写旧表后显式执行；不要忽略 SQL 错误。
-- 数据影响：永久删除旧普通执行表，保留其他所有业务表。
-- 以下只检查目标字段；不替代数据及备份校验；出错时由执行方回滚。
BEGIN IMMEDIATE;
SELECT source, source_id, created_at_utc FROM agent_bot_call_record LIMIT 0;
DROP TABLE IF EXISTS agent_bot_ai_session;
COMMIT;

-- END retire-ai-session

-- BEGIN retire-legacy-session-context
-- 用途：显式移除已由 chat_session_context 替代的四张旧会话上下文表。
-- 执行顺序：停用旧服务、完成历史迁移并校验摘要、当前消息、请求与投递身份，
-- 再校验旧原文均有调用记录或可恢复备份，备份整个数据库后执行；不要忽略 SQL 错误。
-- 数据影响：永久删除四张旧表及其数据，保留统一上下文、长期记忆、调用归档和队列表。
-- 本脚本不自动迁移或判断备份是否完整，不能替代上述停服、备份及数据覆盖核对步骤。
-- 写事务使四张表一并提交；目标表缺失或任一步失败时由执行方回滚。
BEGIN IMMEDIATE;
SELECT session_id, generation_id, messages_json, memory_summary, deliveries_json
FROM chat_session_context LIMIT 0;
DROP TABLE IF EXISTS chat_sent_message;
DROP TABLE IF EXISTS chat_memory_receipt;
DROP TABLE IF EXISTS chat_memory_turn;
DROP TABLE IF EXISTS chat_memory_session;
COMMIT;

-- END retire-legacy-session-context

-- BEGIN retire-legacy-tagged-memory
-- 用途：退役已合并的长期记忆关联表，运行时只访问 chat_tagged_memory。
-- 顺序：停止服务、完整备份、迁移且 --verify-only 通过后执行；推荐工具 --retire-legacy 自动先核验。
-- 数据影响：事务删除三张旧关联表；事实原文、墓碑、时间与内嵌关联保持不变。
-- 禁止在存在空作用域、孤儿、关联不一致或其他表引用旧表时执行。

PRAGMA foreign_keys=ON;
BEGIN IMMEDIATE;
-- 新字段缺失时客户端须立即停止并回滚，不能继续删除旧来源。
SELECT id,scope_id,scope,tags_json,material_ids_json FROM chat_tagged_memory LIMIT 0;
-- 素材关联引用事实表，先删除关联可保留外键校验。
DROP TABLE chat_memory_material;
DROP TABLE chat_memory_tag;
DROP TABLE chat_memory_scope;
COMMIT;

-- END retire-legacy-tagged-memory

-- BEGIN sent-messages
-- 用途：记录全部实际出站消息及平台发送前占位，按会话代际隔离上下文。
-- 顺序：已有 SQLite 部署备份后手动执行，chat_memory_session 必须已包含 generation_id。
-- 数据影响：只新增表和索引，不修改旧记忆或素材，不自动补写历史发送记录。
-- 不建立会话或素材外键：重置会话与清理素材不能删除审计和发送去重回执。
CREATE TABLE IF NOT EXISTS chat_sent_message (
    -- 日志主键，相同完成时间下保持确定顺序。
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 匿名会话标识，禁止跨会话读取。
    session_id TEXT NOT NULL,
    -- 发送任务绑定的原会话代际。
    generation_id TEXT NOT NULL,
    -- 稳定投递身份的 SHA256，重试不重发。
    delivery_id TEXT NOT NULL,
    -- 关联原用户请求，独立通知可为空。
    request_id TEXT NULL,
    -- 平台确认的消息标识，平台未返回时为空。
    message_id TEXT NULL,
    -- 实际发送文字和结构化素材元数据，不内嵌图片原件。
    content TEXT NOT NULL,
    -- 本条消息引用的持久素材标识 JSON 数组。
    material_ids TEXT NOT NULL,
    -- pending 为结果未知占位，sent 为已确认。
    status TEXT NOT NULL,
    -- 占位创建或首次确认完成时间，统一使用 UTC。
    created_at DATETIME NOT NULL
);
-- 并发发送及任务重试只允许一个发送占位。
CREATE UNIQUE INDEX IF NOT EXISTS uk_chat_sent_message_delivery
ON chat_sent_message(delivery_id);
-- 当前会话代际只读取成功投递，按完成时间分页。
CREATE INDEX IF NOT EXISTS idx_chat_sent_message_sessiongen
ON chat_sent_message(session_id,generation_id,status,created_at,id);

-- END sent-messages

-- BEGIN session-context-v1
-- 用途：归档旧会话、轮次、请求回执与出站表结构，仅供旧数据迁移核对和兼容测试。
-- 顺序：不是当前新库初始化脚本，不应在已完成统一上下文迁移的部署执行。
-- 数据影响：原样保留历史表定义，不包含删除或数据改写。

CREATE TABLE IF NOT EXISTS chat_memory_session (
    -- HMAC 会话标识
    `session_id` TEXT COLLATE NOCASE NOT NULL,
    -- 会话代际标识，重建时重新生成
    `generation_id` TEXT COLLATE NOCASE NOT NULL,
    -- 压缩后的会话摘要
    `memory_summary` TEXT COLLATE NOCASE NOT NULL,
    -- 摘要乐观锁版本
    `memory_revision` INTEGER NOT NULL DEFAULT 0,
    -- 已压缩最大轮次 ID
    `compacted_through_turn_id` INTEGER NOT NULL DEFAULT 0,
    -- 滑动过期时间
    `expires_at` DATETIME NOT NULL,
    -- 创建时间
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- 更新时间
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`session_id`)
);
-- 联合索引支持过滤及排序。
CREATE INDEX IF NOT EXISTS idx_chat_memory_session_expires ON chat_memory_session (`expires_at`);
-- 更新业务字段时同步记录更新时间，不覆盖应用显式设置的时间。
CREATE TRIGGER IF NOT EXISTS chat_memory_session_update_time AFTER UPDATE ON chat_memory_session
WHEN NEW.update_time = OLD.update_time BEGIN
    UPDATE chat_memory_session SET update_time=CURRENT_TIMESTAMP WHERE session_id=NEW.session_id;
END;

-- chat 最近会话轮次
CREATE TABLE IF NOT EXISTS chat_memory_turn (
    -- 轮次主键
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- HMAC 会话标识
    `session_id` TEXT COLLATE NOCASE NOT NULL,
    -- 幂等请求标识，旧轮次为空
    `request_id` TEXT NULL,
    -- 用户历史文本
    `user_content` TEXT COLLATE NOCASE NOT NULL,
    -- 已投递助手内容
    `assistant_content` TEXT COLLATE NOCASE NOT NULL,
    -- 创建时间
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- 联合索引支持过滤及排序。
CREATE INDEX IF NOT EXISTS idx_chat_memory_turn_session_id ON chat_memory_turn (`session_id`, `id`);
-- 唯一索引保护业务标识。
CREATE UNIQUE INDEX IF NOT EXISTS uk_chat_memory_turn_request ON chat_memory_turn (`session_id`, `request_id`);

-- chat 已提交请求回执
CREATE TABLE IF NOT EXISTS chat_memory_receipt (
    -- HMAC 会话标识
    `session_id` TEXT COLLATE NOCASE NOT NULL,
    -- 幂等请求标识
    `request_id` TEXT NOT NULL,
    -- 独立重试去重截止时间
    `expires_at` DATETIME NOT NULL,
    PRIMARY KEY (`session_id`, `request_id`)
);
-- 联合索引支持过滤及排序。
CREATE INDEX IF NOT EXISTS idx_chat_memory_receipt_expires ON chat_memory_receipt (`expires_at`);

-- chat 群聊最近文本

-- 用途：记录全部实际出站消息及平台发送前占位，按会话代际隔离上下文。
-- 顺序：已有 SQLite 部署备份后手动执行，chat_memory_session 必须已包含 generation_id。
-- 数据影响：只新增表和索引，不修改旧记忆或素材，不自动补写历史发送记录。
-- 不建立会话或素材外键：重置会话与清理素材不能删除审计和发送去重回执。
CREATE TABLE IF NOT EXISTS chat_sent_message (
    -- 日志主键，相同完成时间下保持确定顺序。
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 匿名会话标识，禁止跨会话读取。
    session_id TEXT NOT NULL,
    -- 发送任务绑定的原会话代际。
    generation_id TEXT NOT NULL,
    -- 稳定投递身份的 SHA256，重试不重发。
    delivery_id TEXT NOT NULL,
    -- 关联原用户请求，独立通知可为空。
    request_id TEXT NULL,
    -- 平台确认的消息标识，平台未返回时为空。
    message_id TEXT NULL,
    -- 实际发送文字和结构化素材元数据，不内嵌图片原件。
    content TEXT NOT NULL,
    -- 本条消息引用的持久素材标识 JSON 数组。
    material_ids TEXT NOT NULL,
    -- pending 为结果未知占位，sent 为已确认。
    status TEXT NOT NULL,
    -- 占位创建或首次确认完成时间，统一使用 UTC。
    created_at DATETIME NOT NULL
);
-- 并发发送及任务重试只允许一个发送占位。
CREATE UNIQUE INDEX IF NOT EXISTS uk_chat_sent_message_delivery
ON chat_sent_message(delivery_id);
-- 当前会话代际只读取成功投递，按完成时间分页。
CREATE INDEX IF NOT EXISTS idx_chat_sent_message_sessiongen
ON chat_sent_message(session_id,generation_id,status,created_at,id);



-- END session-context-v1

-- BEGIN session-context
-- 用途：统一保存当前会话接收和发送上下文，每个 session 仅一行，不设置过期时间。
-- 顺序：已有 SQLite 部署先停止服务并备份，再执行本脚本及显式历史迁移工具。
-- 数据影响：仅新增表，不删除旧会话、轮次、出站记录，不覆盖已有统一上下文。
CREATE TABLE IF NOT EXISTS chat_session_context (
    -- 会话唯一标识，并发合并由短写事务串行提交。
    session_id TEXT NOT NULL PRIMARY KEY,
    -- 仅显式清空时切换，隔离旧后台任务。
    generation_id TEXT NOT NULL,
    -- 按消息时间及稳定序号排序的双向上下文。
    messages_json TEXT NOT NULL,
    -- 超出近期窗口的历史摘要。
    memory_summary TEXT NOT NULL,
    -- 摘要快照序号，不拒绝普通消息并发更新。
    memory_revision INTEGER NOT NULL DEFAULT 0,
    -- 请求去重、发送占位及回执，不再依赖出站正文表。
    deliveries_json TEXT NOT NULL,
    -- UTC 创建时间。
    create_time DATETIME NOT NULL,
    -- UTC 最近合并时间，不用于自动过期。
    update_time DATETIME NOT NULL
);

-- END session-context

-- BEGIN tags-knowledge-memory
-- 标签知识库增量：既有 SQLite 部署显式执行，可重复执行。
-- 在当前业务结构之后执行，仅新增知识正文和标签表，不改写记忆、配置或密钥。
-- 两表关联由应用事务维护，逻辑删除保留正文和标签，不添加外键。
CREATE TABLE IF NOT EXISTS chat_knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT, -- 只新增知识条目的标识
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200), -- 不可编辑的知识标题
    content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 16000), -- 不可编辑的知识正文
    is_deleted INTEGER NOT NULL DEFAULT 0 CHECK(is_deleted IN (0, 1)), -- 删除保留历史正文
    create_time TEXT NOT NULL -- 知识创建时间
);
-- 按有效状态与标识进行稳定分页。
CREATE INDEX IF NOT EXISTS idx_knowledge_active_id ON chat_knowledge(is_deleted, id);

CREATE TABLE IF NOT EXISTS chat_knowledge_tag (
    knowledge_id INTEGER NOT NULL, -- 由应用事务维护的知识关联
    tag TEXT NOT NULL CHECK(length(tag) BETWEEN 1 AND 32), -- 规范化主题标签
    PRIMARY KEY (knowledge_id, tag) -- 同条目同主题只关联一次
);
-- 按标签筛选知识并统计有效条目。
CREATE INDEX IF NOT EXISTS idx_knowledge_tag_lookup ON chat_knowledge_tag(tag, knowledge_id);

-- END tags-knowledge-memory

-- BEGIN tool-call-payloads
-- 用途：为既有 SQLite 工具步骤增加脱敏入参和返回值。
-- 执行顺序：Agent 目录与记录初始化后、新版本服务启动前执行一次。
-- 数据影响：仅增加可空 JSON 文本列，不重建或删除表，不改写历史步骤。
-- 两项字段在同一事务增加；历史空值表示未记录。
BEGIN IMMEDIATE;
-- 入参须为合法 JSON，记录前递归去除凭据。
ALTER TABLE agent_bot_agent_step ADD COLUMN arguments TEXT DEFAULT NULL
  CHECK (arguments IS NULL OR json_valid(arguments));
-- 返回值保存业务正文、错误状态与公开附件元数据，不保存二进制。
ALTER TABLE agent_bot_agent_step ADD COLUMN result TEXT DEFAULT NULL
  CHECK (result IS NULL OR json_valid(result));
COMMIT;

-- END tool-call-payloads

-- BEGIN unified-call-records
-- SQLite 统一调用记录增量；先执行本脚本，再运行 records migrate。
-- 只新增表和索引，保留全部旧记录；JSON 使用文本保存并检查合法性。
CREATE TABLE IF NOT EXISTS agent_bot_call_record (
  id INTEGER PRIMARY KEY AUTOINCREMENT, -- 统一记录主键
  session_Id TEXT COLLATE BINARY, -- 会话标识
  content TEXT, -- 用户输入正文
  replay_context TEXT, -- 模型回复正文
  create_time TEXT, -- 调用记录时间，保留源时间
  created_at_utc TEXT, -- 普通执行原始 UTC 时间，保留微秒；其他历史来源可空
  duration INTEGER, -- 调用耗时，单位 ms
  user_certificate TEXT, -- 用户凭据摘要，不保存原始凭据
  model TEXT, -- 实际调用模型
  data TEXT CHECK (data IS NULL OR json_valid(data)), -- 响应数据、用量及扩展
  request_context TEXT CHECK (request_context IS NULL OR json_valid(request_context)), -- 无临时凭据的上下文
  request_id TEXT COLLATE BINARY, -- 请求关联标识
  type TEXT NOT NULL, -- ordinary、agent、auto_speak、unknown
  source TEXT NOT NULL COLLATE BINARY, -- 来源系统及表命名空间
  source_id TEXT NOT NULL COLLATE BINARY, -- 来源原始主键
  execution_id TEXT, -- 本地执行标识，用于关联步骤与附件
  status TEXT NOT NULL -- 执行状态，历史缺失时为 unknown
);
-- 来源内唯一，重复导入不得覆盖新记录。
CREATE UNIQUE INDEX IF NOT EXISTS uk_call_source ON agent_bot_call_record(source, source_id);
-- 类型、会话、状态分别支持自增主键分页。
CREATE INDEX IF NOT EXISTS idx_call_type ON agent_bot_call_record(type, create_time, id);
CREATE INDEX IF NOT EXISTS idx_call_session ON agent_bot_call_record(session_Id, create_time, id);
CREATE INDEX IF NOT EXISTS idx_call_status ON agent_bot_call_record(status, create_time, id);

-- 按调用时间及主键稳定分页。
CREATE INDEX IF NOT EXISTS idx_call_time ON agent_bot_call_record(create_time, id);

-- 普通接口按来源、原始 UTC 微秒和执行标识稳定分页。
CREATE INDEX IF NOT EXISTS idx_call_source_created ON agent_bot_call_record(source, created_at_utc, execution_id);

-- END unified-call-records

