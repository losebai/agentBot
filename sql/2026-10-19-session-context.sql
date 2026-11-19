-- 用途：统一保存当前会话接收和发送上下文，每个 session 仅一行，不设置过期时间。
-- 顺序：已有 MySQL 部署先停止服务并备份，再执行本脚本及显式历史迁移工具。
-- 数据影响：仅新增表，不删除旧会话、轮次、出站记录，不覆盖已有统一上下文。
CREATE TABLE IF NOT EXISTS chat_session_context (
    session_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL COMMENT '会话唯一标识，同一会话并发更新同一行',
    generation_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '仅显式清空时切换，隔离旧后台任务',
    messages_json MEDIUMTEXT NOT NULL COMMENT '按消息时间和稳定序号排列的双向上下文 JSON',
    memory_summary MEDIUMTEXT NOT NULL COMMENT '超出近期窗口后的历史摘要',
    memory_revision BIGINT NOT NULL DEFAULT 0 COMMENT '摘要快照序号，仅防止旧压缩结果覆盖新摘要',
    deliveries_json MEDIUMTEXT NOT NULL COMMENT '请求去重、发送占位及回执 JSON，不另存发送正文表',
    create_time DATETIME(6) NOT NULL COMMENT '会话创建时间，UTC',
    update_time DATETIME(6) NOT NULL COMMENT '最近合并时间，UTC，不用于自动过期',
    -- 主键保证每个 session 仅一行，并为短事务合并提供行锁。
    PRIMARY KEY (session_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='无过期的统一会话上下文';
