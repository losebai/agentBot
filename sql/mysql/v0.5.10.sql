-- 用途：0.5.10 版本的数据库增量合集。
-- 起点与顺序：按 UPGRADE-AUTOMATIC.md 和启动迁移清单逐段执行。
-- 数据影响：保留原迁移 ID、语句、校验和与中断恢复规则，不重建业务库。
-- 执行：由版本升级程序选择尚未完成的片段；不要直接整文件执行。

-- BEGIN agent-personality
-- 用途：为已完成旧版基线升级的 Agent 新增独立人格字段；目标版本 0.5.10。
-- 顺序：在既有登记增量后执行；先加可空列，仅回填该新列，再收紧为非空。
-- 数据影响：所有既有角色、模型、工具、凭据与历史原样保留，旧 Agent 人格为空。
-- MySQL DDL 会隐式提交；启动升级器核验列状态后跳过已完成步骤，支持中断重入。
ALTER TABLE agent_bot_agent
    ADD COLUMN personality_prompt MEDIUMTEXT NULL COMMENT '独立人格设定，空字符串表示仅使用角色设定';

UPDATE agent_bot_agent SET personality_prompt='' WHERE personality_prompt IS NULL;

ALTER TABLE agent_bot_agent
    MODIFY COLUMN personality_prompt MEDIUMTEXT NOT NULL COMMENT '独立人格设定，空字符串表示仅使用角色设定';

-- END agent-personality

-- BEGIN stickers-init
-- 表情包图库增量，适用完整 0.5.5 至 0.5.10 业务库；按登记清单在既有增量后执行。
-- 仅新增独立表与索引，不改写已有配置、凭据或业务数据；可重入，不自动启用插件。
CREATE TABLE IF NOT EXISTS agent_bot_sticker (
    id CHAR(32) NOT NULL COMMENT '服务端随机32位十六进制标识，不接受客户端路径',
    name VARCHAR(255) NOT NULL COMMENT '管理员命名',
    tags_json TEXT NOT NULL COMMENT '管理员维护的有序标签JSON数组',
    description TEXT NOT NULL COMMENT '识图或管理员维护的画面说明',
    emotion VARCHAR(100) NOT NULL COMMENT '主要情绪',
    usage_hint TEXT NOT NULL COMMENT '适用聊天场景',
    enabled BOOLEAN NOT NULL DEFAULT TRUE COMMENT '停用后禁止机器人发送',
    revision BIGINT NOT NULL DEFAULT 1 COMMENT '乐观更新修订',
    mime_type VARCHAR(32) NOT NULL COMMENT '已验证原件容器的媒体类型',
    size_bytes BIGINT NOT NULL COMMENT '原件字节数',
    sha256 CHAR(64) NOT NULL COMMENT '原件完整性摘要，墓碑仍保留',
    active_sha256 CHAR(64) NULL COMMENT '只对活跃原件去重，删除设NULL允许再次上传',
    width INT NOT NULL COMMENT '原件画布宽',
    height INT NOT NULL COMMENT '原件画布高',
    frame_count INT NOT NULL COMMENT '已解码验证帧数',
    animated BOOLEAN NOT NULL COMMENT '原件是否为GIF动画',
    analysis_status VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT '识图生命周期pending、ready或failed',
    analysis_error VARCHAR(100) NULL COMMENT '仅保存安全错误码，不保存供应商正文',
    storage_key CHAR(32) NOT NULL COMMENT '原件服务端私有文件键',
    preview_key CHAR(32) NOT NULL COMMENT '静态PNG预览服务端私有文件键',
    preview_size_bytes BIGINT NOT NULL COMMENT '预览完整性大小',
    preview_sha256 CHAR(64) NOT NULL COMMENT '预览完整性摘要',
    deleted BOOLEAN NOT NULL DEFAULT FALSE COMMENT '删除墓碑先阻止访问再清理文件',
    created_at DATETIME(6) NOT NULL COMMENT 'UTC创建时间',
    updated_at DATETIME(6) NOT NULL COMMENT 'UTC最后修订时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_sticker_active_sha256 (active_sha256) COMMENT '活跃原件去重，墓碑允许空值',
    UNIQUE KEY uq_sticker_storage_key (storage_key) COMMENT '原件文件键只归属一条记录',
    UNIQUE KEY uq_sticker_preview_key (preview_key) COMMENT '预览文件键只归属一条记录',
    KEY ix_sticker_active_created (deleted, enabled, created_at, id) COMMENT '按活跃状态与创建时间分页'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='独立表情包图库，文件位置仅服务端可见';

-- END stickers-init

