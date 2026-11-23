-- BEGIN agent-media-models
-- 用途：为 Agent 增加独立媒体模型绑定。
-- 顺序：在既有 Agent 与模型目录后执行；由启动迁移清单选取本片段。
-- 数据影响：新增可空外键，不自动选择模型，不改动供应商、密钥或历史媒体。
-- 外键阻止删除仍由 Agent 使用的生成模型。
ALTER TABLE agent_bot_agent ADD COLUMN image_model_id INTEGER DEFAULT NULL
    REFERENCES agent_bot_ai_model(id) CHECK (image_model_id IS NULL OR image_model_id >= 1);
-- 外键阻止删除仍由 Agent 使用的生成模型。
ALTER TABLE agent_bot_agent ADD COLUMN audio_model_id INTEGER DEFAULT NULL
    REFERENCES agent_bot_ai_model(id) CHECK (audio_model_id IS NULL OR audio_model_id >= 1);
-- END agent-media-models
