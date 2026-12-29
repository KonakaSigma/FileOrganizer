"""分类规则、文件夹命名与同名目录决策。"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
INVALID_NAME_CHARS = frozenset('<>:"/\\|?*')
REPARSE_ATTRIBUTE = 0x400


class UnknownRuleError(ValueError):
    """分类规则非法。"""


def safe_folder(name: str) -> str:
    """把文件夹名归一为 Windows 合法名称。"""
    cleaned = "".join(
        "_" if ch in INVALID_NAME_CHARS or ord(ch) < 32 else ch for ch in name
    )
    cleaned = cleaned.strip().rstrip(". ")
    if cleaned.upper() in RESERVED_NAMES:
        cleaned = "_" + cleaned
    return (cleaned or "其他")[:120].rstrip(". ") or "其他"


def created_month(creation_ts: float) -> str:
    """按创建时间返回 YYYY-MM；异常时间归入 未知日期。"""
    if creation_ts <= 0:
        return "未知日期"
    try:
        dt = datetime.fromtimestamp(creation_ts)
    except (OSError, OverflowError, ValueError):
        return "未知日期"
    if dt.year < 1970 or dt > datetime.now():
        return "未知日期"
    return dt.strftime("%Y-%m")


def base_folder_name(path: Path, rule: str, creation_ts: float) -> str:
    """计算基础目标文件夹名（尚未考虑同名区分）。"""
    if rule == "type":
        ext = path.suffix.lstrip(".").lower()
        return safe_folder(ext or "无扩展名")
    if rule == "date":
        return created_month(creation_ts)
    raise UnknownRuleError(f"未知分类规则: {rule}")


def top_level_kinds(root: Path) -> dict[str, str]:
    """返回顶层条目名到 dir / file / other 的映射（大小写键保留磁盘原名）。"""
    kinds: dict[str, str] = {}
    with os.scandir(root) as entries:
        for entry in entries:
            try:
                attrs = int(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0))
                if entry.is_symlink() or (attrs & REPARSE_ATTRIBUTE):
                    kinds[entry.name] = "other"
                elif entry.is_dir(follow_symlinks=False):
                    kinds[entry.name] = "dir"
                elif entry.is_file(follow_symlinks=False):
                    kinds[entry.name] = "file"
                else:
                    kinds[entry.name] = "other"
            except OSError:
                kinds[entry.name] = "other"
    return kinds


def _casefold_lookup(existing_kinds: dict[str, str]) -> dict[str, tuple[str, str]]:
    return {name.casefold(): (name, kind) for name, kind in existing_kinds.items()}


def _candidate_free(root: Path, candidate: str, lookup: dict, used_names: set[str]) -> bool:
    cf = candidate.casefold()
    if cf in lookup or cf in used_names:
        return False
    # 兼容失效符号链接以及非 Windows 文件系统的大小写敏感路径。
    return not os.path.lexists(os.path.join(root, candidate))


def resolve_target_dir(
    root: Path,
    base_name: str,
    merge_existing: bool,
    existing_kinds: dict[str, str] | None = None,
    used_names: set[str] | None = None,
) -> tuple[str, str]:
    """返回 (最终文件夹名, 命名说明)。

    - 名称比较遵循 Windows 大小写不敏感语义。
    - merge_existing=True 且已有真实普通目录时，返回磁盘上的实际目录名以并入。
    - 不并入时生成 base_1 / base_2，并避开本次方案已为其他分类分配的目录名。
    """
    if existing_kinds is None:
        existing_kinds = top_level_kinds(root)
    used = used_names or set()
    lookup = _casefold_lookup(existing_kinds)
    match = lookup.get(base_name.casefold())

    if match is not None and match[1] == "dir" and merge_existing:
        return match[0], "并入已存在的同名文件夹"

    if match is not None:
        index = 1
        while not _candidate_free(root, f"{base_name}_{index}", lookup, used):
            index += 1
        candidate = f"{base_name}_{index}"
        prefix = (
            "顶层存在同名文件夹，自动区分为 "
            if match[1] == "dir"
            else "顶层存在同名非目录或链接条目，自动区分为 "
        )
        return candidate, prefix + candidate

    if base_name.casefold() in {name.casefold() for name in used} or os.path.lexists(
        os.path.join(root, base_name)
    ):
        index = 1
        while not _candidate_free(root, f"{base_name}_{index}", lookup, used):
            index += 1
        candidate = f"{base_name}_{index}"
        return candidate, "避免与本次其他目标文件夹重名，自动区分为 " + candidate

    return base_name, "新建文件夹"
