-- 用途：记录全部实际出站消息及平台发送前占位，按会话代际隔离上下文。
-- 顺序：已有 MySQL 部署备份后手动执行，chat_memory_session 必须已包含 generation_id。
-- 数据影响：只新增表和索引，不修改旧记忆或素材，不自动补写历史发送记录。
-- 不建立会话或素材外键：重置会话与清理素材不能删除审计和发送去重回执。
CREATE TABLE IF NOT EXISTS chat_sent_message (
    id BIGINT NOT NULL AUTO_INCREMENT COMMENT '日志主键，相同完成时间下保持确定顺序',
    session_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL COMMENT '匿名会话标识，禁止跨会话读取',
    generation_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '发送任务绑定的原会话代际',
    delivery_id CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '稳定投递身份的 SHA256，重试不重发',
    request_id VARCHAR(128) COLLATE utf8mb4_bin NULL COMMENT '关联原用户请求，独立通知可为空',
    message_id VARCHAR(128) COLLATE utf8mb4_bin NULL COMMENT '平台确认的消息标识，平台未返回时为空',
    content MEDIUMTEXT NOT NULL COMMENT '实际发送文字和结构化素材元数据，不内嵌图片原件',
    material_ids MEDIUMTEXT NOT NULL COMMENT '本条消息引用的持久素材标识 JSON 数组',
    status VARCHAR(16) COLLATE utf8mb4_bin NOT NULL COMMENT 'pending 为结果未知占位，sent 为已确认',
    created_at DATETIME(6) NOT NULL COMMENT '占位创建或首次确认完成时间，统一使用 UTC',
    -- 自增主键用于完成时间相同的日志稳定排序。
    PRIMARY KEY (id),
    -- 并发发送及任务重试只允许一个发送占位。
    UNIQUE KEY uk_chat_sent_message_delivery (delivery_id),
    -- 当前会话代际只读取成功投递，按完成时间分页。
    KEY idx_chat_sent_message_sessiongen (session_id,generation_id,status,created_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='全部 QQ 出站消息及不确定发送占位';
