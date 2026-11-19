-- 用途：显式移除已由 chat_session_context 替代的四张旧会话上下文表。
-- 执行顺序：停用旧服务、完成历史迁移并校验摘要、当前消息、请求与投递身份，
-- 再校验旧原文均有调用记录或可恢复备份，备份整个数据库后执行；不要忽略 SQL 错误。
-- 数据影响：永久删除四张旧表及其数据，保留统一上下文、长期记忆、调用归档和队列表。
-- 本脚本不自动迁移或判断备份是否完整，不能替代上述停服、备份及数据覆盖核对步骤。
-- 写事务使四张表一并提交；目标表缺失或任一步失败时由执行方回滚。
BEGIN IMMEDIATE;
SELECT session_id, generation_id, messages_json, memory_summary, deliveries_json
FROM chat_session_context LIMIT 0;
DROP TABLE IF EXISTS chat_sent_message;
DROP TABLE IF EXISTS chat_memory_receipt;
DROP TABLE IF EXISTS chat_memory_turn;
DROP TABLE IF EXISTS chat_memory_session;
COMMIT;
