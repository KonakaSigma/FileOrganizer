"""顶层文件只读扫描与 Windows 文件属性辅助。"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

from .guard import assert_allowed_directory
from ..models import FileItem

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def windows_attributes(path: str | Path) -> int:
    """读取 Windows 文件属性位；非 Windows 或路径不可访问时回退到 lstat。"""
    if os.name != "nt":
        try:
            return int(getattr(Path(path).stat(follow_symlinks=False), "st_file_attributes", 0))
        except OSError:
            return 0
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetFileAttributesW.restype = wintypes.DWORD
    kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    attrs = kernel32.GetFileAttributesW(str(path))
    return attrs if attrs != INVALID_FILE_ATTRIBUTES else 0


def is_reparse_path(path: str | Path) -> bool:
    """判断路径是否为符号链接或 Junction/挂载点等重解析点。"""
    p = Path(path)
    if p.is_symlink():
        return True
    return bool(windows_attributes(p) & FILE_ATTRIBUTE_REPARSE_POINT)


def scan_directory(
    root: str | Path,
    *,
    include_hidden: bool = False,
    project_root: Path | None = None,
) -> list[FileItem]:
    """只读扫描所选目录的顶层普通文件，按文件名排序；跳过链接、重解析点与隐藏项。"""
    base = assert_allowed_directory(root, project_root=project_root)
    with os.scandir(base) as raw:
        entries = sorted(raw, key=lambda e: e.name.lower())

    items: list[FileItem] = []
    for entry in entries:
        try:
            if entry.is_symlink():
                continue
            attrs = windows_attributes(entry.path)
            if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
            if not include_hidden:
                is_hidden = bool(attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))
                if is_hidden or entry.name.startswith("."):
                    continue
            stat = entry.stat(follow_symlinks=False)
        except OSError:
            # 扫描期间被外部程序移走或无法读取的文件不纳入本次方案。
            continue
        path = Path(entry.path)
        items.append(
            FileItem(
                name=entry.name,
                src=path,
                size=stat.st_size,
                created_at=stat.st_ctime,
                suffix=path.suffix,
            )
        )
    return items
