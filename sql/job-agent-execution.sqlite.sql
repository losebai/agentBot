-- 用途：为定时 Agent 增加角色代码及无密钥授权快照；升级起点为已有 Job 的 0.6.3。
-- 顺序：启动清单在原迁移后按字段检查执行；保留全部任务，旧文本任务两字段均为空。
-- 数据影响：不修改旧任务、配置或密钥；无新增索引及外键，角色删除后执行明确失败。
-- 角色代码允许为空；不建立角色外键，保留删除角色后的历史任务审计。
ALTER TABLE agent_bot_job ADD COLUMN agent_code TEXT COLLATE NOCASE NULL;
-- 授权快照只保存 JSON 工具名单和远程服务白名单，旧任务为空表示沿用旧文本语义。
ALTER TABLE agent_bot_job ADD COLUMN execution_context TEXT NULL CHECK (execution_context IS NULL OR json_valid(execution_context));
