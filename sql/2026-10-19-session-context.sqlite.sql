-- 用途：统一保存当前会话接收和发送上下文，每个 session 仅一行，不设置过期时间。
-- 顺序：已有 SQLite 部署先停止服务并备份，再执行本脚本及显式历史迁移工具。
-- 数据影响：仅新增表，不删除旧会话、轮次、出站记录，不覆盖已有统一上下文。
CREATE TABLE IF NOT EXISTS chat_session_context (
    -- 会话唯一标识，并发合并由短写事务串行提交。
    session_id TEXT NOT NULL PRIMARY KEY,
    -- 仅显式清空时切换，隔离旧后台任务。
    generation_id TEXT NOT NULL,
    -- 按消息时间及稳定序号排序的双向上下文。
    messages_json TEXT NOT NULL,
    -- 超出近期窗口的历史摘要。
    memory_summary TEXT NOT NULL,
    -- 摘要快照序号，不拒绝普通消息并发更新。
    memory_revision INTEGER NOT NULL DEFAULT 0,
    -- 请求去重、发送占位及回执，不再依赖出站正文表。
    deliveries_json TEXT NOT NULL,
    -- UTC 创建时间。
    create_time DATETIME NOT NULL,
    -- UTC 最近合并时间，不用于自动过期。
    update_time DATETIME NOT NULL
);
