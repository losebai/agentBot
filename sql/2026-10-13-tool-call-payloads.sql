-- 用途：为既有 MySQL 工具步骤增加脱敏入参和返回值。
-- 执行顺序：Agent 目录与记录初始化后、新版本服务启动前执行一次。
-- 数据影响：仅增加两个可空 JSON 列，不重建或删除表，不改写历史步骤。
-- 历史空值表示未记录，取消或异常没有实际返回时明确保存结果未知信息。
ALTER TABLE agent_bot_agent_step
  ADD COLUMN arguments JSON NULL DEFAULT NULL
    COMMENT '工具调用的脱敏入参；历史空值表示未记录' AFTER summary,
  ADD COLUMN result JSON NULL DEFAULT NULL
    COMMENT '脱敏返回值或未知结果错误信息；不包含媒体二进制' AFTER arguments;
