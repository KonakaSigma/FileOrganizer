"""核心数据模型（与界面框架无关）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class FileItem:
    """所选目录顶层的一个普通文件。"""

    name: str
    src: Path
    size: int
    created_at: float
    suffix: str


@dataclass(frozen=True)
class PlanEntry:
    """单个文件的整理计划条目。"""

    item: FileItem
    base_dir: str
    target_dir: str
    dest: Path
    note: str = ""
    status: str = "move"  # "move" | "skip"
    reason: str = ""


@dataclass
class Plan:
    """一次整理的只读规划结果；预览与执行共用。"""

    root: Path
    rule: str  # "type" | "date"
    merge_existing: bool
    include_hidden: bool = False
    entries: list[PlanEntry] = field(default_factory=list)
    folder_notes: dict[str, str] = field(default_factory=dict)
    existing_kinds: dict[str, str] = field(default_factory=dict)


@dataclass
class BatchLog:
    """一次成功整理的操作批次日志。"""

    batch_id: str
    root: str
    rule: str
    started_at: str
    finished_at: str
    status: str = "success"  # success / undone / rolled_back
    records: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
