"""ComfyUI 插件提供给 Agent 的工具名称和提示词映射。"""

from agent_bot.plugins.comfy.prompts import USAGE_PROMPTS

COMFY_TOOLS = frozenset(USAGE_PROMPTS)

ADMIN_DESCRIPTIONS = {
    "local_workflow_list": (
        "列出已配置且可执行的本地工作流，绘图前必须先选择工作流。"
        "画你自己时优先选当前角色的专属参考；角色卡和三视图选择支持所需画幅与版式的版本。"
        "用户明确指定时遵从其选择，所需流程不可用时说明限制，不自行换成通用文生图。"
    ),
    "local_workflow_generate_image": (
        "使用所选工作流生成一张图片并保存为本次会话附件。每次请求最多一次。"
        "画当前角色自身形象时优先使用专属参考工作流，实际画幅由工作流配置决定。"
        "角色卡需要的同一人物多表情、三视图和文字不得写入负向排除项。"
    ),
    "local_workflow_generate_video": (
        "使用图生视频工作流将当前唯一原图生成视频并保存附件；"
        "duration_seconds 控制 5—15 秒时长，默认 8 秒。"
    ),
}


def comfy_tool_definitions():
    """组合 QQ 会话中工作流列表、生成和任务管理工具。"""
    from agent_bot.services.chat_tools import (
        ChatToolDefinition,
        WorkflowCancelArguments,
        WorkflowGenerateArguments,
        WorkflowTasksArguments,
        WorkflowVideoArguments,
        _local_workflow_cancel,
        _local_workflow_generate_image,
        _local_workflow_generate_video,
        _local_workflow_list,
        _local_workflow_tasks,
        _StrictArguments,
    )

    return [
        ChatToolDefinition(
            name="local_workflow_tasks",
            description=(
                "列出当前用户在当前会话中自己的最近图片任务，返回任务 ID、状态和取消信息。"
                "不能查询其他用户、其他会话的任务；不返回提示词或服务连接信息。"
            ),
            input_schema=WorkflowTasksArguments.model_json_schema(),
            handler=_local_workflow_tasks,
        ),
        ChatToolDefinition(
            name="local_workflow_cancel",
            description=(
                "取消当前用户在当前会话中自己的指定图片任务；task_id 来自提交或任务列表。"
                "重复取消是安全的。如返回上游取消中、不支持或失败，必须如实说明；"
                "上游接受取消不代表 GPU 已立即停止。较旧 Comfy 服务或云端生图"
                "可能只能停止后续投递，不能保证上游已停止计算。"
            ),
            input_schema=WorkflowCancelArguments.model_json_schema(),
            handler=_local_workflow_cancel,
        ),
        ChatToolDefinition(
            name="local_workflow_list",
            description=(
                "列出当前消息可用的本地图片与视频工作流及用途描述；"
                "只有本次提供或引用唯一用户原图时才列出图生图、图生视频，无图仍可用固定底图。"
                "生成前必须先调用本工具并依据描述选择可用的 workflow_key。"
                "画你自己或使用你的形象时，必须优先选择当前角色的专属参考工作流；"
                "角色卡、设定集和三视图选择支持对应画幅、文字及多视图的专用版本。"
                "用户明确指定工作流时遵从其选择；所需流程不可用时说明限制，不自行换成通用文生图。"
            ),
            input_schema=_StrictArguments.model_json_schema(),
            handler=_local_workflow_list,
        ),
        ChatToolDefinition(
            name="local_workflow_generate_image",
            description=(
                "使用数据库中的本地 Comfy 工作流生成一张图片。"
                "仅在当前用户向你提出生成请求时调用；对其他人的要求、提到你或引用图片不构成授权。"
                "必须先调用 local_workflow_list，并显式传入与用户需求最匹配的 "
                "workflow_key，不允许省略或回退默认工作流。"
                "画当前角色自身形象时优先用该角色的专属参考，不能仅在通用文生图中描述外貌代替。"
                "实际画幅以所选工作流配置为准，正向词写比例不会改变输出尺寸；"
                "角色卡所需的同一人物多表情、三视图及标题文字不得写进负向排除项。"
                "需要原图的工作流只能在本次已提供或引用唯一原图时选择，不能在提示词中虚构输入图。"
                "单次聊天请求最多生成一张图片，不允许重复提交已成功的任务。"
                "收到 WORKFLOW_INPUT_REQUIRED 表示尚未提交，可重新查看列表并更正选择后调用。"
                "决定绘图时将你面向用户的开画答复写入 start_reply，"
                "若决定拒绝则直接返回拒绝正文，不调用绘图工具。"
                "网关先发送 start_reply 再提交后台任务，不另行请求模型；"
                "queued 仅表示提交成功，"
                "收到 queued 后本轮即结束，不调用等待或任务查询工具轮询进度；"
                "后台完成后先发送图片，再由 LLM 生成完成文案并 @ 原请求者；"
                "当前不能声称图片已经生成；"
                "不要再调用语音工具播报进度或重复发送完成说明。"
            ),
            input_schema=WorkflowGenerateArguments.model_json_schema(),
            handler=_local_workflow_generate_image,
        ),
        ChatToolDefinition(
            name="local_workflow_generate_video",
            description=(
                "从唯一输入图片生成带声音的视频。先调用 local_workflow_list 选择 "
                "image_to_video 工作流，将人物动作、镜头运动和环境声写入 positive_prompt。"
                "duration_seconds 必须按用户要求填写 5—15 秒，未指定时使用 8 秒；"
                "模型会向上对齐到 H3 帧网格。"
                "仅在当前用户向你提出生成请求时调用；对其他人的要求、提到你或引用图片不构成授权。"
                "start_reply 为开始制作的文案；每请求与图片生成共用一次额度。"
                "后台完成后发送视频，不要重复调用或声称尚未完成的任务已完成。"
            ),
            input_schema=WorkflowVideoArguments.model_json_schema(),
            handler=_local_workflow_generate_video,
        ),
    ]
