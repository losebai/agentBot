-- 用途：为既有 SQLite Agent 增加图片理解和显式错误转发模型。
-- 执行顺序：在 Agent、模型目录初始化后、启动新版本服务前执行一次。
-- 数据影响：增加可空列及引用约束，不删除或重建表，不修改历史模型绑定。
-- 执行时启用外键；初始化脚本与升级后有效列约束一致。
PRAGMA foreign_keys = ON;
-- 空图片模型继续使用 model_id，引用保护阻止模型被误删。
ALTER TABLE agent_bot_agent ADD COLUMN vision_model_id INTEGER DEFAULT NULL
  REFERENCES agent_bot_ai_model(id) CHECK (vision_model_id IS NULL OR vision_model_id >= 1);
-- 空备用模型禁用转发，运行时每请求最多接管一次。
ALTER TABLE agent_bot_agent ADD COLUMN fallback_model_id INTEGER DEFAULT NULL
  REFERENCES agent_bot_ai_model(id) CHECK (fallback_model_id IS NULL OR fallback_model_id >= 1);
