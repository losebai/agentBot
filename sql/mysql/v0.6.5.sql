-- 用途：0.6.5 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：仅为 MCP 服务增加系统提示词规则，不改写既有连接或授权。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN mcp-usage-prompt
-- 用途：保存 MCP 服务级使用规则，供模型系统提示词说明何时以及如何调用服务。
-- 执行顺序：完成既有 MCP 目录结构后执行；历史服务统一使用空规则。
-- 数据影响：新增非空文本列，既有数据填充为空字符串。
ALTER TABLE agent_bot_mcp
    ADD COLUMN usage_prompt MEDIUMTEXT NOT NULL
    COMMENT 'MCP 服务使用规则，注入模型系统提示词';

-- END mcp-usage-prompt
