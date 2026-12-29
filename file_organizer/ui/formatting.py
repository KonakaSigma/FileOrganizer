"""界面显示用的格式化辅助函数。"""

from __future__ import annotations

from datetime import datetime


def format_size(num: int | float) -> str:
    value = float(num)
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
    return f"{value:.1f} TB"


def format_created(ts: float) -> str:
    if ts <= 0:
        return "未知日期"
    try:
        dt = datetime.fromtimestamp(ts)
    except (OSError, OverflowError, ValueError):
        return "未知日期"
    if dt.year < 1970 or dt > datetime.now():
        return "未知日期"
    return dt.strftime("%Y-%m-%d %H:%M")


def format_stats_line(stats: dict[str, int]) -> str:
    if not stats:
        return "无"
    return " · ".join(f"{name} {count}" for name, count in stats.items())


def format_iso_minute(value: str | None) -> str:
    if not value:
        return "-"
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value[:16]
