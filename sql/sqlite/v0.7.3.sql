-- BEGIN agent-mood-recovery-v1
-- 在人物档案与心情建表后执行；保留原分，从升级时开始为既有低分计时。
ALTER TABLE agent_bot_agent_mood ADD COLUMN recovery_started_at BIGINT NULL; -- 恢复区间起点（UTC 秒）
UPDATE agent_bot_agent_mood SET recovery_started_at=unixepoch()
WHERE score<80 AND recovery_started_at IS NULL;
-- END agent-mood-recovery-v1

-- BEGIN auto-speak-call-origin-v1
-- 用途：为独立 LLM 自动发言决策补写业务来源，系统调用页不再显示内部存储标识。
-- 顺序：在 call-record-classification-v1 后执行；只处理缺少 call_origin 的历史记录。
-- 数据影响：仅更新 data.call_origin，不改分类、模型、用量、时间或权限；重复执行无变化。
UPDATE agent_bot_call_record
SET data=json_set(COALESCE(data, '{}'), '$.call_origin', 'auto_speak')
WHERE source='python:agent_bot_ai_session'
  AND substr(request_id, 1, 14)='auto-decision-'
  AND json_extract(data, '$.call_origin') IS NULL;
-- END auto-speak-call-origin-v1
