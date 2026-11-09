-- 用途：为定时 Agent 增加角色代码及无密钥授权快照；升级起点为已有 Job 的 0.6.3。
-- 顺序：启动清单在原迁移后按字段检查执行；保留全部任务，旧文本任务两字段均为空。
-- 数据影响：不修改旧任务、配置或密钥；无新增索引及外键，角色删除后执行明确失败。
ALTER TABLE agent_bot_job ADD COLUMN agent_code VARCHAR(64) NULL COMMENT '创建时的 Agent 代码，新任务为空时使用原模型与提示执行';
ALTER TABLE agent_bot_job ADD COLUMN execution_context JSON NULL COMMENT '无密钥的创建时工具授权上限和远程服务白名单，旧文本任务为空';
