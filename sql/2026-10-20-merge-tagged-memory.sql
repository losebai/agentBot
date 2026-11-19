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
