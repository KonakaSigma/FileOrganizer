"""目录准入守卫：拒绝程序自身所在目录与系统关键目录。"""

from __future__ import annotations

import os
import sys
from pathlib import Path


class ForbiddenDirectoryError(ValueError):
    """所选目录被准入守卫拒绝。"""


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path.resolve())))


def _protected_roots(project_root: Path | None) -> list[tuple[Path, str, bool]]:
    """返回 (保护目录, 说明, 是否同时保护其所有子目录)。

    便携 exe 所在目录只保护目录本身，避免用户把 exe 放在“下载”后连下载目录的
    所有子文件夹都无法整理；Windows/Program Files 与源码包则保护整棵子树。
    """
    roots: list[tuple[Path, str, bool]] = []
    exe = Path(sys.executable)
    if exe.name:
        roots.append((exe.resolve().parent, "程序可执行文件所在目录", False))
    package_root = Path(__file__).resolve().parents[1]
    roots.append((package_root, "程序源码所在目录", True))
    if project_root is not None and _norm(Path(project_root)) != _norm(package_root):
        roots.append((Path(project_root).resolve(), "程序项目根目录", False))

    windir = os.environ.get("WINDIR")
    if windir:
        roots.append((Path(windir).resolve(), "Windows 系统目录及其子目录", True))
    for var, label in (
        ("PROGRAMFILES", "Program Files 目录及其子目录"),
        ("PROGRAMFILES(X86)", "Program Files (x86) 目录及其子目录"),
    ):
        value = os.environ.get(var)
        if value:
            roots.append((Path(value).resolve(), label, True))
    return roots


def forbidden_reasons(path: str | Path, *, project_root: Path | None = None) -> list[str]:
    """返回拒绝原因列表；空列表表示允许。"""
    try:
        target = Path(path).resolve()
    except (OSError, RuntimeError) as exc:
        return [f"目录路径无法解析（{exc}）"]
    if not target.is_dir():
        return ["所选路径不是有效目录"]

    reasons: list[str] = []
    if target == Path(target.anchor) or (os.name == "nt" and len(target.parts) == 1):
        reasons.append("盘符根目录")

    target_path = Path(_norm(target))
    for root, label, include_children in _protected_roots(project_root):
        root_path = Path(_norm(root))
        is_match = target_path == root_path
        if include_children and not is_match:
            try:
                is_match = target_path.is_relative_to(root_path)
            except ValueError:
                is_match = False
        if is_match and label not in reasons:
            reasons.append(label)
    return reasons


def assert_allowed_directory(path: str | Path, *, project_root: Path | None = None) -> Path:
    """校验目录准入；不满足时抛出 ForbiddenDirectoryError。"""
    target = Path(path).resolve()
    reasons = forbidden_reasons(target, project_root=project_root)
    if reasons:
        raise ForbiddenDirectoryError(
            "拒绝整理该目录：" + "、".join(reasons) + f"（{target}）"
        )
    return target
