-- BEGIN agent-media-models
-- 用途：为 Agent 增加独立媒体模型绑定。
-- 顺序：在既有 Agent 与模型目录后执行；由启动迁移清单选取本片段。
-- 数据影响：新增可空外键，不自动选择模型，不改动供应商、密钥或历史媒体。
ALTER TABLE agent_bot_agent ADD COLUMN image_model_id BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '图片生成模型；空值表示未配置',
    ADD CONSTRAINT fk_agent_image_model FOREIGN KEY(image_model_id) REFERENCES agent_bot_ai_model(id);
ALTER TABLE agent_bot_agent ADD COLUMN audio_model_id BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '语音生成模型；空值表示未配置',
    ADD CONSTRAINT fk_agent_audio_model FOREIGN KEY(audio_model_id) REFERENCES agent_bot_ai_model(id);
-- END agent-media-models
