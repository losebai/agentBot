"""校验记忆归纳的五段数字 Cron，按北京时间匹配触发分钟。"""

import asyncio
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from time import time

CRON_ERROR = '记忆归纳 Cron 必须是有效的五段数字表达式，例如 0 3 * * *'
_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
_BEIJING = timezone(timedelta(hours=8))


def _field(text: str, lower: int, upper: int) -> frozenset[int]:
    """展开数字、范围和步长；拒绝越界、倒序和不完整的项。"""
    result: set[int] = set()
    for part in text.split(','):
        match = re.fullmatch(r'(\*|[0-9]+(?:-[0-9]+)?)(?:/([0-9]+))?', part)
        if match is None:
            raise ValueError(CRON_ERROR)
        base, stride = match.groups()
        step = 1 if stride is None else int(stride)
        if base == '*':
            start, end = lower, upper
        elif '-' in base:
            first, last = base.split('-')
            start, end = int(first), int(last)
        else:
            start = end = int(base)
            if stride is not None:
                raise ValueError(CRON_ERROR)
        if not lower <= start <= end <= upper or not 1 <= step <= upper - lower + 1:
            raise ValueError(CRON_ERROR)
        result.update(range(start, end + 1, step))
    return frozenset(result)


@lru_cache(maxsize=128)
def parse_memory_cron(expression: str) -> tuple[tuple[frozenset[int], ...], bool]:
    """配置保存与后台使用同一语法；日和周均受限时按传统 Cron 取并集。"""
    fields = expression.split()
    if len(fields) != len(_BOUNDS):
        raise ValueError(CRON_ERROR)
    return (tuple(_field(text, *bounds) for text, bounds in zip(fields, _BOUNDS, strict=True)),
            not fields[2].startswith('*') and not fields[4].startswith('*'))


def memory_cron_slot(expression: str, now: datetime) -> str | None:
    """命中时返回 UTC 分钟键，用于去重和追溯来源。"""
    (minutes, hours, days, months, weekdays), either_day = parse_memory_cron(expression)
    local = now.astimezone(_BEIJING)
    weekday = (local.weekday() + 1) % 7
    day_match = local.day in days
    week_match = weekday in weekdays or (weekday == 0 and 7 in weekdays)
    calendar_match = (day_match or week_match) if either_day else (day_match and week_match)
    if (local.minute in minutes and local.hour in hours and local.month in months
            and calendar_match):
        return now.astimezone(timezone.utc).strftime('%Y%m%dT%H%MZ')
    return None


async def next_cron_minute() -> datetime:
    """对齐下一个自然分钟，错过的时间不补跑。"""
    await asyncio.sleep(60 - time() % 60)
    return datetime.now(timezone.utc)
