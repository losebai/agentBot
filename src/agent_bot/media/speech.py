"""语音工具共享的数据契约与稳定错误，不绑定具体合成供应商。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class GeneratedSpeech:
    """已经校验并写入本地目录的语音文件。"""

    path: Path
    media_type: str
    bytes: int


class SpeechService(Protocol):
    """入口借用的语音生成接口，不暴露客户端构建与关闭权限。"""

    async def generate(self, text: str) -> GeneratedSpeech:
        """返回已经校验并落盘的语音结果。"""
        ...


class GptSoVitsError(RuntimeError):
    """语音工具可安全返回给调用方的稳定错误；不携带上游响应正文。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
    ) -> None:
        """保存错误码和可选 HTTP 状态，隐藏凭据与上游正文。"""

        super().__init__(message)
        self.code = code
        self.status_code = status_code
