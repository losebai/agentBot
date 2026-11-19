-- 用途：退役已合并的长期记忆关联表，运行时只访问 chat_tagged_memory。
-- 顺序：停止服务、完整备份、迁移且 --verify-only 通过后执行；推荐工具 --retire-legacy 自动先核验。
-- 数据影响：永久删除三张旧关联表；事实表 ID、正文、墓碑、时间和内嵌关联保持不变。
-- 禁止在存在空作用域、孤儿、关联不一致或其他表引用这些旧表时执行。

-- 新结构尚未迁移时直接失败，不能删除仅存在于旧表中的授权与关联。
SELECT id,scope_id,scope,tags_json,material_ids_json FROM chat_tagged_memory LIMIT 0;

-- 先删除素材与标签关联，再删除旧授权类型表，不关闭外键约束。
DROP TABLE chat_memory_material,chat_memory_tag,chat_memory_scope;
