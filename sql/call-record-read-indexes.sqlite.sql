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
