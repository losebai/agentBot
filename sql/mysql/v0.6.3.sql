-- 用途：0.6.3 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN persistent-agent
-- 用途：为完整 0.6.2 业务库增加持续身份、任务、情节及审批审计；由显式升级清单执行。
-- 顺序：现有任务恢复及调用分类迁移之后；仅新增表，不改旧数据、身份、密钥或启用状态。
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_profile (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '固定身份主键，修订设定不改变标识',
  namespace CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '会话密钥派生命名空间',
  owner_key CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '可信机器人、会话与用户摘要',
  revision INT NOT NULL COMMENT '管理设定及审批乐观锁版本',
  document_json JSON NOT NULL COMMENT '身份、受信绑定、策略、运行状态及预算计数',
  next_wake_at DATETIME(6) NOT NULL COMMENT '下次发现和复盘UTC时间',
  created_at DATETIME(6) NOT NULL COMMENT '创建UTC时间',
  updated_at DATETIME(6) NOT NULL COMMENT '最近状态提交UTC时间',
  PRIMARY KEY(id),
  -- 唯一约束防止重启后重复认领；索引只唤醒到期身份。
  UNIQUE KEY uq_autonomy_owner(namespace,owner_key),
  KEY idx_autonomy_wake(namespace,next_wake_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='持续身份与宿主策略和动态状态';
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_task (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '任务及汇报幂等标识',
  profile_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '所属持续身份',
  request_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL COMMENT '原始创建事件幂等键',
  revision INT NOT NULL COMMENT '审批及计划修订版本',
  status VARCHAR(16) NOT NULL COMMENT 'pending/running/retry/blocked/approval/succeeded/failed/cancelled',
  document_json JSON NOT NULL COMMENT '目标、计划、步骤检查点和身份快照',
  attempts INT NOT NULL COMMENT '当前步骤领取次数，完成后清零',
  lease_token CHAR(32) COLLATE utf8mb4_bin NULL COMMENT '随机执行令牌，拒绝迟到提交',
  lease_expires_at DATETIME(6) NULL COMMENT '执行权到期UTC时间，晚于网络超时',
  next_run_at DATETIME(6) NOT NULL COMMENT '重试或定时执行UTC时间',
  created_at DATETIME(6) NOT NULL COMMENT '创建UTC时间',
  updated_at DATETIME(6) NOT NULL COMMENT '最近提交UTC时间',
  PRIMARY KEY(id),
  -- 请求唯一键防重复发现；调度索引支持过期租约恢复。
  UNIQUE KEY uq_autonomy_task_request(profile_id,request_id),
  KEY idx_autonomy_task_due(profile_id,status,next_run_at),
  -- 保留任务所有权，禁止删除仍有任务的身份。
  CONSTRAINT fk_autonomy_task_profile FOREIGN KEY(profile_id) REFERENCES agent_bot_autonomy_profile(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='可恢复的自主任务和逐步执行检查点';
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_episode (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '身份及来源事件派生的情节标识',
  profile_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '可信固定身份',
  event_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL COMMENT '来源事件标识',
  document_json JSON NOT NULL COMMENT '来源、原文、摘要及用户任务意图',
  expires_at DATETIME(6) NOT NULL COMMENT '原情节到期UTC时间，不影响已确认事实',
  created_at DATETIME(6) NOT NULL COMMENT '创建UTC时间',
  PRIMARY KEY(id),
  -- 来源唯一约束防止重复归档；到期索引支持有限遗忘。
  UNIQUE KEY uq_autonomy_episode_event(profile_id,event_id),
  KEY idx_autonomy_episode_expiry(profile_id,expires_at),
  CONSTRAINT fk_autonomy_episode_profile FOREIGN KEY(profile_id) REFERENCES agent_bot_autonomy_profile(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='有来源和保留期限的情节记忆';
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_proposal (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '事实提取提案标识',
  profile_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '所属身份',
  episode_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '可追踪来源情节',
  status VARCHAR(16) NOT NULL COMMENT 'pending/applying/applied/rejected/review',
  revision INT NOT NULL COMMENT '审批所见版本',
  document_json JSON NOT NULL COMMENT '操作参数、证据绑定和执行回执',
  created_at DATETIME(6) NOT NULL COMMENT '创建UTC时间',
  PRIMARY KEY(id),
  -- 状态索引支持管理员查询待核对提案。
  KEY idx_autonomy_proposal_status(profile_id,status,created_at),
  -- 来源记录保留墓碑以维持审计关系。
  CONSTRAINT fk_autonomy_proposal_profile FOREIGN KEY(profile_id) REFERENCES agent_bot_autonomy_profile(id),
  CONSTRAINT fk_autonomy_proposal_episode FOREIGN KEY(episode_id) REFERENCES agent_bot_autonomy_episode(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='有版本审批和来源验证的长期事实提案';
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_audit (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT 'UTC时间前缀加随机后缀，支持稳定倒序分页',
  profile_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '所属身份',
  kind VARCHAR(40) NOT NULL COMMENT '受控事件类型',
  subject_id CHAR(32) COLLATE utf8mb4_bin NULL COMMENT '对应任务或提案标识',
  document_json JSON NOT NULL COMMENT '身份版本、状态变化或评估结果',
  created_at DATETIME(6) NOT NULL COMMENT '事件UTC时间',
  PRIMARY KEY(id),
  -- 时间索引支持有界审计分页。
  KEY idx_autonomy_audit_time(profile_id,created_at,id),
  CONSTRAINT fk_autonomy_audit_profile FOREIGN KEY(profile_id) REFERENCES agent_bot_autonomy_profile(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='自主行为与身份修订不可变审计';

-- END persistent-agent

-- BEGIN agent-portrait
-- 用途：持久保存角色人物图；在 Agent 基础表建立后执行。
-- 升级起点：已完成基础升级的 0.6.3 数据库；新增独立表，不改写既有角色和密钥。
-- 数据影响：图片随角色保存事务更新，不参与临时媒体过期清理；删除角色时级联删除。
CREATE TABLE IF NOT EXISTS agent_bot_agent_portrait (
  agent_id BIGINT UNSIGNED NOT NULL PRIMARY KEY COMMENT '所属角色主键，一角色一张图，主键保证唯一',
  mime_type VARCHAR(32) NOT NULL COMMENT '经解码校验的 PNG、JPEG 或 WebP 类型',
  image_data MEDIUMBLOB NOT NULL COMMENT '原始图片字节，应用限制最大五 MiB',
  sha256 CHAR(64) NOT NULL COMMENT '内容摘要，用于界面图片版本与完整性核对',
  updated_at DATETIME(6) NOT NULL COMMENT '图片更新 UTC 时间',
  -- 角色删除后同事务移除专属图片，不留下孤立人物图。
  CONSTRAINT fk_agent_portrait_owner FOREIGN KEY (agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色专属持久人物图，不设附件过期时间';

-- END agent-portrait

-- BEGIN job-agent-execution
-- 用途：为定时 Agent 增加角色代码及无密钥授权快照；升级起点为已有 Job 的 0.6.3。
-- 顺序：启动清单在原迁移后按字段检查执行；保留全部任务，旧文本任务两字段均为空。
-- 数据影响：不修改旧任务、配置或密钥；无新增索引及外键，角色删除后执行明确失败。
ALTER TABLE agent_bot_job ADD COLUMN agent_code VARCHAR(64) NULL COMMENT '创建时的 Agent 代码，新任务为空时使用原模型与提示执行';
ALTER TABLE agent_bot_job ADD COLUMN execution_context JSON NULL COMMENT '无密钥的创建时工具授权上限和远程服务白名单，旧文本任务为空';

-- END job-agent-execution

-- BEGIN call-record-read-indexes
-- 用途：优化调用记录列表、精确计数及同会话请求详情的读取。
-- 顺序：完整 0.6.2 或 0.6.3 业务库完成分类增量后，由启动清单执行本补充迁移。
-- 影响：仅新增虚拟生成列和索引；建索引扫描已有记录，不改写正文、JSON 或关联身份。
-- MySQL DDL 可能逐条提交，升级器按已存在的列与索引核验并恢复中断。
ALTER TABLE agent_bot_call_record ADD COLUMN is_failure_explanation TINYINT
GENERATED ALWAYS AS (
  CASE WHEN COALESCE(JSON_EXTRACT(data, '$.call_origin'), '')
    IN ('failure_explanation', '"failure_explanation"') THEN 1 ELSE 0 END
) VIRTUAL COMMENT '是否为独立失败说明子调用；列表隐藏，原调用详情保留关联';
-- 可见性及分类均由索引维护，计数和分页筛选无需解析历史大 JSON。
CREATE INDEX idx_call_visible_system_time ON agent_bot_call_record
(is_failure_explanation, system_kind, create_time, id)
COMMENT '按可见性与系统分类计数和稳定分页，避免读取归档正文';
-- 请求只在同会话内关联，避免详情按主键或整个会话扫描历史。
CREATE INDEX idx_call_session_request ON agent_bot_call_record(session_Id, request_id)
COMMENT '按同会话请求身份定位原调用与失败说明，不跨会话关联';

-- END call-record-read-indexes

-- BEGIN job-recurring
-- 用途：为完整 0.6.3 Job 结构增加周期调度；先完成 job-agent-execution 与读取索引增量。
-- 顺序：由启动清单逐列、逐索引检查后执行；MySQL DDL 中断后仅恢复缺失项。
-- 数据影响：保留旧任务、结果和回执；旧行默认一次性，不自动建立或启用周期。
ALTER TABLE agent_bot_job ADD COLUMN schedule_id CHAR(32) COLLATE utf8mb4_bin NULL COMMENT '周期首条任务标识，各次独立执行共享此值；一次性任务为空';
ALTER TABLE agent_bot_job ADD COLUMN repeat_interval_seconds INT UNSIGNED NULL COMMENT '周期固定间隔秒数，60至31536000；一次性任务为空';
ALTER TABLE agent_bot_job ADD COLUMN repeat_enabled TINYINT NOT NULL DEFAULT 0 COMMENT '周期是否启用，取消或执行失败时统一关闭；旧任务默认关闭';
-- 唯一索引阻止同一周期同一计划时间生成多项任务；空周期允许既有一次性任务。
CREATE UNIQUE INDEX uk_job_schedule_run ON agent_bot_job (schedule_id,run_at);

-- END job-recurring

