"""把本轮 MCP 图片登记为当前 QQ 会话素材，观察结果不会自动触发投递。"""

import json
from collections.abc import Awaitable, Callable

from agent_bot.agent.contracts import ToolResult
from agent_bot.materials.store import MaterialStore
from agent_bot.media.contracts import MediaScope


class McpImageMaterials:
    """只接收 MCP 转换器已解码的原图，不接收路径、URL 或模型声明的文件。"""

    def __init__(
        self, store: MaterialStore, scope: MediaScope, *,
        ensure_access: Callable[[], Awaitable[None]],
    ) -> None:
        """归属与授权检查由请求运行时注入，不能沿用连接池中上一条消息的身份。"""
        self.store, self.scope, self.ensure_access = store, scope, ensure_access

    async def register(self, result: ToolResult) -> ToolResult:
        """只登记真实成功结果；发送仍须显式调用已有 material_get 并重新校验权限。"""
        if result.is_error or not result.image_outputs:
            return result
        await self.ensure_access()
        materials = []
        for index, image in enumerate(result.image_outputs, 1):
            asset = await self.store.put(
                owner=self.scope.owner, name=f"工具图片-{result.name}-{index}",
                mime_type=image.media_type, data=image.data,
            )
            materials.append({"index": index, "id": asset.id, "mime_type": asset.mime_type})
        # 图片仅留在受控素材库与模型私有输入；记录和后续轮次只携带公开 ID。
        return result.model_copy(update={
            "image_outputs": (),
            "content": result.content + "\n\n[本轮工具图片素材]\n"
            + json.dumps({"materials": materials}, ensure_ascii=False)
            + "\n以上为本轮工具实际返回的图片，已登记到当前会话，尚未加入发送队列。"
            "用户要求发送这些图片时，直接使用上述真实ID逐张调用 material_get，无需重新检索。"
            "仅用于观察或操作定位时不要发送；窗口列表或UI树为空不代表截图空白。",
        })
