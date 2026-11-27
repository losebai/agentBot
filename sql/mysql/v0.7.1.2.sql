-- 用途：在历史迁移后新增共享人物档案及 Agent 心情；不改写原记忆或配置。
-- BEGIN person-profile-mood-v1
CREATE TABLE IF NOT EXISTS agent_bot_person_profile (
    scope_key VARCHAR(80) PRIMARY KEY COMMENT '档案范围键，全局或租户唯一',
    content TEXT NULL COMMENT '按共享记忆归纳的人物档案，空值表示证据不足',
    evidence_digest CHAR(64) NOT NULL COMMENT '生成时使用的记忆快照摘要'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='由共享记忆生成的人物档案';

CREATE TABLE IF NOT EXISTS agent_bot_agent_mood (
    agent_id BIGINT UNSIGNED PRIMARY KEY COMMENT 'Agent 主键，保证心情隔离',
    score TINYINT UNSIGNED NOT NULL DEFAULT 80 COMMENT '当前心情，范围 0 至 100',
    -- 删除 Agent 时回收心情状态。
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE,
    CHECK (score BETWEEN 0 AND 100)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='按 Agent 保存的当前心情';

CREATE TABLE IF NOT EXISTS agent_bot_agent_mood_event (
    agent_id BIGINT UNSIGNED NOT NULL COMMENT '已评分互动所属 Agent',
    source_key CHAR(64) NOT NULL COMMENT '可信互动的匿名摘要',
    -- 同一 Agent 的同一互动最多计分一次。
    PRIMARY KEY (agent_id,source_key),
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent_mood(agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='防止重复计分的互动来源';
-- END person-profile-mood-v1
