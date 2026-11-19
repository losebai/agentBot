-- 用途：0.6.2 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN provider-user-agent
-- 为既有模型供应商增加自定义 User-Agent。
-- 升级起点：0.6.2 及更早、尚未执行 provider-user-agent-v1 的数据库。
-- 执行顺序：由启动迁移清单在供应商表初始化后执行。
-- 数据影响：既有供应商写入空默认值，继续沿用 HTTP 客户端默认 User-Agent。

ALTER TABLE agent_bot_ai_provider
  ADD COLUMN user_agent VARCHAR(512) NOT NULL DEFAULT ''
  COMMENT '请求上游时使用的自定义 User-Agent，空值沿用客户端默认值'
  AFTER base_url;

-- END provider-user-agent

-- BEGIN job-recovery
-- 用途：为已有一次性任务增加执行租约与审计；由版本清单在旧任务表之后执行。
-- 数据影响：仅新增表与索引，保留原任务、身份、结果和投递回执；不回填虚构执行记录。
CREATE TABLE IF NOT EXISTS agent_bot_job_attempt (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '随机执行租约标识，拒绝旧执行器迟到提交',
  job_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '所属持久任务标识',
  status VARCHAR(16) NOT NULL COMMENT '执行状态 RUNNING、SUCCEEDED、FAILED、INTERRUPTED、CANCELLED',
  started_at DATETIME(6) NOT NULL COMMENT '领取时间，UTC',
  lease_expires_at DATETIME(6) NOT NULL COMMENT '执行权过期时间，UTC；晚于模型硬超时',
  completed_at DATETIME(6) NULL COMMENT '执行结束或确认中断时间，UTC',
  error_code VARCHAR(100) NULL COMMENT '稳定脱敏错误码，不记录凭据或供应商异常正文',
  -- 主键使每次执行拥有独立令牌；任务索引支持恢复次数统计与审计查询。
  PRIMARY KEY (id),
  KEY idx_job_attempt_history (job_id,started_at,id),
  -- 审计依附原任务，禁止删除仍有执行历史的任务。
  CONSTRAINT fk_job_attempt_job FOREIGN KEY (job_id) REFERENCES agent_bot_job(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='定时任务执行租约和恢复审计';

-- END job-recovery

-- BEGIN call-record-classification
-- 用途：为统一调用归档建立可索引分类，消除每次计数时的 JSON 全表解析。
-- 顺序：完整旧业务库完成既有增量后，由启动清单执行；新库已包含相同定义。
-- 影响：只新增虚拟生成列和索引，建索引扫描旧记录，不改写正文、JSON、类型或密钥。
-- 历史决策与指令标记沿用旧查询规则，决策优先；NULL 代表普通对话。
-- 两条 DDL 不可直接重复执行；启动升级器按列和索引状态恢复 MySQL 中断。
ALTER TABLE agent_bot_call_record ADD COLUMN system_kind VARCHAR(16) COLLATE utf8mb4_bin
GENERATED ALWAYS AS (
  CASE WHEN (
    type = 'auto_speak'
    OR source = 'python:agent_bot_auto_speak_decision'
    OR SUBSTR(request_id, 1, 14) = 'auto-decision-'
    OR JSON_EXTRACT(data, '$.type') IN ('auto_speak_decision', '"auto_speak_decision"')
    OR JSON_EXTRACT(data, '$.system_kind') IN ('auto_speak', '"auto_speak"')
    OR (JSON_EXTRACT(request_context, '$.state') IS NOT NULL
        AND JSON_EXTRACT(data, '$.shouldSpeak') IS NOT NULL)
  ) THEN 'auto_speak' WHEN (
    COALESCE(JSON_EXTRACT(data, '$.system_kind') IN ('command', '"command"'), 0)
    OR JSON_EXTRACT(data, '$.original_data.system_kind') IN ('command', '"command"')
    OR SUBSTR(request_id, 1, 11) = 'qq-summary-'
    OR SUBSTR(request_id, 1, 8) = 'qq-draw-'
    OR SUBSTR(session_Id, -15) = ':quoted-summary'
    OR (SUBSTR(request_id, 1, 9) = 'qq-reply-' AND SUBSTR(content, 1, 1) = '/')
  ) THEN 'command' ELSE NULL END
) VIRTUAL COMMENT '系统分类：auto_speak、command；NULL 为普通对话，兼容历史标记';
-- 分类前缀用于精确计数，时间和主键用于分类后的稳定分页。
CREATE INDEX idx_call_system_time ON agent_bot_call_record(system_kind, create_time, id)
COMMENT '按系统分类计数和时间稳定分页，避免逐条解析归档 JSON';

-- END call-record-classification

