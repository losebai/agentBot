"""将普通服务入口的运行日志按本地日期追加到持久文件。"""

from __future__ import annotations

from pathlib import Path

from nonebot import logger

_sink_id: int | None = None


def configure_daily_log(directory: Path | None = None) -> None:
    """按天分文件且同日重启继续追加；不移除已有的控制台日志。"""
    global _sink_id
    if _sink_id is not None:
        return
    root = Path.cwd() if directory is None else directory
    log_dir = root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    _sink_id = logger.add(
        log_dir / "taobot-{time:YYYY-MM-DD}.log",
        rotation="00:00", mode="a", encoding="utf-8", enqueue=True, level="INFO",
        diagnose=False, backtrace=False,
    )
