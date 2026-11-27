-- 用途：在历史迁移后新增共享人物档案及 Agent 心情；不改写原记忆或配置。
-- BEGIN person-profile-mood-v1
CREATE TABLE IF NOT EXISTS agent_bot_person_profile (
    scope_key VARCHAR(80) NOT NULL PRIMARY KEY, -- 档案范围键，全局或租户唯一
    content TEXT NULL, -- 按共享记忆归纳的人物档案，空值表示证据不足
    evidence_digest CHAR(64) NOT NULL -- 生成时使用的记忆快照摘要
);

CREATE TABLE IF NOT EXISTS agent_bot_agent_mood (
    agent_id BIGINT NOT NULL PRIMARY KEY, -- Agent 主键，保证心情隔离
    score INTEGER NOT NULL DEFAULT 80 CHECK (score BETWEEN 0 AND 100), -- 当前心情
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE -- 回收心情
);

CREATE TABLE IF NOT EXISTS agent_bot_agent_mood_event (
    agent_id BIGINT NOT NULL, -- 已评分互动所属 Agent
    source_key CHAR(64) NOT NULL, -- 可信互动的匿名摘要
    PRIMARY KEY (agent_id,source_key), -- 同一 Agent 的同一互动最多计分一次
    FOREIGN KEY (agent_id) REFERENCES agent_bot_agent_mood(agent_id) ON DELETE CASCADE
);
-- END person-profile-mood-v1
