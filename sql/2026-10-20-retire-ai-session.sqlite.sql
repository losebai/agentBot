-- 用途：移除已合并到统一调用归档的旧普通执行表。
-- 执行顺序：完成增量、records merge-ai-sessions、逐条全字段校验及完整备份，
-- 确认所有后台已切换新版且不再读写旧表后显式执行；不要忽略 SQL 错误。
-- 数据影响：永久删除旧普通执行表，保留其他所有业务表。
-- 以下只检查目标字段；不替代数据及备份校验；出错时由执行方回滚。
BEGIN IMMEDIATE;
SELECT source, source_id, created_at_utc FROM agent_bot_call_record LIMIT 0;
DROP TABLE IF EXISTS agent_bot_ai_session;
COMMIT;
