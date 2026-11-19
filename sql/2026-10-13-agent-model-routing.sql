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
