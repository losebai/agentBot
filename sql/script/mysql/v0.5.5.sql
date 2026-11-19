-- 用途：汇集截至 0.5.5 的手动过渡脚本及迁移测试旧结构。
-- 起点：按所选片段的原说明核对旧库；各片段不构成连续升级顺序。
-- 执行：只选择所需片段；禁止整文件执行，禁止自动执行旧表退役片段。
-- 数据影响：原始语句不变；退役片段会删除旧表，须先完成数据迁移与核验。

-- BEGIN agent-model-routing
-- 用途：为既有 MySQL Agent 增加图片理解和显式错误转发模型。
-- 执行顺序：在 Agent、模型目录初始化后、启动新版本服务前执行一次。
-- 数据影响：只增加可空列与外键，不删除或重建表，不修改历史模型绑定。
-- 空图片模型继续使用 model_id；空备用模型保持失败即返回，不开启自动转发。
ALTER TABLE agent_bot_agent
  ADD COLUMN vision_model_id BIGINT UNSIGNED NULL DEFAULT NULL
    COMMENT '图片理解模型；空值沿用聊天模型' AFTER model_id,
  ADD COLUMN fallback_model_id BIGINT UNSIGNED NULL DEFAULT NULL
    COMMENT '错误转发模型；空值禁用转发，每请求最多接管一次' AFTER vision_model_id,
  -- 路由外键保护引用完整性，阻止删除正在被 Agent 使用的模型。
  ADD CONSTRAINT fk_agent_vision_model FOREIGN KEY(vision_model_id) REFERENCES agent_bot_ai_model(id),
  ADD CONSTRAINT fk_agent_fallback_model FOREIGN KEY(fallback_model_id) REFERENCES agent_bot_ai_model(id);

-- END agent-model-routing

-- BEGIN agent_bot_agent_init
-- 用途：初始化独立 agentBot 自有表，保留已有数据。

-- 执行顺序：AI 初始化、Agent 初始化、媒体初始化；已建表使用注释增量脚本。

-- 管理员显式执行；建表会申请元数据锁，服务启动不自动执行。

CREATE TABLE IF NOT EXISTS agent_bot_agent_run (
  execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY COMMENT '执行标识，三十二位十六进制',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的会话标识',
  request_id VARCHAR(256) NOT NULL COMMENT '调用方请求标识',
  entry VARCHAR(16) NOT NULL COMMENT '调用入口：管理端或机器人',
  model VARCHAR(255) NOT NULL COMMENT '实际使用的模型标识',
  backend VARCHAR(32) NOT NULL COMMENT '执行后端标识',
  status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  usage JSON NOT NULL COMMENT '令牌用量统计',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  error_code VARCHAR(100) NULL COMMENT '稳定错误代码',
  prompt MEDIUMTEXT NOT NULL COMMENT '用户输入文本',
  content MEDIUMTEXT NOT NULL COMMENT '模型输出文本',
  revisions JSON NOT NULL COMMENT '本次执行使用的配置版本快照',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  KEY idx_agent_run_created(created_at, execution_id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  KEY idx_agent_run_session(session_id, created_at, execution_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智能体执行记录';

CREATE TABLE IF NOT EXISTS agent_bot_agent_step (
  execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '执行标识，三十二位十六进制',
  sequence INT NOT NULL COMMENT '执行内递增事件序号',
  turn INT NOT NULL COMMENT '模型调用轮次',
  kind VARCHAR(32) NOT NULL COMMENT '步骤事件类型',
  tool VARCHAR(200) NULL COMMENT '工具名称',
  call_id VARCHAR(256) NULL COMMENT '模型工具调用标识',
  status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  summary VARCHAR(1000) NOT NULL COMMENT '脱敏后的步骤摘要',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  PRIMARY KEY(execution_id,sequence),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_step_run FOREIGN KEY(execution_id) REFERENCES agent_bot_agent_run(execution_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智能体执行步骤';

CREATE TABLE IF NOT EXISTS agent_bot_skill (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  name VARCHAR(200) NOT NULL COMMENT '显示名称',
  description VARCHAR(2000) NOT NULL COMMENT '中文用途说明',
  category VARCHAR(64) NOT NULL COMMENT '功能分类',
  system_prompt MEDIUMTEXT NOT NULL COMMENT '系统提示词',
  sample_prompt MEDIUMTEXT NOT NULL COMMENT '示例提示词',
  tools JSON NOT NULL COMMENT '允许使用的本地工具列表',
  enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='技能目录';

CREATE TABLE IF NOT EXISTS agent_bot_mcp (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  code VARCHAR(64) COLLATE utf8mb4_bin NOT NULL UNIQUE COMMENT '区分大小写的唯一代码',
  name VARCHAR(200) NOT NULL COMMENT '显示名称',
  description VARCHAR(2000) NOT NULL COMMENT '中文用途说明',
  category VARCHAR(16) NOT NULL COMMENT '功能分类',
  transport VARCHAR(16) NOT NULL COMMENT '远程工具传输方式',
  endpoint VARCHAR(512) NOT NULL COMMENT '远程工具服务端点',
  credential_ref VARCHAR(128) NULL COMMENT '环境凭据引用，不保存密钥',
  allowed_tools JSON NOT NULL COMMENT '允许使用的远程工具列表',
  search_tool VARCHAR(100) NULL COMMENT '搜索工具名称',
  timeout_seconds INT NOT NULL COMMENT '调用超时时间，单位秒',
  required TINYINT NOT NULL DEFAULT 0 COMMENT '是否为执行必需服务',
  enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='远程工具服务目录';

CREATE TABLE IF NOT EXISTS agent_bot_agent (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  code VARCHAR(64) COLLATE utf8mb4_bin NOT NULL UNIQUE COMMENT '区分大小写的唯一代码',
  name VARCHAR(200) NOT NULL COMMENT '显示名称',
  description VARCHAR(2000) NOT NULL COMMENT '中文用途说明',
  system_prompt MEDIUMTEXT NOT NULL COMMENT '系统提示词',
  model_id BIGINT UNSIGNED NOT NULL COMMENT '关联的模型主键',
  tools JSON NOT NULL COMMENT '允许使用的本地工具列表',
  max_steps INT NOT NULL COMMENT '最大工具调用轮次',
  options JSON NOT NULL COMMENT '模型生成参数',
  enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_model FOREIGN KEY(model_id) REFERENCES agent_bot_ai_model(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智能体配置';

CREATE TABLE IF NOT EXISTS agent_bot_agent_skill (
  agent_id BIGINT UNSIGNED NOT NULL COMMENT '关联的智能体主键',
  skill_id BIGINT UNSIGNED NOT NULL COMMENT '关联的技能主键',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  PRIMARY KEY(agent_id,skill_id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_skill_agent FOREIGN KEY(agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE,
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_skill_skill FOREIGN KEY(skill_id) REFERENCES agent_bot_skill(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智能体技能关联';

CREATE TABLE IF NOT EXISTS agent_bot_agent_mcp (
  agent_id BIGINT UNSIGNED NOT NULL COMMENT '关联的智能体主键',
  mcp_id BIGINT UNSIGNED NOT NULL COMMENT '关联的远程工具主键',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  PRIMARY KEY(agent_id,mcp_id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_mcp_agent FOREIGN KEY(agent_id) REFERENCES agent_bot_agent(id) ON DELETE CASCADE,
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_mcp_mcp FOREIGN KEY(mcp_id) REFERENCES agent_bot_mcp(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智能体远程工具关联';

-- END agent_bot_agent_init

-- BEGIN agent_bot_ai_init
-- 用途：初始化独立 agentBot 自有表，保留已有数据。

-- 执行顺序：AI 初始化、Agent 初始化、媒体初始化；已建表使用注释增量脚本。

-- 管理员显式执行；建表会申请元数据锁，服务启动不自动执行。

CREATE TABLE IF NOT EXISTS agent_bot_ai_provider (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  name VARCHAR(100) COLLATE utf8mb4_bin NOT NULL COMMENT '显示名称',
  protocol VARCHAR(32) NOT NULL COMMENT '供应商接口协议',
  base_url VARCHAR(2048) NOT NULL COMMENT '供应商接口根地址',
  credential_ref VARCHAR(128) NULL COMMENT '环境凭据引用，不保存密钥',
  enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  description VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '中文用途说明',
  revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  PRIMARY KEY (id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  UNIQUE KEY uq_provider_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型供应商配置';

CREATE TABLE IF NOT EXISTS agent_bot_ai_model (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  alias VARCHAR(200) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的模型别名',
  upstream_model VARCHAR(200) COLLATE utf8mb4_bin NOT NULL COMMENT '上游实际模型标识',
  provider_id BIGINT UNSIGNED NOT NULL COMMENT '所属供应商主键',
  enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  PRIMARY KEY (id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  UNIQUE KEY uq_model_alias (alias),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  CONSTRAINT fk_agent_bot_model_provider FOREIGN KEY (provider_id) REFERENCES agent_bot_ai_provider (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型别名目录';

CREATE TABLE IF NOT EXISTS agent_bot_ai_session (
  execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '执行标识，三十二位十六进制',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的会话标识',
  request_id VARCHAR(256) NOT NULL COMMENT '调用方请求标识',
  configured_model VARCHAR(200) NOT NULL COMMENT '请求指定的模型别名',
  model VARCHAR(255) NOT NULL COMMENT '实际使用的模型标识',
  status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  usage JSON NOT NULL COMMENT '令牌用量统计',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  error_code VARCHAR(100) NULL COMMENT '稳定错误代码',
  prompt MEDIUMTEXT NOT NULL COMMENT '用户输入文本',
  content MEDIUMTEXT NOT NULL COMMENT '模型输出文本',
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  PRIMARY KEY (execution_id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  KEY idx_session_created (session_id, created_at, execution_id),
  -- 主键保证唯一，索引支持稳定分页，外键约束关联数据完整性。
  KEY idx_created (created_at, execution_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='普通文本调用记录';

-- END agent_bot_ai_init

-- BEGIN agent_bot_media_init
-- 第四阶段媒体表：在独立 agentBot 库依次执行 AI、Agent 初始化脚本后手动执行本脚本。
-- 仅创建不存在的表，不搬迁旧数据。媒体能力默认禁用，文件字节不存入数据库。
CREATE TABLE IF NOT EXISTS agent_bot_ai_model_media (
  model_id BIGINT UNSIGNED NOT NULL COMMENT '所属模型标识，同模型版本一起更新',
  vision_enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否明确启用图片理解能力',
  image_api_profile VARCHAR(32) NOT NULL DEFAULT 'none' COMMENT '图片接口类型：none、gpt-image 或 legacy-b64',
  audio_chat_enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用对话音频输出',
  PRIMARY KEY (model_id),
  -- 能力记录随模型删除，避免遗留无归属配置。
  CONSTRAINT fk_media_model FOREIGN KEY (model_id) REFERENCES agent_bot_ai_model(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型媒体能力配置';

CREATE TABLE IF NOT EXISTS agent_bot_media_run (
  execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '媒体执行唯一标识',
  entry VARCHAR(16) NOT NULL COMMENT '可信入口：admin 或 qq',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '所属会话标识',
  request_id VARCHAR(256) NOT NULL COMMENT '调用方请求标识，仅用于关联',
  model VARCHAR(255) NOT NULL COMMENT '本次配置的模型别名',
  backend VARCHAR(32) NOT NULL COMMENT '实际执行后端 python-media',
  output_type VARCHAR(16) NOT NULL COMMENT '媒体输出类型 IMAGE 或 AUDIO',
  status VARCHAR(16) NOT NULL COMMENT '状态 running、completed、failed 或 cancelled',
  duration_ms BIGINT UNSIGNED NOT NULL COMMENT '从准备到结束的耗时，单位毫秒',
  prompt MEDIUMTEXT NOT NULL COMMENT '受限用户请求正文，不含媒体字节',
  content MEDIUMTEXT NOT NULL COMMENT '模型返回文字或音频转写正文',
  error_code VARCHAR(100) NULL COMMENT '可公开的稳定错误码',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，统一为 UTC',
  PRIMARY KEY (execution_id),
  -- 时间与唯一标识组成稳定分页游标；会话索引支持过滤。
  KEY idx_media_run_created (created_at,execution_id),
  KEY idx_media_run_session (session_id,created_at,execution_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体生成执行记录';

CREATE TABLE IF NOT EXISTS agent_bot_media_asset (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '服务端生成的随机附件标识',
  entry VARCHAR(16) NOT NULL COMMENT '文件所属入口：admin 或 qq',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '文件所属会话，绑定输入时校验',
  execution_id CHAR(32) COLLATE utf8mb4_bin NULL COMMENT '可空执行标识，与执行类型成对出现',
  execution_kind VARCHAR(16) NULL COMMENT '执行类型 agent 或 media，未绑定时为空',
  purpose VARCHAR(16) NOT NULL COMMENT '附件用途 input 或 output',
  mime_type VARCHAR(64) NOT NULL COMMENT '校验后的媒体类型',
  size_bytes BIGINT UNSIGNED NOT NULL COMMENT '实际文件字节数，用于完整性及配额核对',
  sha256 CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '实际内容的 SHA256 摘要',
  storage_key CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '受限存储键，等于附件标识而非绝对路径',
  status VARCHAR(16) NOT NULL COMMENT '状态 writing、ready、expired 或 failed',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，统一为 UTC',
  expires_at DATETIME(6) NOT NULL COMMENT '到期时间，读取租约释放后方可清理文件',
  PRIMARY KEY (id),
  -- 执行关联支持两类运行记录，归属由服务层校验；清理索引避免扫描正文。
  KEY idx_media_asset_execution (execution_kind,execution_id),
  KEY idx_media_asset_expiry (status,expires_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='受认证媒体文件元数据';

-- END agent_bot_media_init

-- BEGIN agentbot-schema-comments
-- 用途：为既有十张自有表补充中文说明。先执行两份自有初始化 SQL。

-- 仅由管理员显式执行，不自动运行；保留类型、默认值、可空性和已有键。

-- ALTER 会申请元数据锁，建议在维护窗口执行；不重建或清空业务数据。

ALTER TABLE agent_bot_ai_provider
  COMMENT='模型供应商配置',
  MODIFY COLUMN id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  MODIFY COLUMN name VARCHAR(100) COLLATE utf8mb4_bin NOT NULL COMMENT '显示名称',
  MODIFY COLUMN protocol VARCHAR(32) NOT NULL COMMENT '供应商接口协议',
  MODIFY COLUMN base_url VARCHAR(2048) NOT NULL COMMENT '供应商接口根地址',
  MODIFY COLUMN credential_ref VARCHAR(128) NULL COMMENT '环境凭据引用，不保存密钥',
  MODIFY COLUMN enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  MODIFY COLUMN description VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '中文用途说明',
  MODIFY COLUMN revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时';

ALTER TABLE agent_bot_ai_model
  COMMENT='模型别名目录',
  MODIFY COLUMN id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  MODIFY COLUMN alias VARCHAR(200) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的模型别名',
  MODIFY COLUMN upstream_model VARCHAR(200) COLLATE utf8mb4_bin NOT NULL COMMENT '上游实际模型标识',
  MODIFY COLUMN provider_id BIGINT UNSIGNED NOT NULL COMMENT '所属供应商主键',
  MODIFY COLUMN enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  MODIFY COLUMN revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时';

ALTER TABLE agent_bot_ai_session
  COMMENT='普通文本调用记录',
  MODIFY COLUMN execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '执行标识，三十二位十六进制',
  MODIFY COLUMN session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的会话标识',
  MODIFY COLUMN request_id VARCHAR(256) NOT NULL COMMENT '调用方请求标识',
  MODIFY COLUMN configured_model VARCHAR(200) NOT NULL COMMENT '请求指定的模型别名',
  MODIFY COLUMN model VARCHAR(255) NOT NULL COMMENT '实际使用的模型标识',
  MODIFY COLUMN status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  MODIFY COLUMN duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  MODIFY COLUMN usage JSON NOT NULL COMMENT '令牌用量统计',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN error_code VARCHAR(100) NULL COMMENT '稳定错误代码',
  MODIFY COLUMN prompt MEDIUMTEXT NOT NULL COMMENT '用户输入文本',
  MODIFY COLUMN content MEDIUMTEXT NOT NULL COMMENT '模型输出文本';

ALTER TABLE agent_bot_agent_run
  COMMENT='智能体执行记录',
  MODIFY COLUMN execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '执行标识，三十二位十六进制',
  MODIFY COLUMN session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的会话标识',
  MODIFY COLUMN request_id VARCHAR(256) NOT NULL COMMENT '调用方请求标识',
  MODIFY COLUMN entry VARCHAR(16) NOT NULL COMMENT '调用入口：管理端或机器人',
  MODIFY COLUMN model VARCHAR(255) NOT NULL COMMENT '实际使用的模型标识',
  MODIFY COLUMN backend VARCHAR(32) NOT NULL COMMENT '执行后端标识',
  MODIFY COLUMN status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  MODIFY COLUMN duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  MODIFY COLUMN usage JSON NOT NULL COMMENT '令牌用量统计',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN error_code VARCHAR(100) NULL COMMENT '稳定错误代码',
  MODIFY COLUMN prompt MEDIUMTEXT NOT NULL COMMENT '用户输入文本',
  MODIFY COLUMN content MEDIUMTEXT NOT NULL COMMENT '模型输出文本',
  MODIFY COLUMN revisions JSON NOT NULL COMMENT '本次执行使用的配置版本快照';

ALTER TABLE agent_bot_agent_step
  COMMENT='智能体执行步骤',
  MODIFY COLUMN execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '执行标识，三十二位十六进制',
  MODIFY COLUMN sequence INT NOT NULL COMMENT '执行内递增事件序号',
  MODIFY COLUMN turn INT NOT NULL COMMENT '模型调用轮次',
  MODIFY COLUMN kind VARCHAR(32) NOT NULL COMMENT '步骤事件类型',
  MODIFY COLUMN tool VARCHAR(200) NULL COMMENT '工具名称',
  MODIFY COLUMN call_id VARCHAR(256) NULL COMMENT '模型工具调用标识',
  MODIFY COLUMN status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  MODIFY COLUMN duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  MODIFY COLUMN summary VARCHAR(1000) NOT NULL COMMENT '脱敏后的步骤摘要';

ALTER TABLE agent_bot_skill
  COMMENT='技能目录',
  MODIFY COLUMN id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  MODIFY COLUMN name VARCHAR(200) NOT NULL COMMENT '显示名称',
  MODIFY COLUMN description VARCHAR(2000) NOT NULL COMMENT '中文用途说明',
  MODIFY COLUMN category VARCHAR(64) NOT NULL COMMENT '功能分类',
  MODIFY COLUMN system_prompt MEDIUMTEXT NOT NULL COMMENT '系统提示词',
  MODIFY COLUMN sample_prompt MEDIUMTEXT NOT NULL COMMENT '示例提示词',
  MODIFY COLUMN tools JSON NOT NULL COMMENT '允许使用的本地工具列表',
  MODIFY COLUMN enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  MODIFY COLUMN revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时';

ALTER TABLE agent_bot_mcp
  COMMENT='远程工具服务目录',
  MODIFY COLUMN id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  MODIFY COLUMN code VARCHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的唯一代码',
  MODIFY COLUMN name VARCHAR(200) NOT NULL COMMENT '显示名称',
  MODIFY COLUMN description VARCHAR(2000) NOT NULL COMMENT '中文用途说明',
  MODIFY COLUMN category VARCHAR(16) NOT NULL COMMENT '功能分类',
  MODIFY COLUMN transport VARCHAR(16) NOT NULL COMMENT '远程工具传输方式',
  MODIFY COLUMN endpoint VARCHAR(512) NOT NULL COMMENT '远程工具服务端点',
  MODIFY COLUMN credential_ref VARCHAR(128) NULL COMMENT '环境凭据引用，不保存密钥',
  MODIFY COLUMN allowed_tools JSON NOT NULL COMMENT '允许使用的远程工具列表',
  MODIFY COLUMN search_tool VARCHAR(100) NULL COMMENT '搜索工具名称',
  MODIFY COLUMN timeout_seconds INT NOT NULL COMMENT '调用超时时间，单位秒',
  MODIFY COLUMN required TINYINT NOT NULL DEFAULT 0 COMMENT '是否为执行必需服务',
  MODIFY COLUMN enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  MODIFY COLUMN revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时';

ALTER TABLE agent_bot_agent
  COMMENT='智能体配置',
  MODIFY COLUMN id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  MODIFY COLUMN code VARCHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的唯一代码',
  MODIFY COLUMN name VARCHAR(200) NOT NULL COMMENT '显示名称',
  MODIFY COLUMN description VARCHAR(2000) NOT NULL COMMENT '中文用途说明',
  MODIFY COLUMN system_prompt MEDIUMTEXT NOT NULL COMMENT '系统提示词',
  MODIFY COLUMN model_id BIGINT UNSIGNED NOT NULL COMMENT '关联的模型主键',
  MODIFY COLUMN tools JSON NOT NULL COMMENT '允许使用的本地工具列表',
  MODIFY COLUMN max_steps INT NOT NULL COMMENT '最大工具调用轮次',
  MODIFY COLUMN options JSON NOT NULL COMMENT '模型生成参数',
  MODIFY COLUMN enabled TINYINT NOT NULL DEFAULT 0 COMMENT '是否启用：零禁用，一启用',
  MODIFY COLUMN revision BIGINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本，每次修改递增',
  MODIFY COLUMN created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  MODIFY COLUMN updated_at DATETIME(6) NOT NULL COMMENT '更新时间，协调世界时';

ALTER TABLE agent_bot_agent_skill
  COMMENT='智能体技能关联',
  MODIFY COLUMN agent_id BIGINT UNSIGNED NOT NULL COMMENT '关联的智能体主键',
  MODIFY COLUMN skill_id BIGINT UNSIGNED NOT NULL COMMENT '关联的技能主键';

ALTER TABLE agent_bot_agent_mcp
  COMMENT='智能体远程工具关联',
  MODIFY COLUMN agent_id BIGINT UNSIGNED NOT NULL COMMENT '关联的智能体主键',
  MODIFY COLUMN mcp_id BIGINT UNSIGNED NOT NULL COMMENT '关联的远程工具主键';

-- END agentbot-schema-comments

-- BEGIN ai-session-v1
-- 用途：保留普通调用旧执行表原结构，供显式迁移和隔离测试核对。
-- 执行顺序：仅旧数据迁移参考；当前新库不应执行，不含删除或改写。
CREATE TABLE IF NOT EXISTS agent_bot_ai_session (
  execution_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '执行标识，三十二位十六进制',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '区分大小写的会话标识',
  request_id VARCHAR(256) NOT NULL COMMENT '调用方请求标识',
  configured_model VARCHAR(200) NOT NULL COMMENT '请求指定的模型别名',
  model VARCHAR(255) NOT NULL COMMENT '实际使用的模型标识',
  status VARCHAR(16) NOT NULL COMMENT '执行状态：运行中、完成、失败或取消',
  duration_ms BIGINT UNSIGNED NOT NULL COMMENT '执行耗时，单位毫秒',
  `usage` JSON NOT NULL COMMENT '令牌用量统计',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，协调世界时',
  error_code VARCHAR(100) NULL COMMENT '稳定错误代码',
  prompt MEDIUMTEXT NOT NULL COMMENT '用户输入文本',
  content MEDIUMTEXT NOT NULL COMMENT '模型输出文本',
  PRIMARY KEY (execution_id),
  KEY idx_session_created (session_id, created_at, execution_id),
  KEY idx_created (created_at, execution_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='普通文本调用记录';

-- END ai-session-v1

-- BEGIN auto-speak-laya-prompt
-- dispatch-chat Laya 自动发言判断指令默认配置 (MySQL)
-- 本文件幂等补齐配置且不会覆盖已有判断指令。

SELECT GET_LOCK('dispatch_chat_setting', 5);
START TRANSACTION;

INSERT INTO `dispatch_chat_setting` (`config_key`, `config_value`, `description`) VALUES
    (
        'dispatch_chat_auto_speak_laya_prompt',
        '"结合自动发言会话历史和当前群聊，判断现在是否适合主动发言；仅当发言自然、有明确价值且不会打扰群聊时选择 speak，否则选择 silent。"',
        '自动发言 Laya 判断指令'
    )
ON DUPLICATE KEY UPDATE
    `description` = VALUES(`description`);

UPDATE `dispatch_chat_setting_revision`
SET `revision` = `revision` + 1
WHERE `id` = 1;

COMMIT;
SELECT RELEASE_LOCK('dispatch_chat_setting');

-- END auto-speak-laya-prompt

-- BEGIN auto-speak-trigger-mode
-- dispatch-chat Laya 自动发言触发模式默认配置 (MySQL)
-- 本文件幂等补齐字段且不会覆盖已有值；默认继续使用 interval 模式。

SELECT GET_LOCK('dispatch_chat_setting', 5);
START TRANSACTION;

INSERT INTO `dispatch_chat_setting` (`config_key`, `config_value`, `description`) VALUES
    (
        'dispatch_chat_auto_speak_trigger_mode',
        '"interval"',
        '自动发言触发模式 (interval 或 message)'
    )
ON DUPLICATE KEY UPDATE
    `description` = VALUES(`description`);

UPDATE `dispatch_chat_setting_revision`
SET `revision` = `revision` + 1
WHERE `id` = 1;

COMMIT;
SELECT RELEASE_LOCK('dispatch_chat_setting');

-- END auto-speak-trigger-mode

-- BEGIN chat-index-names
-- 用途：修复旧 dispatch 表改名后遗留的索引名称，使记忆和工作流启动校验与初始化 SQL 一致。
-- 执行顺序：选中当前项目数据库后执行，可重复执行；新库直接使用 agent_bot_init.sql。
-- 数据影响：仅在旧索引存在且新名称不存在时原位重命名，不改字段、唯一性或索引顺序，不修改历史记录。
-- 新旧名称同时存在时保留已有索引，避免名称冲突；不通过删除索引修复命名问题。

-- chat_memory_session：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_session' AND INDEX_NAME = 'idx_dispatch_chat_memory_session_expires')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_session' AND INDEX_NAME = 'idx_chat_memory_session_expires'),
  'ALTER TABLE `chat_memory_session` RENAME INDEX `idx_dispatch_chat_memory_session_expires` TO `idx_chat_memory_session_expires`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_memory_turn：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_turn' AND INDEX_NAME = 'idx_dispatch_chat_memory_turn_session_id')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_turn' AND INDEX_NAME = 'idx_chat_memory_turn_session_id'),
  'ALTER TABLE `chat_memory_turn` RENAME INDEX `idx_dispatch_chat_memory_turn_session_id` TO `idx_chat_memory_turn_session_id`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_memory_turn：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_turn' AND INDEX_NAME = 'uk_dispatch_chat_memory_turn_request')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_turn' AND INDEX_NAME = 'uk_chat_memory_turn_request'),
  'ALTER TABLE `chat_memory_turn` RENAME INDEX `uk_dispatch_chat_memory_turn_request` TO `uk_chat_memory_turn_request`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_memory_receipt：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_receipt' AND INDEX_NAME = 'idx_dispatch_chat_memory_receipt_expires')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_memory_receipt' AND INDEX_NAME = 'idx_chat_memory_receipt_expires'),
  'ALTER TABLE `chat_memory_receipt` RENAME INDEX `idx_dispatch_chat_memory_receipt_expires` TO `idx_chat_memory_receipt_expires`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_group_context：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_group_context' AND INDEX_NAME = 'idx_dispatch_chat_group_context_expires')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_group_context' AND INDEX_NAME = 'idx_chat_group_context_expires'),
  'ALTER TABLE `chat_group_context` RENAME INDEX `idx_dispatch_chat_group_context_expires` TO `idx_chat_group_context_expires`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_group_member：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_group_member' AND INDEX_NAME = 'idx_dispatch_chat_group_member_user')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_group_member' AND INDEX_NAME = 'idx_chat_group_member_user'),
  'ALTER TABLE `chat_group_member` RENAME INDEX `idx_dispatch_chat_group_member_user` TO `idx_chat_group_member_user`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_workflow：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_workflow' AND INDEX_NAME = 'idx_dispatch_chat_workflow_enabled')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_workflow' AND INDEX_NAME = 'idx_chat_workflow_enabled'),
  'ALTER TABLE `chat_workflow` RENAME INDEX `idx_dispatch_chat_workflow_enabled` TO `idx_chat_workflow_enabled`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_workflow：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_workflow' AND INDEX_NAME = 'uk_dispatch_chat_workflow_key')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_workflow' AND INDEX_NAME = 'uk_chat_workflow_key'),
  'ALTER TABLE `chat_workflow` RENAME INDEX `uk_dispatch_chat_workflow_key` TO `uk_chat_workflow_key`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- chat_workflow：沿用原索引的查询或唯一约束用途，只统一名称。
SET @chat_index_sql = IF(
  EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
         WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_workflow' AND INDEX_NAME = 'uk_dispatch_chat_workflow_content_sha256')
  AND NOT EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chat_workflow' AND INDEX_NAME = 'uk_chat_workflow_content_sha256'),
  'ALTER TABLE `chat_workflow` RENAME INDEX `uk_dispatch_chat_workflow_content_sha256` TO `uk_chat_workflow_content_sha256`',
  'SELECT 1'
);
PREPARE chat_index_statement FROM @chat_index_sql;
EXECUTE chat_index_statement;
DEALLOCATE PREPARE chat_index_statement;

-- END chat-index-names

-- BEGIN dispatch-chat-workflow
CREATE TABLE IF NOT EXISTS `dispatch_chat_workflow` (
    `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键',
    `workflow_key` VARCHAR(128) NOT NULL COMMENT '稳定工作流键',
    `display_name` VARCHAR(256) NOT NULL COMMENT '工作流显示名称',
    `source_file` VARCHAR(512) NOT NULL COMMENT '导入来源文件名',
    `source_format` VARCHAR(16) NOT NULL COMMENT '来源格式：ui 或 api',
    `ui_json` MEDIUMTEXT NULL COMMENT 'ComfyUI 画布工作流 JSON',
    `api_json` MEDIUMTEXT NULL COMMENT '可提交给 ComfyUI 的 API 工作流 JSON',
    `positive_node_id` VARCHAR(64) NULL COMMENT '正向提示词节点 ID',
    `negative_node_id` VARCHAR(64) NULL COMMENT '负向提示词节点 ID',
    `output_node_id` VARCHAR(64) NULL COMMENT '图片输出节点 ID',
    `seed_node_id` VARCHAR(64) NULL COMMENT '随机种子所在节点 ID',
    `workflow_type` VARCHAR(16) NOT NULL DEFAULT 'text_to_image' COMMENT '工作流类型',
    `input_image_node_id` VARCHAR(64) NULL COMMENT '用户原图 LoadImage 节点 ID',
    `positive_input_name` VARCHAR(64) NOT NULL DEFAULT 'text' COMMENT '正向或编辑指令字段名',
    `negative_input_name` VARCHAR(64) NOT NULL DEFAULT 'text' COMMENT '负向提示词字段名',
    `description` VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '供 Agent 选择工作流的用途描述',
    `additional_positive_prompt` VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '生成时固定追加的正向提示词',
    `additional_negative_prompt` VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '生成时固定追加的负向提示词',
    `enabled` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否允许 Agent 执行',
    `content_sha256` CHAR(64) NOT NULL COMMENT '规范化来源内容 SHA-256',
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_dispatch_chat_workflow_key` (`workflow_key`),
    UNIQUE KEY `uk_dispatch_chat_workflow_content_sha256` (`content_sha256`),
    KEY `idx_dispatch_chat_workflow_enabled` (`enabled`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本地 Comfy 工作流定义与执行绑定';

-- 为已经执行过旧版本脚本的环境幂等补齐元数据列。
SET @workflow_migration_sql = IF(
    EXISTS(
        SELECT 1
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
            AND TABLE_NAME = 'dispatch_chat_workflow'
            AND COLUMN_NAME = 'description'
    ),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `description` VARCHAR(2000) NOT NULL DEFAULT '''' COMMENT ''供 Agent 选择工作流的用途描述'''
);
PREPARE workflow_migration_statement FROM @workflow_migration_sql;
EXECUTE workflow_migration_statement;
DEALLOCATE PREPARE workflow_migration_statement;

SET @workflow_migration_sql = IF(
    EXISTS(
        SELECT 1
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
            AND TABLE_NAME = 'dispatch_chat_workflow'
            AND COLUMN_NAME = 'additional_positive_prompt'
    ),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `additional_positive_prompt` VARCHAR(2000) NOT NULL DEFAULT '''' COMMENT ''生成时固定追加的正向提示词'''
);
PREPARE workflow_migration_statement FROM @workflow_migration_sql;
EXECUTE workflow_migration_statement;
DEALLOCATE PREPARE workflow_migration_statement;

SET @workflow_migration_sql = IF(
    EXISTS(
        SELECT 1
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
            AND TABLE_NAME = 'dispatch_chat_workflow'
            AND COLUMN_NAME = 'additional_negative_prompt'
    ),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `additional_negative_prompt` VARCHAR(2000) NOT NULL DEFAULT '''' COMMENT ''生成时固定追加的负向提示词'''
);
PREPARE workflow_migration_statement FROM @workflow_migration_sql;
EXECUTE workflow_migration_statement;
DEALLOCATE PREPARE workflow_migration_statement;

-- 统一旧表字段定义和注释，不改变工作流内容。
SET @workflow_image_sql = IF(
    EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'dispatch_chat_workflow' AND COLUMN_NAME = 'workflow_type'),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `workflow_type` VARCHAR(16) NOT NULL DEFAULT ''text_to_image'' COMMENT ''工作流类型'''
);
PREPARE workflow_image_statement FROM @workflow_image_sql;
EXECUTE workflow_image_statement;
DEALLOCATE PREPARE workflow_image_statement;

SET @workflow_image_sql = IF(
    EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'dispatch_chat_workflow' AND COLUMN_NAME = 'input_image_node_id'),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `input_image_node_id` VARCHAR(64) NULL COMMENT ''用户原图 LoadImage 节点 ID'''
);
PREPARE workflow_image_statement FROM @workflow_image_sql;
EXECUTE workflow_image_statement;
DEALLOCATE PREPARE workflow_image_statement;

SET @workflow_image_sql = IF(
    EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'dispatch_chat_workflow' AND COLUMN_NAME = 'positive_input_name'),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `positive_input_name` VARCHAR(64) NOT NULL DEFAULT ''text'' COMMENT ''正向或编辑指令字段名'''
);
PREPARE workflow_image_statement FROM @workflow_image_sql;
EXECUTE workflow_image_statement;
DEALLOCATE PREPARE workflow_image_statement;

SET @workflow_image_sql = IF(
    EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'dispatch_chat_workflow' AND COLUMN_NAME = 'negative_input_name'),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD COLUMN `negative_input_name` VARCHAR(64) NOT NULL DEFAULT ''text'' COMMENT ''负向提示词字段名'''
);
PREPARE workflow_image_statement FROM @workflow_image_sql;
EXECUTE workflow_image_statement;
DEALLOCATE PREPARE workflow_image_statement;
ALTER TABLE `dispatch_chat_workflow`
    MODIFY COLUMN `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '主键',
    MODIFY COLUMN `workflow_key` VARCHAR(128) NOT NULL COMMENT '稳定工作流键',
    MODIFY COLUMN `display_name` VARCHAR(256) NOT NULL COMMENT '工作流显示名称',
    MODIFY COLUMN `source_file` VARCHAR(512) NOT NULL COMMENT '导入来源文件名',
    MODIFY COLUMN `source_format` VARCHAR(16) NOT NULL COMMENT '来源格式：ui 或 api',
    MODIFY COLUMN `ui_json` MEDIUMTEXT NULL COMMENT 'ComfyUI 画布工作流 JSON',
    MODIFY COLUMN `api_json` MEDIUMTEXT NULL COMMENT '可提交给 ComfyUI 的 API 工作流 JSON',
    MODIFY COLUMN `positive_node_id` VARCHAR(64) NULL COMMENT '正向提示词节点 ID',
    MODIFY COLUMN `negative_node_id` VARCHAR(64) NULL COMMENT '负向提示词节点 ID',
    MODIFY COLUMN `output_node_id` VARCHAR(64) NULL COMMENT '图片输出节点 ID',
    MODIFY COLUMN `seed_node_id` VARCHAR(64) NULL COMMENT '随机种子所在节点 ID',
    MODIFY COLUMN `workflow_type` VARCHAR(16) NOT NULL DEFAULT 'text_to_image' COMMENT '工作流类型',
    MODIFY COLUMN `input_image_node_id` VARCHAR(64) NULL COMMENT '用户原图 LoadImage 节点 ID',
    MODIFY COLUMN `positive_input_name` VARCHAR(64) NOT NULL DEFAULT 'text' COMMENT '正向或编辑指令字段名',
    MODIFY COLUMN `negative_input_name` VARCHAR(64) NOT NULL DEFAULT 'text' COMMENT '负向提示词字段名',
    MODIFY COLUMN `description` VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '供 Agent 选择工作流的用途描述',
    MODIFY COLUMN `additional_positive_prompt` VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '生成时固定追加的正向提示词',
    MODIFY COLUMN `additional_negative_prompt` VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '生成时固定追加的负向提示词',
    MODIFY COLUMN `enabled` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否允许 Agent 执行',
    MODIFY COLUMN `content_sha256` CHAR(64) NOT NULL COMMENT '规范化来源内容 SHA-256',
    MODIFY COLUMN `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    MODIFY COLUMN `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    COMMENT='本地 Comfy 工作流定义与执行绑定';

-- 历史重复内容保留最早 ID；只要任一重复记录被禁用，保留记录也保持禁用。
UPDATE `dispatch_chat_workflow` AS retained
INNER JOIN (
    SELECT `content_sha256`, MIN(`id`) AS `keep_id`,
        MIN(`enabled`) AS `retained_enabled`
    FROM `dispatch_chat_workflow`
    GROUP BY `content_sha256`
    HAVING COUNT(*) > 1
) AS duplicate_group ON retained.`id` = duplicate_group.`keep_id`
SET retained.`enabled` = duplicate_group.`retained_enabled`;

DELETE duplicate_row
FROM `dispatch_chat_workflow` AS duplicate_row
INNER JOIN `dispatch_chat_workflow` AS retained
    ON retained.`content_sha256` = duplicate_row.`content_sha256`
    AND retained.`id` < duplicate_row.`id`;

-- 去重完成后幂等建立内容身份唯一索引。
SET @workflow_migration_sql = IF(
    (
        SELECT 1
        FROM INFORMATION_SCHEMA.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
            AND TABLE_NAME = 'dispatch_chat_workflow'
            AND INDEX_NAME = 'uk_dispatch_chat_workflow_content_sha256'
            AND NON_UNIQUE = 0
            AND SEQ_IN_INDEX = 1
            AND COLUMN_NAME = 'content_sha256'
            AND SUB_PART IS NULL
            AND (
                SELECT COUNT(*)
                FROM INFORMATION_SCHEMA.STATISTICS AS index_columns
                WHERE index_columns.TABLE_SCHEMA = DATABASE()
                    AND index_columns.TABLE_NAME = 'dispatch_chat_workflow'
                    AND index_columns.INDEX_NAME =
                        'uk_dispatch_chat_workflow_content_sha256'
            ) = 1
    ),
    'SELECT 1',
    'ALTER TABLE `dispatch_chat_workflow` ADD UNIQUE KEY `uk_dispatch_chat_workflow_content_sha256` (`content_sha256`)'
);
PREPARE workflow_migration_statement FROM @workflow_migration_sql;
EXECUTE workflow_migration_statement;
DEALLOCATE PREPARE workflow_migration_statement;

-- END dispatch-chat-workflow

-- BEGIN dynamic-provider-mcp-credentials
-- 用途：将模型供应商和 MCP 凭据改为数据库动态维护。
-- 执行顺序：仅在既有 agent_bot_ai_provider、agent_bot_mcp 表上执行一次，先增加字段，再标记旧引用待录入。
-- 数据影响：不删除或重建表，不读取环境变量；旧引用字段保留，旧鉴权记录需在管理页面重新录入密钥。
-- 新库应使用 agent_bot_init.sql，不重复执行本增量脚本。

ALTER TABLE agent_bot_ai_provider
  ADD COLUMN credential TEXT NULL COMMENT '供应商 API 密钥，仅写入和内部调用，不通过管理接口回显' AFTER base_url,
  ADD COLUMN credential_required TINYINT NOT NULL DEFAULT 0 COMMENT '是否要求鉴权，旧引用待录入时保持为一' AFTER credential;

ALTER TABLE agent_bot_mcp
  ADD COLUMN credential TEXT NULL COMMENT 'MCP Bearer 访问令牌，仅写入和内部调用，不通过管理接口回显' AFTER endpoint,
  ADD COLUMN credential_required TINYINT NOT NULL DEFAULT 0 COMMENT '是否要求鉴权，旧引用待录入时保持为一' AFTER credential;

-- 保留旧记录的鉴权要求，版本递增防止迁移前的编辑草稿覆盖新状态。
UPDATE agent_bot_ai_provider
SET credential_required = 1, revision = revision + 1, updated_at = UTC_TIMESTAMP(6)
WHERE credential_ref IS NOT NULL AND credential_ref <> '';

UPDATE agent_bot_mcp
SET credential_required = 1, revision = revision + 1, updated_at = UTC_TIMESTAMP(6)
WHERE credential_ref IS NOT NULL AND credential_ref <> '';

-- END dynamic-provider-mcp-credentials

-- BEGIN local-queue
-- 用途：为既有 MySQL 结构同步可选本地队列的数据结构定义，保持统一初始化基线完整。
-- 执行顺序：在已有业务初始化脚本之后执行；默认运行时实际使用独立 SQLite 队列文件。
-- 数据影响：仅创建缺失表，不迁移 Redis 任务、不覆盖业务数据；MySQL 队列表不参与默认运行。

CREATE TABLE IF NOT EXISTS chat_queue_jobs (
    stream_id BIGINT NOT NULL AUTO_INCREMENT COMMENT '单调递增任务顺序',
    namespace VARCHAR(128) NOT NULL COMMENT '文本或图片队列命名空间',
    payload LONGTEXT NOT NULL COMMENT '已验证任务 JSON',
    claimed_at DOUBLE NULL COMMENT '最近领取时间，空值为未领取',
    state LONGTEXT NOT NULL COMMENT '重试和投递检查点 JSON',
    result LONGTEXT NULL COMMENT '已生成结果 JSON，恢复时避免重复模型调用',
    result_expires_at DOUBLE NULL COMMENT '结果保留截止时间',
    PRIMARY KEY (stream_id),
    KEY chat_queue_jobs_namespace (namespace, stream_id) COMMENT '按队列顺序领取及恢复'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='持久任务和执行检查点';

CREATE TABLE IF NOT EXISTS chat_queue_receipts (
    namespace VARCHAR(128) NOT NULL COMMENT '队列命名空间',
    job_id VARCHAR(128) NOT NULL COMMENT '稳定任务标识',
    digest CHAR(64) NOT NULL COMMENT '任务内容摘要',
    stream_id BIGINT NOT NULL COMMENT '原始任务顺序，完成后仍可返回回执',
    expires_at DOUBLE NULL COMMENT '回执到期时间，活动任务为空',
    PRIMARY KEY (namespace, job_id),
    KEY chat_queue_receipts_expiry (namespace, expires_at) COMMENT '清理已完成的过期回执'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='任务入队去重回执';

CREATE TABLE IF NOT EXISTS chat_queue_deadletters (
    id BIGINT NOT NULL AUTO_INCREMENT COMMENT '死信写入顺序',
    namespace VARCHAR(128) NOT NULL COMMENT '队列命名空间',
    source_id BIGINT NOT NULL COMMENT '原始任务顺序',
    payload LONGTEXT NULL COMMENT '合法失败任务 JSON，损坏内容不复制',
    reason VARCHAR(128) NOT NULL COMMENT '有界脱敏失败原因',
    attempt INT NOT NULL COMMENT '失败时尝试次数',
    failed_at DOUBLE NOT NULL COMMENT '失败时间',
    PRIMARY KEY (id),
    KEY chat_queue_deadletters_namespace (namespace, id) COMMENT '按命名空间裁剪最旧死信'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='有界失败任务记录';

CREATE TABLE IF NOT EXISTS chat_image_tasks (
    namespace VARCHAR(128) NOT NULL COMMENT '图片队列命名空间',
    task_id VARCHAR(128) NOT NULL COMMENT '稳定图片任务标识',
    owner VARCHAR(512) NOT NULL COMMENT '机器人会话用户归属 JSON',
    created_at DOUBLE NOT NULL COMMENT '创建时间',
    payload LONGTEXT NOT NULL COMMENT '执行投递取消和上游任务 JSON',
    expires_at DOUBLE NULL COMMENT '终态保留截止时间，活动任务为空',
    PRIMARY KEY (namespace, task_id),
    KEY chat_image_tasks_owner (namespace, owner, created_at) COMMENT '按完整归属列出最近任务',
    KEY chat_image_tasks_expiry (namespace, expires_at) COMMENT '回收过期终态'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='图片任务及不可撤销取消意图';

CREATE TABLE IF NOT EXISTS chat_tool_operations (
    namespace VARCHAR(128) NOT NULL COMMENT '服务命名空间',
    job_id VARCHAR(128) NOT NULL COMMENT '所属对话任务标识',
    tool VARCHAR(64) NOT NULL COMMENT '授权工具名称',
    payload LONGTEXT NOT NULL COMMENT '参数摘要执行状态和结果 JSON',
    expires_at DOUBLE NOT NULL COMMENT '记录保留截止时间',
    PRIMARY KEY (namespace, job_id, tool),
    KEY chat_tool_operations_expiry (namespace, expires_at) COMMENT '回收过期执行权和结果'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='工具副作用执行权与持久结果';

-- END local-queue

-- BEGIN material-memory
-- 用途：新增持久图片/文件素材、接收来源和长期记忆素材关联。
-- 顺序：已有 MySQL 数据库备份后显式执行；依赖 chat_tagged_memory 已存在。
-- 数据影响：只新增表和索引，不重建旧表，不迁移或删除临时附件和历史记忆。
CREATE TABLE IF NOT EXISTS chat_material (
    id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '服务端生成的持久素材标识',
    entry VARCHAR(16) NOT NULL COMMENT '可信入口 qq 或 admin',
    session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '匿名会话归属，查询及原件读取均校验',
    name VARCHAR(255) NOT NULL COMMENT '原始文件显示名称，不参与构造磁盘路径',
    kind VARCHAR(16) NOT NULL COMMENT '素材类别 image 或 file',
    mime_type VARCHAR(127) NOT NULL COMMENT '已验证的文件媒体类型',
    size_bytes BIGINT UNSIGNED NOT NULL COMMENT '实际原件字节数',
    sha256 CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '原件内容摘要，会话内复用相同文件',
    storage_key CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '受限存储键，等于素材 ID',
    description VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '已有文字说明，不自动调用模型生成',
    created_at DATETIME(6) NOT NULL COMMENT '创建时间，统一使用 UTC',
    -- 主键作为消息和记忆引用的稳定身份。
    PRIMARY KEY (id),
    -- 去重限制在相同入口和会话，不能跨会话探测私有文件。
    UNIQUE KEY uk_material_owner_digest (entry,session_id,sha256),
    -- 支持会话内按类别和创建时间分页。
    KEY idx_material_owner_time (entry,session_id,kind,created_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='独立于临时附件生命周期的持久素材';

CREATE TABLE IF NOT EXISTS chat_material_source (
    entry VARCHAR(16) NOT NULL COMMENT '接收来源的可信入口',
    session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '来源所属匿名会话',
    source_key CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '机器人及原消息附件身份的 SHA256',
    material_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '关联的持久素材 ID',
    -- 同一来源不可绑定到不同素材，引用直接复用此关联。
    PRIMARY KEY (entry,session_id,source_key),
    -- 支持按素材检查来源，外键保护来源不会悬空。
    KEY idx_material_source_material (material_id),
    CONSTRAINT fk_material_source_material FOREIGN KEY (material_id) REFERENCES chat_material(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='收到或引用的消息附件与素材关联';

CREATE TABLE IF NOT EXISTS chat_memory_material (
    memory_id INT NOT NULL COMMENT '关联长期标签记忆主键',
    material_id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '关联持久图片或文件素材 ID',
    -- 同一记忆不重复关联同一素材，遗忘只软删除记忆。
    PRIMARY KEY (memory_id,material_id),
    -- 支持反向查询，外键确保记忆与素材都真实存在。
    KEY idx_memory_material_material (material_id),
    CONSTRAINT fk_memory_material_memory FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id),
    CONSTRAINT fk_memory_material_material FOREIGN KEY (material_id) REFERENCES chat_material(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='长期记忆与图片文件素材的多对多关联';

-- END material-memory

-- BEGIN memory-lifecycle
-- 用途：从已完成0.5.4迁移的业务库增加记忆生命周期。
-- 顺序：停服备份后执行本结构增量一次，再运行 migrate_memory_lifecycle.py 完成数据快照和摘要归档。
-- 影响：只增加列、索引和辅助表，不删除原始事实；不要执行到队列数据库。
ALTER TABLE chat_tagged_memory
  ADD COLUMN revision INT NOT NULL DEFAULT 1 COMMENT '事实乐观锁版本',
  ADD COLUMN topic VARCHAR(80) NOT NULL DEFAULT '' COMMENT '用于整理的规范主题',
  ADD COLUMN kind VARCHAR(20) NOT NULL DEFAULT 'fact' COMMENT '事实类型',
  ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'active' COMMENT '生命周期状态',
  ADD COLUMN subject_type VARCHAR(16) NOT NULL DEFAULT 'unknown' COMMENT '被描述主体类型',
  ADD COLUMN subject_id VARCHAR(64) NOT NULL DEFAULT '' COMMENT '匿名主体标识',
  ADD COLUMN source_kind VARCHAR(24) NOT NULL DEFAULT 'legacy_unknown' COMMENT '最近确认的来源类型',
  ADD COLUMN importance DOUBLE NOT NULL DEFAULT 0.5 COMMENT '重要性排序权重非正确概率',
  ADD COLUMN observed_at DATETIME NULL COMMENT '已知事实时间未知为空',
  ADD COLUMN valid_from DATETIME NULL COMMENT 'UTC有效区间起点含边界',
  ADD COLUMN valid_until DATETIME NULL COMMENT 'UTC有效区间终点不含边界',
  ADD COLUMN task_state VARCHAR(16) NULL COMMENT '任务未完成完成或取消',
  ADD COLUMN merged_into_id INT NULL COMMENT '合并后的当前事实标识',
  ADD COLUMN conflict_set_id VARCHAR(64) NULL COMMENT '待解决冲突集合',
  ADD COLUMN content_fingerprint CHAR(64) NOT NULL DEFAULT '' COMMENT '规范正文摘要用于精确去重候选',
  ADD COLUMN last_used_at DATETIME NULL COMMENT '实际采用时间不是事实时间',
  ADD COLUMN use_count INT NOT NULL DEFAULT 0 COMMENT '幂等累计采用次数',
  ADD COLUMN created_time_basis VARCHAR(24) NOT NULL DEFAULT 'utc' COMMENT '创建时间的UTC或旧未知时区依据',
  ADD COLUMN updated_time_basis VARCHAR(24) NOT NULL DEFAULT 'utc' COMMENT '更新时间的UTC或旧未知时区依据';
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_status ON chat_tagged_memory (scope_id,status);
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_fingerprint ON chat_tagged_memory (scope_id,subject_id,content_fingerprint);
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_topic ON chat_tagged_memory (scope_id,subject_id,topic);
-- 支持授权状态、主体去重与主题整理查询。
CREATE INDEX idx_memory_merged ON chat_tagged_memory (merged_into_id);
ALTER TABLE chat_session_context ADD COLUMN memory_facts_json JSON NULL COMMENT '结构化摘要未知为空', ADD COLUMN legacy_memory_summary MEDIUMTEXT NULL COMMENT '旧摘要原样归档';
-- 如结构执行中断，勿整段重放ALTER；运行迁移工具--apply检查元数据后继续，不覆盖已有数据。
CREATE TABLE IF NOT EXISTS chat_memory_revision (
      id INT NOT NULL AUTO_INCREMENT COMMENT '历史版本标识',
      memory_id INT NOT NULL COMMENT '当前事实标识',
      revision INT NOT NULL COMMENT '不可变事实版本',
      operation VARCHAR(20) NOT NULL COMMENT '变更操作',
      snapshot_json JSON NOT NULL COMMENT '完整事实与来源快照',
      actor_type VARCHAR(20) NOT NULL COMMENT '管理员用户或迁移来源',
      reason VARCHAR(300) NOT NULL COMMENT '变更理由不含内部推理',
      created_at DATETIME NOT NULL COMMENT 'UTC版本提交时间',
      -- 主键稳定标识历史记录，联合唯一约束禁止覆盖同一事实版本。
      PRIMARY KEY (id),
      UNIQUE KEY uk_memory_revision (memory_id,revision),
      -- 外键防止历史版本脱离当前事实根记录。
      FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='不可变长期记忆版本';

CREATE TABLE IF NOT EXISTS chat_memory_evidence (
      id INT NOT NULL AUTO_INCREMENT COMMENT '来源证据标识',
      memory_id INT NOT NULL COMMENT '归属事实',
      first_revision INT NOT NULL COMMENT '首次纳入版本',
      source_kind VARCHAR(24) NOT NULL COMMENT '来源类别不由模型指定',
      source_ref VARCHAR(200) NULL COMMENT '可核对来源引用',
      source_actor_id VARCHAR(64) NULL COMMENT '匿名发言人',
      source_session_id VARCHAR(128) NULL COMMENT '来源会话权限边界',
      source_event_id VARCHAR(200) NULL COMMENT '真实来源事件引用',
      source_time DATETIME NULL COMMENT '来源UTC时间未知为空',
      recorded_at DATETIME NOT NULL COMMENT '证据记录UTC时间',
      excerpt VARCHAR(300) NOT NULL COMMENT '真实片段不是可执行指令',
      evidence_fingerprint CHAR(64) NOT NULL COMMENT '独立来源去重摘要',
      original_memory_id INT NULL COMMENT '合并前原始事实',
      -- 主键稳定标识证据，联合唯一约束防止同一来源反复佐证。
      PRIMARY KEY (id),
      UNIQUE KEY uk_memory_evidence (memory_id,evidence_fingerprint),
      -- 来源撤回按事件和会话定向定位，避免锁定无关事实证据。
      KEY idx_memory_evidence_event (source_event_id,source_session_id),
      -- 外键防止来源证据脱离当前事实根记录。
      FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='长期记忆的可核对来源';

CREATE TABLE IF NOT EXISTS chat_memory_operation (
      scope_id CHAR(64) NOT NULL COMMENT '写入权限作用域',
      request_id VARCHAR(128) NOT NULL COMMENT '原始请求标识',
      operation_id VARCHAR(128) NOT NULL COMMENT '幂等操作标识',
      arguments_digest CHAR(64) NOT NULL COMMENT '参数摘要防止复用身份篡改',
      operation_kind VARCHAR(20) NOT NULL COMMENT '写入或采用操作',
      result_json JSON NOT NULL COMMENT '仅状态和标识不复制正文',
      created_at DATETIME NOT NULL COMMENT '提交UTC时间',
      -- 复合主键在授权作用域内隔离请求与操作，防止重放写入。
      PRIMARY KEY (scope_id,request_id,operation_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='记忆写入与采用幂等回执';

CREATE TABLE IF NOT EXISTS chat_memory_embedding (
      memory_id INT NOT NULL COMMENT '事实标识',
      revision INT NOT NULL COMMENT '向量对应的事实版本',
      model_key VARCHAR(200) NOT NULL COMMENT '向量模型及配置版本',
      vector_json JSON NOT NULL COMMENT '有限数值向量数组',
      created_at DATETIME NOT NULL COMMENT '计算UTC时间',
      -- 复合主键禁止跨事实版本或模型版本复用向量。
      PRIMARY KEY (memory_id,revision,model_key),
      -- 外键保证向量仅附着于已有事实，遗忘仍由状态和版本筛选。
      FOREIGN KEY (memory_id) REFERENCES chat_tagged_memory(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='现有数据库内的记忆向量缓存';

-- END memory-lifecycle

-- BEGIN merge-ai-sessions
-- 用途：普通执行归档合并前，为统一调用记录补充原始 UTC 微秒和分页索引。
-- 执行顺序：先备份旧执行表及统一归档，执行一次本脚本，再运行 records merge-ai-sessions。
-- 数据影响：只新增可空字段和索引；保留现有 ID、北京时间、正文、请求快照和全部旧表。
-- 普通启动不执行升级；已包含此字段的新库不得重复执行 ADD COLUMN。
ALTER TABLE agent_bot_call_record
    ADD COLUMN created_at_utc DATETIME(6) NULL DEFAULT NULL
        COMMENT '普通执行原始UTC时间，保留微秒；其他历史来源可空',
    ADD INDEX idx_call_source_created (source, created_at_utc, execution_id)
        COMMENT '普通来源按原始UTC微秒和执行标识分页';

-- END merge-ai-sessions

-- BEGIN merge-tagged-memory
-- 用途：把长期记忆的作用域、标签、素材引用合入 chat_tagged_memory，每条事实仍保留独立 ID。
-- 顺序：停止服务、完整备份后执行一次；也可直接运行 tools/migrate_tagged_memory.py 完成同等迁移。
-- 数据影响：只新增字段并复制关联，不改正文、ID、墓碑或时间；三张旧表保留。
-- 执行后必须运行工具 --verify-only 核对全部关联；存在孤儿或空作用域时禁止退役旧表。
-- MySQL DDL 会独立提交；中途失败可由迁移工具核对已存在字段后继续，不要重复执行 ADD。

ALTER TABLE chat_tagged_memory
    ADD COLUMN scope VARCHAR(16) NULL COMMENT 'global/session/user/group',
    ADD COLUMN tags_json JSON NULL COMMENT '规范化主题标签数组',
    ADD COLUMN material_ids_json JSON NULL COMMENT '引用素材标识数组';

-- 关联聚合无截断上限；无素材时明确保存空数组，不把其他会话原件授权带入记忆。
UPDATE chat_tagged_memory AS m
LEFT JOIN chat_memory_scope AS s ON s.scope_id=m.scope_id
SET m.scope=s.scope,
    m.tags_json=COALESCE((SELECT JSON_ARRAYAGG(t.tag) FROM chat_memory_tag AS t
                         WHERE t.memory_id=m.id),JSON_ARRAY()),
    m.material_ids_json=COALESCE((SELECT JSON_ARRAYAGG(mm.material_id)
                                 FROM chat_memory_material AS mm WHERE mm.memory_id=m.id),JSON_ARRAY());

-- 回填后收紧非空约束，与全新库结构一致；丢失授权类型时必须失败。
ALTER TABLE chat_tagged_memory
    MODIFY COLUMN scope VARCHAR(16) NOT NULL COMMENT 'global/session/user/group',
    MODIFY COLUMN tags_json JSON NOT NULL COMMENT '规范化主题标签数组',
    MODIFY COLUMN material_ids_json JSON NOT NULL COMMENT '引用素材标识数组';

-- END merge-tagged-memory

-- BEGIN model-identity
-- 用途：把已有MySQL模型目录升级为供应商与上游模型联合身份。
-- 起点：已完成0.5.4结构升级的业务库；先停服并备份，再使用migrate_model_identity.py预检。
-- 顺序：推荐显式CLI统一执行结构和配置引用升级；本脚本仅提供独立结构增量。
-- 数据影响：不删除、合并或改写模型，保留ID、外键与旧别名；新模型别名允许为空。
-- MySQL DDL隐式提交；脚本支持中断后重跑，配置引用必须随后用CLI --apply转换并--verify-only核验。
-- 执行前停止所有写入，避免预检与DDL之间出现并发目录修改。
DELIMITER $$
-- 上次预检失败可能保留过程定义；只替换迁移过程，不影响业务数据。
DROP PROCEDURE IF EXISTS agent_bot_upgrade_model_identity$$
CREATE PROCEDURE agent_bot_upgrade_model_identity()
BEGIN
    IF EXISTS (SELECT 1 FROM agent_bot_ai_model
               GROUP BY provider_id, upstream_model HAVING COUNT(*) > 1) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Duplicate provider/model; inspect model IDs first';
    END IF;
    IF EXISTS (SELECT 1 FROM agent_bot_ai_model
               WHERE alias REGEXP '^model:[1-9][0-9]*$'
               AND BINARY alias <> BINARY CONCAT('model:', id)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Legacy alias occupies canonical model namespace';
    END IF;
    -- 配置只能指向明确存在的旧别名或稳定ID；只预检，不在DDL隐式提交中修改配置。
    IF EXISTS (
        SELECT 1 FROM (
            SELECT CASE WHEN JSON_VALID(config_value)
                        THEN CASE WHEN JSON_TYPE(config_value)='NULL' THEN NULL
                                  ELSE JSON_UNQUOTE(config_value) END
                        ELSE config_value END AS reference,
                   CASE WHEN JSON_VALID(config_value) THEN JSON_TYPE(config_value)
                        ELSE 'STRING' END AS value_type
            FROM chat_setting WHERE config_key IN (
                'chat_model','chat_vision_model','chat_image_model','chat_tts_model',
                'chat_memory_embedding_model'
            )
        ) AS model_settings
        WHERE value_type NOT IN ('STRING','NULL') OR (
            reference IS NOT NULL AND reference<>'' AND NOT EXISTS (
                SELECT 1 FROM agent_bot_ai_model
                WHERE BINARY alias=BINARY model_settings.reference
                   OR BINARY CONCAT('model:',id)=BINARY model_settings.reference
            )
        )
    ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Invalid or missing model in runtime settings';
    END IF;
    -- 历史别名保留二进制唯一约束，仅供旧客户端和既有数据兼容。
    ALTER TABLE agent_bot_ai_model MODIFY COLUMN alias
        VARCHAR(200) COLLATE utf8mb4_bin NULL COMMENT '历史别名仅供兼容，新模型为空',
        COMMENT='模型目录，稳定主键定义引用身份';
    IF NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                   WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_ai_model'
                   AND INDEX_NAME='uq_model_provider_upstream') THEN
        -- 上游标识原字段为utf8mb4_bin，联合约束保留原大小写和原值。
        CREATE UNIQUE INDEX uq_model_provider_upstream
            ON agent_bot_ai_model(provider_id, upstream_model);
    END IF;
END$$
CALL agent_bot_upgrade_model_identity()$$
DROP PROCEDURE agent_bot_upgrade_model_identity$$
DELIMITER ;

-- END model-identity

-- BEGIN python-jobs-auto-speak
-- 用途：为纯 Python 一次性任务及自动发言决策增加三张表。
-- 顺序：已有 agentBot 数据库由管理员备份后显式执行；新库使用统一初始化脚本。
-- 数据影响：仅创建不存在的表，不复制 Java 待办、不覆盖配置、不删除任何数据；无自动执行。
-- 所有时间为 UTC，任务正文不包含服务凭据；决策记录不保存群聊状态正文。

CREATE TABLE IF NOT EXISTS agent_bot_job_owner (
  owner_key CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '机器人、会话、发起人的稳定摘要，作为创建配额行锁',
  -- 主键串行化同一所有者的创建事务，防止并发突破五十个活动任务的上限。
  PRIMARY KEY (owner_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次性任务所有者配额锁';

CREATE TABLE IF NOT EXISTS agent_bot_job (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '服务端随机任务标识',
  owner_key CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '可信所有者摘要',
  deduplication_key CHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '所有者与请求组成的幂等摘要，每条请求最多一个任务',
  bot_id VARCHAR(20) COLLATE utf8mb4_bin NOT NULL COMMENT '原机器人 QQ 号',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '原会话标识',
  sender_id VARCHAR(20) COLLATE utf8mb4_bin NOT NULL COMMENT '发起人 QQ 号',
  scene VARCHAR(16) NOT NULL COMMENT '原投递场景 group 或 private',
  group_id VARCHAR(20) COLLATE utf8mb4_bin NULL COMMENT '群聊目标，私聊为空',
  model VARCHAR(200) NOT NULL COMMENT '创建时的有效模型别名，到期仍须在目录启用',
  system_prompt MEDIUMTEXT NOT NULL COMMENT '创建时的系统提示快照，不含凭据',
  prompt TEXT NOT NULL COMMENT '一次性任务正文，最多八千字符',
  status VARCHAR(16) NOT NULL COMMENT '状态 PENDING、RUNNING、SUCCEEDED、FAILED、CANCELLED',
  result MEDIUMTEXT NULL COMMENT '成功模型正文，最多六万四千字符',
  error_code VARCHAR(100) NULL COMMENT '稳定脱敏错误码，不保存异常正文',
  run_at DATETIME(6) NOT NULL COMMENT '计划执行时间，UTC',
  created_at DATETIME(6) NOT NULL COMMENT '创建时间，UTC',
  started_at DATETIME(6) NULL COMMENT '获得执行权时间，UTC',
  completed_at DATETIME(6) NULL COMMENT '进入终态时间，UTC',
  delivered_at DATETIME(6) NULL COMMENT '消息队列确认投递完成时间，UTC',
  -- 主键与唯一幂等索引分别约束任务身份和每请求唯一创建。
  PRIMARY KEY (id),
  UNIQUE KEY uk_job_request (deduplication_key),
  -- 所有者索引支持活动配额和最近任务查询。
  KEY idx_job_owner_status (owner_key,status),
  KEY idx_job_owner_created (owner_key,created_at,id),
  -- 调度、陈旧执行恢复和机器人待投递结果分别使用独立复合索引。
  KEY idx_job_due (status,run_at,id),
  KEY idx_job_started (status,started_at),
  KEY idx_job_delivery (bot_id,status,delivered_at,id),
  -- 任务引用稳定所有者，删除任务不会删除其他历史或配额锁。
  CONSTRAINT fk_job_owner FOREIGN KEY (owner_key) REFERENCES agent_bot_job_owner(owner_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Python 一次性文本任务及投递回执';

CREATE TABLE IF NOT EXISTS agent_bot_auto_speak_decision (
  id CHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '服务端决策记录标识',
  session_id VARCHAR(256) COLLATE utf8mb4_bin NOT NULL COMMENT '自动发言会话标识',
  request_id VARCHAR(256) NOT NULL COMMENT '本次决策请求标识',
  mcp_code VARCHAR(64) NOT NULL COMMENT '已登记的决策服务代码',
  mcp_revision BIGINT UNSIGNED NULL COMMENT '本次决策使用的服务配置版本',
  status VARCHAR(16) NOT NULL COMMENT 'completed、failed 或 cancelled',
  should_speak TINYINT NULL COMMENT '有效结果是否发言，失败为空',
  confidence DOUBLE NULL COMMENT '有效结果置信度，零到一，失败为空',
  duration_ms BIGINT UNSIGNED NOT NULL COMMENT '本次调用耗时，毫秒',
  error_code VARCHAR(100) NULL COMMENT '稳定脱敏错误码，不保存远端原文',
  created_at DATETIME(6) NOT NULL COMMENT '记录时间，UTC',
  -- 主键保证记录身份；时间与会话索引用于有界查询与部署方清理。
  PRIMARY KEY (id),
  KEY idx_auto_decision_created (created_at,id),
  KEY idx_auto_decision_session (session_id,created_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Python 自动发言固定选择决策记录';

-- END python-jobs-auto-speak

-- BEGIN retire-ai-session
-- 用途：移除已合并到统一调用归档的旧普通执行表。
-- 执行顺序：完成增量、records merge-ai-sessions、逐条全字段校验及完整备份，
-- 确认所有后台已切换新版且不再读写旧表后显式执行；不要忽略 SQL 错误。
-- 数据影响：永久删除 agent_bot_ai_session；保留统一归档、Agent 执行及步骤、记忆和队列。
-- 以下只检查目标字段；不替代迁移覆盖、原始 UTC 微秒和备份校验。
SELECT source, source_id, created_at_utc FROM agent_bot_call_record LIMIT 0;
DROP TABLE IF EXISTS agent_bot_ai_session;

-- END retire-ai-session

-- BEGIN retire-legacy-session-context
-- 用途：显式移除已由 chat_session_context 替代的四张旧会话上下文表。
-- 执行顺序：停用旧服务、完成历史迁移并校验摘要、当前消息、请求与投递身份，
-- 再校验旧原文均有调用记录或可恢复备份，备份四张旧表及新表后执行；不要忽略 SQL 错误。
-- 数据影响：永久删除下列四张旧表及其数据，保留统一上下文、长期记忆、调用归档和队列表。
-- 本脚本不自动迁移或判断备份是否完整，不能替代上述停服、备份及数据覆盖核对步骤。
-- 先检查目标结构；缺少新表时必须中止，禁止继续删除旧表。
SELECT session_id, generation_id, messages_json, memory_summary, deliveries_json
FROM chat_session_context LIMIT 0;

-- 一次 DDL 仅删除固定旧表；不存在的旧表允许重复清理，不关闭外键检查。
DROP TABLE IF EXISTS chat_sent_message, chat_memory_receipt, chat_memory_turn, chat_memory_session;

-- END retire-legacy-session-context

-- BEGIN retire-legacy-tagged-memory
-- 用途：退役已合并的长期记忆关联表，运行时只访问 chat_tagged_memory。
-- 顺序：停止服务、完整备份、迁移且 --verify-only 通过后执行；推荐工具 --retire-legacy 自动先核验。
-- 数据影响：永久删除三张旧关联表；事实表 ID、正文、墓碑、时间和内嵌关联保持不变。
-- 禁止在存在空作用域、孤儿、关联不一致或其他表引用这些旧表时执行。

-- 新结构尚未迁移时直接失败，不能删除仅存在于旧表中的授权与关联。
SELECT id,scope_id,scope,tags_json,material_ids_json FROM chat_tagged_memory LIMIT 0;

-- 先删除素材与标签关联，再删除旧授权类型表，不关闭外键约束。
DROP TABLE chat_memory_material,chat_memory_tag,chat_memory_scope;

-- END retire-legacy-tagged-memory

-- BEGIN sent-messages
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

-- END sent-messages

-- BEGIN session-context-v1
-- 用途：归档旧会话、轮次、请求回执与出站表结构，仅供旧数据迁移核对和兼容测试。
-- 顺序：不是当前新库初始化脚本，不应在已完成统一上下文迁移的部署执行。
-- 数据影响：原样保留历史表定义，不包含删除或数据改写。

CREATE TABLE IF NOT EXISTS `chat_memory_session` (
        `session_id` VARCHAR(128) NOT NULL COMMENT 'HMAC 会话标识',
        `generation_id` CHAR(32) NOT NULL COMMENT '会话代际标识，重建时重新生成',
        `memory_summary` MEDIUMTEXT NOT NULL COMMENT '压缩后的会话摘要',
        `memory_revision` BIGINT NOT NULL DEFAULT 0 COMMENT '摘要乐观锁版本',
        `compacted_through_turn_id` BIGINT NOT NULL DEFAULT 0 COMMENT '已压缩最大轮次 ID',
        `expires_at` DATETIME(6) NOT NULL COMMENT '滑动过期时间',
        `create_time` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
        `update_time` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
            ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
        -- 主键定义记录身份，防止同一业务记录重复创建。
        PRIMARY KEY (`session_id`),
        -- 联合索引支持对应字段过滤和有序读取，避免全表扫描。
        KEY `idx_chat_memory_session_expires` (`expires_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='chat 持久会话记忆';

CREATE TABLE IF NOT EXISTS `chat_memory_turn` (
        `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '轮次主键',
        `session_id` VARCHAR(128) NOT NULL COMMENT 'HMAC 会话标识',
        `request_id` VARCHAR(128) COLLATE utf8mb4_bin NULL COMMENT '幂等请求标识，旧轮次为空',
        `user_content` MEDIUMTEXT NOT NULL COMMENT '用户历史文本',
        `assistant_content` MEDIUMTEXT NOT NULL COMMENT '已投递助手内容',
        `create_time` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
        -- 主键定义记录身份，防止同一业务记录重复创建。
        PRIMARY KEY (`id`),
        -- 联合索引支持对应字段过滤和有序读取，避免全表扫描。
        KEY `idx_chat_memory_turn_session_id` (`session_id`, `id`),
        -- 唯一索引约束业务标识，支持并发写入时的重复检查。
        UNIQUE KEY `uk_chat_memory_turn_request` (`session_id`, `request_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='chat 最近会话轮次';

CREATE TABLE IF NOT EXISTS `chat_memory_receipt` (
        `session_id` VARCHAR(128) NOT NULL COMMENT 'HMAC 会话标识',
        `request_id` VARCHAR(128) COLLATE utf8mb4_bin NOT NULL COMMENT '幂等请求标识',
        `expires_at` DATETIME(6) NOT NULL COMMENT '独立重试去重截止时间',
        -- 主键定义记录身份，防止同一业务记录重复创建。
        PRIMARY KEY (`session_id`, `request_id`),
        -- 联合索引支持对应字段过滤和有序读取，避免全表扫描。
        KEY `idx_chat_memory_receipt_expires` (`expires_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='chat 已提交请求回执';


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



-- END session-context-v1

-- BEGIN session-context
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

-- END session-context

-- BEGIN tags-knowledge-memory
-- 标签知识库增量：既有 MySQL 部署显式执行一次，可重复执行。
-- 在当前业务结构之后执行，仅新增知识正文和标签表，不改写记忆、配置或密钥。
-- 两表关系由应用事务维护，逻辑删除保留原文和标签，不添加外键。
CREATE TABLE IF NOT EXISTS chat_knowledge (
    id INT NOT NULL AUTO_INCREMENT COMMENT '只新增知识条目的自增标识',
    title VARCHAR(200) NOT NULL COMMENT '知识标题，新增后不可编辑',
    content TEXT NOT NULL COMMENT '知识正文，应用限制一至一万六千字符，新增后不可编辑',
    is_deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '逻辑删除标记，删除保留历史正文',
    create_time DATETIME NOT NULL COMMENT '知识创建时间',
    PRIMARY KEY (id),
    KEY idx_knowledge_active_id (is_deleted, id) COMMENT '按有效状态和标识分页'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='管理员维护的只新增共享知识';

CREATE TABLE IF NOT EXISTS chat_knowledge_tag (
    knowledge_id INT NOT NULL COMMENT '知识条目标识，由应用事务保证关联',
    tag VARCHAR(32) COLLATE utf8mb4_bin NOT NULL COMMENT '规范化主题标签，新增后不可编辑',
    PRIMARY KEY (knowledge_id, tag),
    KEY idx_knowledge_tag_lookup (tag, knowledge_id) COMMENT '按标签筛选知识和统计有效条目'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='知识条目与主题标签关联';

-- END tags-knowledge-memory

-- BEGIN tool-call-payloads
-- 用途：为既有 MySQL 工具步骤增加脱敏入参和返回值。
-- 执行顺序：Agent 目录与记录初始化后、新版本服务启动前执行一次。
-- 数据影响：仅增加两个可空 JSON 列，不重建或删除表，不改写历史步骤。
-- 历史空值表示未记录，取消或异常没有实际返回时明确保存结果未知信息。
ALTER TABLE agent_bot_agent_step
  ADD COLUMN arguments JSON NULL DEFAULT NULL
    COMMENT '工具调用的脱敏入参；历史空值表示未记录' AFTER summary,
  ADD COLUMN result JSON NULL DEFAULT NULL
    COMMENT '脱敏返回值或未知结果错误信息；不包含媒体二进制' AFTER arguments;

-- END tool-call-payloads

-- BEGIN unified-call-records
-- 统一普通调用、Agent 与旧系统调用记录；先执行本脚本，再运行 records migrate。
-- 仅新增表，不修改或删除原始记录。来源唯一键支持重复执行历史导入。
CREATE TABLE IF NOT EXISTS agent_bot_call_record (
  `id` INT NOT NULL AUTO_INCREMENT COMMENT '统一调用记录主键',
  `session_Id` VARCHAR(255) COLLATE utf8mb4_bin DEFAULT NULL COMMENT '会话标识',
  `content` TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin COMMENT '用户输入正文',
  `replay_context` TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin COMMENT '模型回复正文',
  `create_time` DATETIME DEFAULT NULL COMMENT '调用记录时间，保留源时间',
  `created_at_utc` DATETIME(6) DEFAULT NULL COMMENT '普通执行原始UTC时间，保留微秒；其他历史来源可空',
  `duration` INT DEFAULT NULL COMMENT '调用耗时，单位 ms',
  `user_certificate` VARCHAR(255) COLLATE utf8mb4_bin DEFAULT NULL COMMENT '用户凭据摘要，不保存原始凭据',
  `model` VARCHAR(255) COLLATE utf8mb4_bin DEFAULT NULL COMMENT '实际调用模型',
  `data` JSON DEFAULT NULL COMMENT '响应数据、用量及兼容扩展字段',
  `request_context` JSON DEFAULT NULL COMMENT 'AI请求上下文（不含临时凭据）',
  `request_id` VARCHAR(255) COLLATE utf8mb4_bin DEFAULT NULL COMMENT '请求关联标识',
  `type` VARCHAR(16) COLLATE utf8mb4_bin NOT NULL COMMENT '类型：ordinary、agent、auto_speak、unknown',
  `source` VARCHAR(191) COLLATE utf8mb4_bin NOT NULL COMMENT '来源系统及表的稳定命名空间',
  `source_id` VARCHAR(64) COLLATE utf8mb4_bin NOT NULL COMMENT '来源记录原始主键',
  `execution_id` CHAR(32) COLLATE utf8mb4_bin DEFAULT NULL COMMENT '本地执行标识，保留步骤和附件关联',
  `status` VARCHAR(16) COLLATE utf8mb4_bin NOT NULL COMMENT '执行状态，缺失历史状态为 unknown',
  PRIMARY KEY (`id`),
  KEY idx_call_time (`create_time`, `id`) COMMENT '按调用时间稳定分页',
  KEY idx_call_source_created (`source`, `created_at_utc`, `execution_id`) COMMENT '普通来源按原始UTC微秒和执行标识分页',
  UNIQUE KEY uk_call_source (`source`, `source_id`) COMMENT '来源内去重，避免不同系统主键冲突',
  KEY idx_call_type (`type`, `create_time`, `id`) COMMENT '按类型分页',
  KEY idx_call_session (`session_Id`, `create_time`, `id`) COMMENT '按会话分页',
  KEY idx_call_status (`status`, `create_time`, `id`) COMMENT '按状态分页'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='统一 AI 调用记录';

-- END unified-call-records

