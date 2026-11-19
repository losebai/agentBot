-- 用途：普通执行归档合并前，为统一调用记录补充原始 UTC 微秒和分页索引。
-- 执行顺序：先备份数据库，执行一次本脚本，再运行 records merge-ai-sessions。
-- 数据影响：只新增可空 UTC 字段和分页索引，保留原始数据；已含字段的新库不能重复执行。
BEGIN IMMEDIATE;
-- 原始执行 UTC 时间保留微秒，未迁移的其他来源允许为空。
ALTER TABLE agent_bot_call_record ADD COLUMN created_at_utc TEXT;
-- 固定普通来源按 UTC 微秒及执行 ID 分页。
CREATE INDEX idx_call_source_created ON agent_bot_call_record(source, created_at_utc, execution_id);
COMMIT;
