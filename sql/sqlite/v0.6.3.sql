-- 用途：0.6.3 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN persistent-agent
-- 用途：为完整 0.6.2 业务库增加持续身份、任务、情节及审批审计；由显式升级清单执行。
-- 顺序：现有任务恢复及调用分类迁移之后；数据影响仅新增表，不启用自主循环、不改身份或密钥。
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_profile (
  -- 稳定身份主键，修改设定不改变此标识
  id CHAR(32) NOT NULL PRIMARY KEY,
  -- 会话密钥派生命名空间，换密钥保留旧记录但不重新认领
  namespace CHAR(64) NOT NULL,
  -- 同一命名空间的可信机器人、会话、用户摘要
  owner_key CHAR(64) NOT NULL,
  -- 管理设定乐观锁版本，不因工作线程更新进度而推进
  revision INTEGER NOT NULL,
  -- 受信绑定、设定、宿主策略、自我状态及预算计数
  document_json TEXT NOT NULL CHECK(json_valid(document_json)),
  -- 下次事件发现与复盘时间，UTC
  next_wake_at DATETIME NOT NULL,
  -- 创建UTC时间
  created_at DATETIME NOT NULL,
  -- 最近状态提交UTC时间
  updated_at DATETIME NOT NULL,
  -- 唯一约束避免重启后创建重复身份
  UNIQUE(namespace,owner_key)
);
-- 索引仅检索当前密钥空间的到期唤醒
CREATE INDEX IF NOT EXISTS idx_autonomy_wake ON agent_bot_autonomy_profile(namespace,next_wake_at,id);
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_task (
  -- 持久任务主键，同时作为汇报幂等标识
  id CHAR(32) NOT NULL PRIMARY KEY,
  -- 所属固定身份，外键阻止身份被随意删除
  profile_id CHAR(32) NOT NULL REFERENCES agent_bot_autonomy_profile(id),
  -- 创建事件或请求的幂等键
  request_id VARCHAR(128) NOT NULL,
  -- 审批和计划变更版本
  revision INTEGER NOT NULL,
  -- pending/running/retry/blocked/approval/succeeded/failed/cancelled
  status VARCHAR(16) NOT NULL,
  -- 目标、计划、已完成步骤、原始身份版本和错误
  document_json TEXT NOT NULL CHECK(json_valid(document_json)),
  -- 当前步骤已领取次数，完成步骤后清零
  attempts INTEGER NOT NULL,
  -- 拒绝旧工作线程迟到提交的随机租约令牌
  lease_token CHAR(32) NULL,
  -- 执行租约结束UTC时间，网络超时必须小于该值
  lease_expires_at DATETIME NULL,
  -- 重试或定时执行UTC时间
  next_run_at DATETIME NOT NULL,
  -- 创建UTC时间
  created_at DATETIME NOT NULL,
  -- 最近提交UTC时间
  updated_at DATETIME NOT NULL,
  -- 同一身份的创建事件仅产生一个任务
  UNIQUE(profile_id,request_id)
);
-- 调度索引支持到期任务及中断租约恢复
CREATE INDEX IF NOT EXISTS idx_autonomy_task_due ON agent_bot_autonomy_task(profile_id,status,next_run_at);
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_episode (
  -- 情节主键，由身份和来源事件确定
  id CHAR(32) NOT NULL PRIMARY KEY,
  -- 可信身份绑定
  profile_id CHAR(32) NOT NULL REFERENCES agent_bot_autonomy_profile(id),
  -- 去重后的来源事件标识
  event_id VARCHAR(128) NOT NULL,
  -- 原始来源、发生时间、摘要和任务意图
  document_json TEXT NOT NULL CHECK(json_valid(document_json)),
  -- 有限保留原情节的到期UTC时间，不影响已确认长期事实
  expires_at DATETIME NOT NULL,
  -- 创建UTC时间
  created_at DATETIME NOT NULL,
  -- 同一来源不会重复归档或发现任务
  UNIQUE(profile_id,event_id)
);
-- 过期索引支持有界情节遗忘，不扫描长期事实正文
CREATE INDEX IF NOT EXISTS idx_autonomy_episode_expiry ON agent_bot_autonomy_episode(profile_id,expires_at);
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_proposal (
  -- 事实提取提案主键
  id CHAR(32) NOT NULL PRIMARY KEY,
  -- 所属身份
  profile_id CHAR(32) NOT NULL REFERENCES agent_bot_autonomy_profile(id),
  -- 来源情节，不删除情节记录以保留证据关联
  episode_id CHAR(32) NOT NULL REFERENCES agent_bot_autonomy_episode(id),
  -- 申请/执行/完成/拒绝/人工核对状态
  status VARCHAR(16) NOT NULL,
  -- 提案审批版本
  revision INTEGER NOT NULL,
  -- 有来源绑定的操作及最终回执；不保存模型凭据
  document_json TEXT NOT NULL CHECK(json_valid(document_json)),
  -- 创建UTC时间
  created_at DATETIME NOT NULL
);
-- 审批列表按身份和状态定位
CREATE INDEX IF NOT EXISTS idx_autonomy_proposal_status ON agent_bot_autonomy_proposal(profile_id,status,created_at);
CREATE TABLE IF NOT EXISTS agent_bot_autonomy_audit (
  -- 审计主键，UTC时间前缀加随机后缀，支持稳定倒序分页
  id CHAR(32) NOT NULL PRIMARY KEY,
  -- 审计所属身份
  profile_id CHAR(32) NOT NULL REFERENCES agent_bot_autonomy_profile(id),
  -- 事件类型，不记录供应商原始异常或密钥
  kind VARCHAR(40) NOT NULL,
  -- 对应任务或提案；空值表示身份级事件
  subject_id CHAR(32) NULL,
  -- 版本快照、状态变化或评估结果
  document_json TEXT NOT NULL CHECK(json_valid(document_json)),
  -- 事件UTC时间
  created_at DATETIME NOT NULL
);
-- 审计支持按身份和时间进行有限分页
CREATE INDEX IF NOT EXISTS idx_autonomy_audit_time ON agent_bot_autonomy_audit(profile_id,created_at,id);

-- END persistent-agent

-- BEGIN agent-portrait
-- 用途：持久保存角色人物图；在 Agent 基础表建立后执行。
-- 升级起点：已完成基础升级的 0.6.3 数据库；新增独立表，不改写既有角色和密钥。
-- 数据影响：图片随角色保存事务更新，不参与临时媒体过期清理；删除角色时级联删除。
CREATE TABLE IF NOT EXISTS agent_bot_agent_portrait (
  -- 所属角色主键，一角色一张图；主键保证唯一，外键级联删除专属图片。
  agent_id INTEGER PRIMARY KEY REFERENCES agent_bot_agent(id) ON DELETE CASCADE,
  -- 经解码校验的 PNG、JPEG 或 WebP 类型。
  mime_type TEXT NOT NULL,
  -- 原始图片字节，应用限制最大五 MiB。
  image_data BLOB NOT NULL,
  -- 内容摘要，用于界面图片版本与完整性核对。
  sha256 TEXT NOT NULL,
  -- 图片更新 UTC 时间。
  updated_at DATETIME NOT NULL
);

-- END agent-portrait

-- BEGIN job-agent-execution
-- 用途：为定时 Agent 增加角色代码及无密钥授权快照；升级起点为已有 Job 的 0.6.3。
-- 顺序：启动清单在原迁移后按字段检查执行；保留全部任务，旧文本任务两字段均为空。
-- 数据影响：不修改旧任务、配置或密钥；无新增索引及外键，角色删除后执行明确失败。
-- 角色代码允许为空；不建立角色外键，保留删除角色后的历史任务审计。
ALTER TABLE agent_bot_job ADD COLUMN agent_code TEXT COLLATE NOCASE NULL;
-- 授权快照只保存 JSON 工具名单和远程服务白名单，旧任务为空表示沿用旧文本语义。
ALTER TABLE agent_bot_job ADD COLUMN execution_context TEXT NULL CHECK (execution_context IS NULL OR json_valid(execution_context));

-- END job-agent-execution

-- BEGIN call-record-read-indexes
-- 用途：优化调用记录列表、精确计数及同会话请求详情的读取。
-- 顺序：完整 0.6.2 或 0.6.3 业务库完成分类增量后，由启动清单在同一事务执行。
-- 影响：仅原地新增虚拟生成列和索引，不重建表、不改写正文、JSON 或关联身份。
-- 索引首次建立扫描已有记录，后续随写入及更新自动维护筛选结果。
ALTER TABLE agent_bot_call_record ADD COLUMN is_failure_explanation INTEGER
GENERATED ALWAYS AS (
  CASE WHEN COALESCE(JSON_EXTRACT(data, '$.call_origin'), '')
    IN ('failure_explanation', '"failure_explanation"') THEN 1 ELSE 0 END
) VIRTUAL; -- 是否为独立失败说明子调用；列表隐藏，原调用详情保留关联
-- 可见性及分类均由索引维护，计数和分页筛选无需解析历史大 JSON。
CREATE INDEX idx_call_visible_system_time ON agent_bot_call_record
(is_failure_explanation, system_kind, create_time, id);
-- 请求只在同会话内关联，避免详情按主键或整个会话扫描历史。
CREATE INDEX idx_call_session_request ON agent_bot_call_record(session_Id, request_id);

-- END call-record-read-indexes

-- BEGIN job-recurring
-- 用途：为完整 0.6.3 Job 结构增加周期调度；先完成 job-agent-execution 与读取索引增量。
-- 顺序：启动清单检查后原地增加字段及索引，全部语句在同一升级事务中提交。
-- 数据影响：保留旧任务、结果和回执；旧行默认一次性，不重建表，不自动启用周期。
-- 周期首条任务标识，各次执行共享此值；一次性任务为空。
ALTER TABLE agent_bot_job ADD COLUMN schedule_id TEXT NULL;
-- 固定间隔秒数由任务契约校验为60至31536000；一次性任务为空。
ALTER TABLE agent_bot_job ADD COLUMN repeat_interval_seconds INTEGER NULL;
-- 取消或执行失败统一关闭周期；旧任务默认关闭。
ALTER TABLE agent_bot_job ADD COLUMN repeat_enabled INTEGER NOT NULL DEFAULT 0;
-- 唯一索引保证同一周期同一计划时间只生成一项；空周期不影响一次性任务。
CREATE UNIQUE INDEX uk_job_schedule_run ON agent_bot_job (schedule_id,run_at);

-- END job-recurring

