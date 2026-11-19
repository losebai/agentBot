-- 用途：普通执行归档合并前，为统一调用记录补充原始 UTC 微秒和分页索引。
-- 执行顺序：先备份旧执行表及统一归档，执行一次本脚本，再运行 records merge-ai-sessions。
-- 数据影响：只新增可空字段和索引；保留现有 ID、北京时间、正文、请求快照和全部旧表。
-- 普通启动不执行升级；已包含此字段的新库不得重复执行 ADD COLUMN。
ALTER TABLE agent_bot_call_record
    ADD COLUMN created_at_utc DATETIME(6) NULL DEFAULT NULL
        COMMENT '普通执行原始UTC时间，保留微秒；其他历史来源可空',
    ADD INDEX idx_call_source_created (source, created_at_utc, execution_id)
        COMMENT '普通来源按原始UTC微秒和执行标识分页';
