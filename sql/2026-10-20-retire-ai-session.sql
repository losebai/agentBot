-- 用途：移除已合并到统一调用归档的旧普通执行表。
-- 执行顺序：完成增量、records merge-ai-sessions、逐条全字段校验及完整备份，
-- 确认所有后台已切换新版且不再读写旧表后显式执行；不要忽略 SQL 错误。
-- 数据影响：永久删除 agent_bot_ai_session；保留统一归档、Agent 执行及步骤、记忆和队列。
-- 以下只检查目标字段；不替代迁移覆盖、原始 UTC 微秒和备份校验。
SELECT source, source_id, created_at_utc FROM agent_bot_call_record LIMIT 0;
DROP TABLE IF EXISTS agent_bot_ai_session;
