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
