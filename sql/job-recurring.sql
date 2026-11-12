-- 用途：为完整 0.6.3 Job 结构增加周期调度；先完成 job-agent-execution 与读取索引增量。
-- 顺序：由启动清单逐列、逐索引检查后执行；MySQL DDL 中断后仅恢复缺失项。
-- 数据影响：保留旧任务、结果和回执；旧行默认一次性，不自动建立或启用周期。
ALTER TABLE agent_bot_job ADD COLUMN schedule_id CHAR(32) COLLATE utf8mb4_bin NULL COMMENT '周期首条任务标识，各次独立执行共享此值；一次性任务为空';
ALTER TABLE agent_bot_job ADD COLUMN repeat_interval_seconds INT UNSIGNED NULL COMMENT '周期固定间隔秒数，60至31536000；一次性任务为空';
ALTER TABLE agent_bot_job ADD COLUMN repeat_enabled TINYINT NOT NULL DEFAULT 0 COMMENT '周期是否启用，取消或执行失败时统一关闭；旧任务默认关闭';
-- 唯一索引阻止同一周期同一计划时间生成多项任务；空周期允许既有一次性任务。
CREATE UNIQUE INDEX uk_job_schedule_run ON agent_bot_job (schedule_id,run_at);
