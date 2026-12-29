"""整理方案规划（预览与执行共用，纯只读）。"""

from __future__ import annotations

import os
from collections import OrderedDict
from pathlib import Path

from ..models import FileItem, Plan, PlanEntry
from .guard import assert_allowed_directory
from .rules import base_folder_name, created_month, resolve_target_dir, top_level_kinds
from .scanner import scan_directory


def build_plan(
    root: str | Path,
    rule: str,
    *,
    merge_existing: bool = False,
    include_hidden: bool = False,
    items: list[FileItem] | None = None,
    project_root: Path | None = None,
) -> Plan:
    """生成只读整理方案，不创建文件夹、不移动文件。"""
    base = assert_allowed_directory(root, project_root=project_root)
    if rule not in ("type", "date"):
        raise ValueError(f"未知分类规则: {rule}")

    existing_kinds = top_level_kinds(base)
    if items is None:
        items = scan_directory(base, include_hidden=include_hidden, project_root=project_root)

    entries: list[PlanEntry] = []
    folder_notes: dict[str, str] = {}
    allocated: dict[str, tuple[str, str]] = {}
    used_names: set[str] = set()

    for item in items:
        base_dir = base_folder_name(item.src, rule, item.created_at)
        cached = allocated.get(base_dir)
        if cached is None:
            target_dir, note = resolve_target_dir(
                base, base_dir, merge_existing, existing_kinds, used_names=used_names
            )
            allocated[base_dir] = (target_dir, note)
            used_names.add(target_dir)
        else:
            target_dir, note = cached

        dest = base / target_dir / item.name
        status = "move"
        reason = ""
        if os.path.lexists(dest):
            status = "skip"
            reason = "目标位置已存在同名文件"
        entries.append(
            PlanEntry(
                item=item,
                base_dir=base_dir,
                target_dir=target_dir,
                dest=dest,
                note=note,
                status=status,
                reason=reason,
            )
        )
        folder_notes[target_dir] = note

    return Plan(
        root=base,
        rule=rule,
        merge_existing=merge_existing,
        include_hidden=include_hidden,
        entries=entries,
        folder_notes=folder_notes,
        existing_kinds=existing_kinds,
    )


def _counter(values: list[str]) -> dict[str, int]:
    result: dict[str, int] = OrderedDict()
    for value in sorted(values):
        result[value] = result.get(value, 0) + 1
    return result


def plan_stats(plan: Plan) -> dict[str, dict[str, int]]:
    """同时给出按类型与按年月份的文件数量统计。"""
    by_type = _counter([e.base_dir for e in plan.entries])
    by_date = _counter([created_month(e.item.created_at) for e in plan.entries])
    return {"by_type": by_type, "by_date": by_date}


def plan_summary(plan: Plan) -> dict[str, int]:
    """汇总总数、拟移动数、跳过数与拟新建文件夹数。"""
    move_entries = [e for e in plan.entries if e.status == "move"]
    existing_dirs = {
        name.casefold() for name, kind in plan.existing_kinds.items() if kind == "dir"
    }
    new_folders = {e.target_dir for e in move_entries if e.target_dir.casefold() not in existing_dirs}
    return {
        "total_files": len(plan.entries),
        "move_count": len(move_entries),
        "skip_count": len(plan.entries) - len(move_entries),
        "new_folder_count": len(new_folders),
        "merge_folder_count": len({e.target_dir for e in move_entries} - new_folders),
    }
