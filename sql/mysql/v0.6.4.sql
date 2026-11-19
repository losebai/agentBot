-- 用途：0.6.4 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN knowledge-review-index
-- 用途：为知识审核后台提供可索引的状态投影，避免每轮扫描调用记录 JSON。
-- 执行顺序：完成 0.6.3 及之前调用记录迁移后，由 0.6.4 启动升级清单执行。
-- 数据影响：仅增加虚拟生成列和二级索引，不改写调用正文、用量、请求快照或审核状态。
ALTER TABLE agent_bot_call_record ADD COLUMN knowledge_review_status VARCHAR(16)
GENERATED ALWAYS AS (
    JSON_UNQUOTE(JSON_EXTRACT(data, '$.knowledge_review.status'))
) VIRTUAL COMMENT '知识审核状态投影；无审核标记时为空';
-- 待审核状态领取及已收录分页均按该索引定位，避免解析全部归档 JSON。
CREATE INDEX idx_call_knowledge_review
    ON agent_bot_call_record (knowledge_review_status, id)
    COMMENT '按知识审核状态领取和分页';

-- END knowledge-review-index

