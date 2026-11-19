-- 用途：0.6.0 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN agent-evolution
-- 长期互动演化增量：完整旧业务库先完成已登记历史迁移，再由启动升级器执行本脚本。
-- 仅新增演化表，不改写原角色、凭据、记忆或历史；新库初始化包含相同结构。
-- CREATE TABLE IF NOT EXISTS 支持 MySQL 隐式提交后的重入；最终核验失败即停止启动。
CREATE TABLE IF NOT EXISTS agent_bot_evolution_config (
    agent_id BIGINT UNSIGNED PRIMARY KEY COMMENT '真实 Agent；随删除级联清理',
    enabled TINYINT NOT NULL DEFAULT 1 COMMENT '暂停同时停止学习和应用',
    revision BIGINT NOT NULL DEFAULT 1 COMMENT '管理配置乐观锁版本',
    -- 外键防止孤立配置或 Agent 删除后身份复用。
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE,
    CHECK (enabled IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Agent 演化启停配置；无行时默认启用';

CREATE TABLE IF NOT EXISTS agent_bot_evolution_profile (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '稳定分页和审计标识',
    agent_id BIGINT UNSIGNED NOT NULL COMMENT '所属 Agent',
    subject_key CHAR(64) NOT NULL COMMENT '会话密钥命名空间中的匿名用户摘要',
    traits TEXT NOT NULL COMMENT '四个固定表达维度；档位负三至三',
    revision BIGINT NOT NULL DEFAULT 1 COMMENT '实际行为变化或重置时递增',
    -- 唯一键隔离 Agent 与用户，禁止跨用户共享画像。
    UNIQUE KEY uq_evolution_subject (agent_id,subject_key),
    -- Agent 删除时释放对应画像，不能保留孤立人格。
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='按 Agent 和匿名用户隔离的演化状态';

CREATE TABLE IF NOT EXISTS agent_bot_evolution_event (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '因果引用及分页主键',
    profile_id BIGINT UNSIGNED NOT NULL COMMENT '所属画像',
    source_key VARCHAR(64) NOT NULL COMMENT '真实来源匿名摘要；内部操作用随机标识',
    kind VARCHAR(16) NOT NULL COMMENT 'feedback 反馈、change 变化、reset 重置',
    dimension VARCHAR(16) NOT NULL COMMENT '固定维度；重置为空串',
    direction TINYINT NOT NULL COMMENT '反馈方向负一、零或一',
    excerpt VARCHAR(300) NOT NULL COMMENT '完整明确反馈句或固定原因',
    observed_at DATETIME(6) NOT NULL COMMENT '真实来源 UTC 时间',
    consumed TINYINT NOT NULL DEFAULT 0 COMMENT '证据已消费后不能再次推动变化',
    before_value TINYINT NULL COMMENT '变化前档位',
    after_value TINYINT NULL COMMENT '变化后档位',
    evidence_ids TEXT NOT NULL COMMENT '参与本次变化的真实反馈主键数组',
    -- 去重索引保证请求重放不能虚增独立证据。
    UNIQUE KEY uq_evolution_source (profile_id,source_key,dimension,kind),
    -- 按画像和维度检索未消费的近期反馈。
    KEY idx_evolution_pending (profile_id,dimension,kind,consumed,observed_at),
    -- 画像删除时一并删除其证据，避免匿名主体跨生命周期复用。
    FOREIGN KEY (profile_id) REFERENCES agent_bot_evolution_profile(id) ON DELETE CASCADE,
    CHECK (kind IN ('feedback','change','reset')),
    CHECK (direction BETWEEN -1 AND 1),
    CHECK (consumed IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='演化原始反馈、因果变化和重置事件';

-- END agent-evolution

-- BEGIN evolution-independent
-- 可选角色关联升级：在 agent-evolution-v1 后执行，再核验完整初始化结构。
-- 新增范围、状态和记录，保留旧表及旧画像、事件 ID，不改写原角色或凭据。
-- 建表可重入，复制按稳定键去重；MySQL DDL 中断后只补齐未完成步骤。
CREATE TABLE IF NOT EXISTS agent_bot_evolution_scope (
    scope_key VARCHAR(80) COLLATE utf8mb4_bin PRIMARY KEY COMMENT 'global 通用；agent:ID 为可选角色范围',
    agent_id BIGINT UNSIGNED NULL UNIQUE COMMENT '可选角色关联；删除只解除关联',
    enabled TINYINT NOT NULL DEFAULT 1 COMMENT '本范围学习和应用开关',
    revision BIGINT NOT NULL DEFAULT 0 COMMENT '配置乐观锁；零为未显式保存',
    -- 可选外键保留角色删除后的演化状态与历史。
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE SET NULL,
    CHECK (enabled IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='不依赖角色的通用或可选关联演化范围';
CREATE TABLE IF NOT EXISTS agent_bot_evolution_state (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '保留旧画像 ID',
    scope_key VARCHAR(80) COLLATE utf8mb4_bin NOT NULL COMMENT '所属演化范围',
    subject_key CHAR(64) NOT NULL COMMENT '真实用户匿名命名空间',
    traits TEXT NOT NULL COMMENT '固定表达维度的有界档位',
    revision BIGINT NOT NULL DEFAULT 1 COMMENT '行为变化和重置版本',
    -- 唯一索引防止同范围同用户产生多个状态。
    UNIQUE KEY uq_evolution_state_subject (scope_key,subject_key),
    -- 范围为状态的持久身份，不随角色删除。
    FOREIGN KEY (scope_key) REFERENCES agent_bot_evolution_scope(scope_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='通用或可选角色范围内的用户演化状态';
CREATE TABLE IF NOT EXISTS agent_bot_evolution_record (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '保留旧事件主键和因果引用',
    profile_id BIGINT UNSIGNED NOT NULL COMMENT '所属演化状态',
    source_key VARCHAR(64) NOT NULL COMMENT '真实来源匿名摘要',
    kind VARCHAR(16) NOT NULL COMMENT 'feedback 反馈、change 变化、reset 重置',
    dimension VARCHAR(16) NOT NULL COMMENT '固定维度；重置为空',
    direction TINYINT NOT NULL COMMENT '有界方向',
    excerpt VARCHAR(300) NOT NULL COMMENT '真实原话或固定原因',
    observed_at DATETIME(6) NOT NULL COMMENT '真实 UTC 来源时间或变化时间',
    consumed TINYINT NOT NULL DEFAULT 0 COMMENT '防止旧证据重复生效',
    before_value TINYINT NULL COMMENT '变化前档位',
    after_value TINYINT NULL COMMENT '变化后档位',
    evidence_ids TEXT NOT NULL COMMENT '真实反馈主键数组，迁移不重编号',
    -- 同状态同来源同维度去重，重放不能虚增证据。
    UNIQUE KEY uq_evolution_record_source (profile_id,source_key,dimension,kind),
    -- 状态机按维度、消费标记和来源时间选取证据。
    KEY idx_evolution_record_pending (profile_id,dimension,kind,consumed,observed_at),
    -- 管理列表按类型倒序分页。
    KEY idx_evolution_record_kind (kind,id),
    -- 外键保留状态与因果记录的归属，应用不提供删除审计入口。
    FOREIGN KEY (profile_id) REFERENCES agent_bot_evolution_state(id),
    CHECK (kind IN ('feedback','change','reset')),
    CHECK (direction BETWEEN -1 AND 1),
    CHECK (consumed IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='跨演化范围可查询的因果记录';

-- 通用范围不需要任何角色，可直接学习和管理。
INSERT INTO agent_bot_evolution_scope (scope_key,agent_id,enabled,revision)
SELECT 'global',NULL,1,0 WHERE NOT EXISTS (
    SELECT 1 FROM agent_bot_evolution_scope WHERE scope_key='global'
);
-- 原关联作为可选范围保留，只补齐未复制的配置和状态，不覆盖新记录。
INSERT INTO agent_bot_evolution_scope (scope_key,agent_id,enabled,revision)
SELECT CONCAT('agent:',a.id),a.id,COALESCE(c.enabled,1),COALESCE(c.revision,0)
FROM agent_bot_agent a LEFT JOIN agent_bot_evolution_config c ON c.agent_id=a.id
WHERE NOT EXISTS (SELECT 1 FROM agent_bot_evolution_scope s WHERE s.agent_id=a.id);
INSERT INTO agent_bot_evolution_state (id,scope_key,subject_key,traits,revision)
SELECT p.id,CONCAT('agent:',p.agent_id),p.subject_key,p.traits,p.revision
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

