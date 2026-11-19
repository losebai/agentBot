-- 用途：为既有 SQLite 工具步骤增加脱敏入参和返回值。
-- 执行顺序：Agent 目录与记录初始化后、新版本服务启动前执行一次。
-- 数据影响：仅增加可空 JSON 文本列，不重建或删除表，不改写历史步骤。
-- 两项字段在同一事务增加；历史空值表示未记录。
BEGIN IMMEDIATE;
-- 入参须为合法 JSON，记录前递归去除凭据。
ALTER TABLE agent_bot_agent_step ADD COLUMN arguments TEXT DEFAULT NULL
  CHECK (arguments IS NULL OR json_valid(arguments));
-- 返回值保存业务正文、错误状态与公开附件元数据，不保存二进制。
ALTER TABLE agent_bot_agent_step ADD COLUMN result TEXT DEFAULT NULL
  CHECK (result IS NULL OR json_valid(result));
COMMIT;
