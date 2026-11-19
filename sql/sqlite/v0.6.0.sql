-- 用途：0.6.0 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN agent-evolution
-- 长期互动演化增量：完整旧业务库先完成已登记历史迁移，再由启动升级器执行本脚本。
-- 仅新增演化配置、匿名画像和因果事件，不改写原角色、凭据、记忆或历史数据。
-- 新库完整初始化含同样结构；表和索引允许中断后重入，不扫描历史 SQL。

-- 每个 Agent 的独立启停配置；无配置行时应用默认启用，空画像不改变旧行为。
CREATE TABLE IF NOT EXISTS agent_bot_evolution_config (
    agent_id BIGINT PRIMARY KEY, -- 真实 Agent；随删除级联清理
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)), -- 暂停同时停止学习和应用
    revision BIGINT NOT NULL DEFAULT 1, -- 管理配置的乐观锁版本
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE
);

-- 画像按 Agent、匿名用户隔离，不能以一个群友的意见改变其他人的互动习惯。
CREATE TABLE IF NOT EXISTS agent_bot_evolution_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT, -- 稳定分页及审计标识
    agent_id BIGINT NOT NULL, -- 所属 Agent
    subject_key CHAR(64) NOT NULL, -- 会话密钥命名空间中的匿名用户摘要
    traits TEXT NOT NULL, -- 四个固定表达维度，值域为负三至三
    revision BIGINT NOT NULL DEFAULT 1, -- 行为变化和重置递增
    UNIQUE (agent_id,subject_key), -- 同一 Agent 的同一主体只有一个画像
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE
);

-- 原始反馈、实际变化和重置共享有序事件流，变化保留全部参与反馈的主键。
CREATE TABLE IF NOT EXISTS agent_bot_evolution_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, -- 因果引用与分页主键
    profile_id BIGINT NOT NULL, -- 画像归属
    source_key VARCHAR(64) NOT NULL, -- 服务端真实事件匿名摘要，内部操作使用随机标识
    kind VARCHAR(16) NOT NULL CHECK (kind IN ('feedback','change','reset')), -- 事件类型
    dimension VARCHAR(16) NOT NULL, -- 固定维度；重置使用空串
    direction INTEGER NOT NULL CHECK (direction BETWEEN -1 AND 1), -- 明确反馈的方向
    excerpt VARCHAR(300) NOT NULL, -- 完整明确反馈句或固定变化原因
    observed_at DATETIME NOT NULL, -- UTC 来源时间，不由模型填写
    consumed INTEGER NOT NULL DEFAULT 0 CHECK (consumed IN (0,1)), -- 防止证据重复驱动变化
    before_value INTEGER NULL, -- 变化前档位，仅变化事件填写
    after_value INTEGER NULL, -- 变化后档位，仅变化事件填写
    evidence_ids TEXT NOT NULL, -- 变化所依据的真实反馈主键数组
    UNIQUE (profile_id,source_key,dimension,kind), -- 同一来源重放不重复累计
    FOREIGN KEY (profile_id) REFERENCES agent_bot_evolution_profile(id) ON DELETE CASCADE
);
-- 只读取当前画像、维度的未消费证据，并按来源时间选择九十天窗口。
CREATE INDEX IF NOT EXISTS idx_evolution_pending
    ON agent_bot_evolution_event(profile_id,dimension,kind,consumed,observed_at);

-- END agent-evolution

-- BEGIN evolution-independent
-- 可选角色关联升级：在 agent-evolution-v1 完成后执行，再核验完整初始化结构。
-- 新增范围、状态与记录表，复制旧配置及证据 ID；旧三表原样保留，不重建或删除数据。
-- 新库初始化包含相同结构；所有插入按稳定键去重，允许中断后重入。
CREATE TABLE IF NOT EXISTS agent_bot_evolution_scope (
    scope_key VARCHAR(80) PRIMARY KEY, -- global 为通用范围，agent:ID 为历史或可选角色范围
    agent_id BIGINT NULL UNIQUE, -- 可选角色关联；删除角色只解除关联
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)), -- 本范围的学习和应用开关
    revision BIGINT NOT NULL DEFAULT 0, -- 配置乐观锁；零代表尚未显式保存
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS agent_bot_evolution_state (
    id INTEGER PRIMARY KEY AUTOINCREMENT, -- 保留旧画像 ID，保证历史链接有效
    scope_key VARCHAR(80) NOT NULL, -- 范围与用户共同隔离状态
    subject_key CHAR(64) NOT NULL, -- 真实用户的匿名命名空间
    traits TEXT NOT NULL, -- 四个固定表达维度的有界档位
    revision BIGINT NOT NULL DEFAULT 1, -- 行为变化和重置版本
    UNIQUE (scope_key,subject_key), -- 同一范围内用户只有一个状态
    FOREIGN KEY (scope_key) REFERENCES agent_bot_evolution_scope(scope_key)
);
CREATE TABLE IF NOT EXISTS agent_bot_evolution_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT, -- 保留旧事件主键和因果引用
    profile_id BIGINT NOT NULL, -- 所属演化状态
    source_key VARCHAR(64) NOT NULL, -- 服务端真实来源匿名摘要
    kind VARCHAR(16) NOT NULL CHECK (kind IN ('feedback','change','reset')), -- 反馈、变化或重置
    dimension VARCHAR(16) NOT NULL, -- 固定维度，重置为空
    direction INTEGER NOT NULL CHECK (direction BETWEEN -1 AND 1), -- 有界方向
    excerpt VARCHAR(300) NOT NULL, -- 原始反馈或固定原因
    observed_at DATETIME NOT NULL, -- 真实 UTC 来源时间或变化时间
    consumed INTEGER NOT NULL DEFAULT 0 CHECK (consumed IN (0,1)), -- 防止旧证据重复生效
    before_value INTEGER NULL, -- 变化前档位
    after_value INTEGER NULL, -- 变化后档位
    evidence_ids TEXT NOT NULL, -- 真实反馈主键数组，迁移不重编号
    UNIQUE (profile_id,source_key,dimension,kind), -- 原始来源重放去重
    FOREIGN KEY (profile_id) REFERENCES agent_bot_evolution_state(id)
);
-- 按状态和维度选取未消费的九十天证据。
CREATE INDEX IF NOT EXISTS idx_evolution_record_pending
    ON agent_bot_evolution_record(profile_id,dimension,kind,consumed,observed_at);
-- 按事件类型和主键支持管理记录列表倒序分页。
CREATE INDEX IF NOT EXISTS idx_evolution_record_kind ON agent_bot_evolution_record(kind,id);

-- 无角色的新部署也具备可独立使用的通用范围。
INSERT INTO agent_bot_evolution_scope (scope_key,agent_id,enabled,revision)
SELECT 'global',NULL,1,0 WHERE NOT EXISTS (
    SELECT 1 FROM agent_bot_evolution_scope WHERE scope_key='global'
);
-- 只复制尚未登记的旧角色范围，不覆盖升级中断后已提交的新状态。
INSERT INTO agent_bot_evolution_scope (scope_key,agent_id,enabled,revision)
SELECT 'agent:' || a.id,a.id,COALESCE(c.enabled,1),COALESCE(c.revision,0)
FROM agent_bot_agent a LEFT JOIN agent_bot_evolution_config c ON c.agent_id=a.id
WHERE NOT EXISTS (SELECT 1 FROM agent_bot_evolution_scope s WHERE s.agent_id=a.id);
INSERT INTO agent_bot_evolution_state (id,scope_key,subject_key,traits,revision)
SELECT p.id,'agent:' || p.agent_id,p.subject_key,p.traits,p.revision
FROM agent_bot_evolution_profile p
WHERE NOT EXISTS (SELECT 1 FROM agent_bot_evolution_state n WHERE n.id=p.id);
INSERT INTO agent_bot_evolution_record
    (id,profile_id,source_key,kind,dimension,direction,excerpt,observed_at,
     consumed,before_value,after_value,evidence_ids)
SELECT e.id,e.profile_id,e.source_key,e.kind,e.dimension,e.direction,e.excerpt,e.observed_at,
       e.consumed,e.before_value,e.after_value,e.evidence_ids
FROM agent_bot_evolution_event e
WHERE NOT EXISTS (SELECT 1 FROM agent_bot_evolution_record n WHERE n.id=e.id);

-- END evolution-independent

