-- 用途：显式移除已由 chat_session_context 替代的四张旧会话上下文表。
-- 执行顺序：停用旧服务、完成历史迁移并校验摘要、当前消息、请求与投递身份，
-- 再校验旧原文均有调用记录或可恢复备份，备份四张旧表及新表后执行；不要忽略 SQL 错误。
-- 数据影响：永久删除下列四张旧表及其数据，保留统一上下文、长期记忆、调用归档和队列表。
-- 本脚本不自动迁移或判断备份是否完整，不能替代上述停服、备份及数据覆盖核对步骤。
-- 先检查目标结构；缺少新表时必须中止，禁止继续删除旧表。
SELECT session_id, generation_id, messages_json, memory_summary, deliveries_json
FROM chat_session_context LIMIT 0;

-- 一次 DDL 仅删除固定旧表；不存在的旧表允许重复清理，不关闭外键检查。
DROP TABLE IF EXISTS chat_sent_message, chat_memory_receipt, chat_memory_turn, chat_memory_session;
