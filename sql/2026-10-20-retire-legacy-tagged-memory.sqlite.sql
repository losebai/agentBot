-- 用途：退役已合并的长期记忆关联表，运行时只访问 chat_tagged_memory。
-- 顺序：停止服务、完整备份、迁移且 --verify-only 通过后执行；推荐工具 --retire-legacy 自动先核验。
-- 数据影响：事务删除三张旧关联表；事实原文、墓碑、时间与内嵌关联保持不变。
-- 禁止在存在空作用域、孤儿、关联不一致或其他表引用旧表时执行。

PRAGMA foreign_keys=ON;
BEGIN IMMEDIATE;
-- 新字段缺失时客户端须立即停止并回滚，不能继续删除旧来源。
SELECT id,scope_id,scope,tags_json,material_ids_json FROM chat_tagged_memory LIMIT 0;
-- 素材关联引用事实表，先删除关联可保留外键校验。
DROP TABLE chat_memory_material;
DROP TABLE chat_memory_tag;
DROP TABLE chat_memory_scope;
COMMIT;
