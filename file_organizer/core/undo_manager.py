"""撤销与中断恢复：依据批次日志恢复；只移动，不删除、不覆盖。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .guard import assert_allowed_directory
from .locking import operation_lock
from .log_store import (
    INTERRUPTED_STATUSES,
    UNDOABLE_STATUSES,
    default_log_dir,
    latest_undoable,
    load_batch,
    mark_undone,
    prune_batches,
    save_batch,
)


class NoUndoableBatchError(RuntimeError):
    """没有可撤销的成功批次。"""


@dataclass
class UndoResult:
    batch_id: str
    total: int
    restored: list[str] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    unresolved: int = 0
    status: str = ""


def _valid_record_paths(rec: dict, root: Path) -> tuple[Path, Path] | None:
    """校验记录必须是 root 直接包含的两个不同路径，阻止篡改日志越界移动文件。"""
    try:
        src = Path(rec["src"])
        dest = Path(rec["dest"])
    except (KeyError, TypeError, ValueError):
        return None
    root_norm = os.path.normcase(os.path.normpath(str(root)))
    src_parent = os.path.normcase(os.path.normpath(str(src.parent)))
    dest_parent = os.path.normcase(os.path.normpath(str(dest.parent)))
    # 非递归整理的路径结构必须是 root/文件 -> root/分类子目录/文件。
    dest_grandparent = os.path.normcase(os.path.normpath(str(dest.parent.parent)))
    if src_parent != root_norm or dest_grandparent != root_norm or dest_parent == root_norm:
        return None
    if dest.parent.name in (".", "..") or "/" in dest.parent.name or "\\" in dest.parent.name:
        return None
    if not src.name or not dest.name or src.name in (".", "..") or dest.name in (".", ".."):
        return None
    if os.path.normcase(str(src)) == os.path.normcase(str(dest)):
        return None
    return src, dest


def _restore_records(
    records: list[dict], root: Path, progress=None
) -> tuple[list[str], list[dict], list[dict]]:
    """返回 (恢复成功的文件名, 跳过说明, 仍需后续重试的原始记录)。"""
    restored: list[str] = []
    skipped: list[dict] = []
    remaining: list[dict] = []
    total = len(records)
    for index, rec in enumerate(reversed(records), 1):
        name = str(rec.get("name", ""))
        paths = _valid_record_paths(rec, root)
        if paths is None:
            skipped.append({"name": name or "未知文件", "reason": "日志路径不在原整理目录内，已拒绝恢复"})
        else:
            src, dest = paths
            name = src.name
            if not os.path.lexists(dest):
                skipped.append({"name": name, "reason": "目标位置已无此文件（可能已被用户移动）"})
            elif os.path.lexists(src):
                skipped.append({"name": name, "reason": "原位置已存在同名文件，未覆盖"})
                remaining.append(rec)
            else:
                try:
                    os.rename(dest, src)
                    restored.append(name)
                except OSError as exc:
                    skipped.append({"name": name, "reason": str(exc)})
                    remaining.append(rec)
        if progress is not None:
            progress(index, total, name or "未知文件")
    remaining.reverse()
    return restored, skipped, remaining


def _safe_prune(ld: Path) -> None:
    try:
        prune_batches(log_dir=ld)
    except OSError:
        pass


def undo_batch(
    batch_id: str | None = None,
    *,
    log_dir: str | Path | None = None,
    progress=None,
    project_root: Path | None = None,
    root: str | Path | None = None,
) -> UndoResult:
    """恢复最近一次或指定可撤销批次；冲突项保留在批次中供下次重试。"""
    ld = Path(log_dir) if log_dir is not None else default_log_dir()
    log = load_batch(batch_id, ld) if batch_id else latest_undoable(ld, root=root)
    if log is None:
        raise NoUndoableBatchError("未找到可撤销的整理批次")
    if log.get("status") not in UNDOABLE_STATUSES:
        raise NoUndoableBatchError(f"批次 {log['batch_id']} 当前不可撤销")

    base = assert_allowed_directory(log["root"], project_root=project_root)
    with operation_lock(base, ld):
        # 持锁后重新读取，避免并发状态变化。
        log = load_batch(log["batch_id"], ld)
        if log.get("status") not in UNDOABLE_STATUSES:
            raise NoUndoableBatchError(f"批次 {log['batch_id']} 已被处理")
        records = list(log.get("records", []))
        restored, skipped, remaining = _restore_records(records, base, progress)
        now = datetime.now().isoformat(timespec="seconds")
        log["undone_at"] = now
        log["last_skipped"] = skipped
        if remaining:
            log["status"] = "partial_undone"
            log["records"] = remaining
            log["restored_total"] = int(log.get("restored_total", 0)) + len(restored)
        else:
            log["status"] = "undone"
            log["records"] = records
            log["restored_total"] = int(log.get("restored_total", 0)) + len(restored)
            invalid = [s for s in skipped if s["reason"].startswith("日志路径")]
            if invalid:
                log["unresolved_records"] = invalid
        try:
            save_batch(log, ld)
        except OSError as exc:
            raise OSError(
                f"本次已恢复 {len(restored)} 个文件，但写入撤销状态失败：{exc}。"
                "请检查日志目录后重试撤销以核对剩余项。"
            ) from exc
    _safe_prune(ld)
    return UndoResult(
        batch_id=log["batch_id"],
        total=len(records),
        restored=restored,
        skipped=skipped,
        unresolved=len(remaining),
        status=log["status"],
    )


def recover_interrupted_batch(
    batch_id: str,
    *,
    log_dir: str | Path | None = None,
    progress=None,
    project_root: Path | None = None,
) -> UndoResult:
    """将未完成批次中已移动的文件恢复到原位置；冲突项保留供重试。"""
    ld = Path(log_dir) if log_dir is not None else default_log_dir()
    initial = load_batch(batch_id, ld)
    if initial.get("status") not in INTERRUPTED_STATUSES:
        raise NoUndoableBatchError(f"批次 {batch_id} 不是未完成批次")
    base = assert_allowed_directory(initial["root"], project_root=project_root)

    with operation_lock(base, ld):
        log = load_batch(batch_id, ld)
        if log.get("status") not in INTERRUPTED_STATUSES:
            raise NoUndoableBatchError(f"批次 {batch_id} 已被处理")
        records = list(log.get("records", []))
        restored, skipped, remaining = _restore_records(records, base, progress)
        now = datetime.now().isoformat(timespec="seconds")
        log["last_skipped"] = skipped
        if remaining:
            log["status"] = "partial_rollback"
            log["records"] = remaining
            log["restored_total"] = int(log.get("restored_total", 0)) + len(restored)
        else:
            log["status"] = "rolled_back"
            log["records"] = records
            log["restored_total"] = int(log.get("restored_total", 0)) + len(restored)
            log["finished_at"] = now
        save_batch(log, ld)
    _safe_prune(ld)
    return UndoResult(
        batch_id=batch_id,
        total=len(records),
        restored=restored,
        skipped=skipped,
        unresolved=len(remaining),
        status=log["status"],
    )


def adopt_interrupted_batch(
    batch_id: str,
    *,
    log_dir: str | Path | None = None,
    project_root: Path | None = None,
) -> dict:
    """用户确认保留中断时现状：把仍在目标位置的文件登记为可撤销成功批次。"""
    ld = Path(log_dir) if log_dir is not None else default_log_dir()
    initial = load_batch(batch_id, ld)
    if initial.get("status") not in INTERRUPTED_STATUSES:
        raise NoUndoableBatchError(f"批次 {batch_id} 不是未完成批次")
    base = assert_allowed_directory(initial["root"], project_root=project_root)

    with operation_lock(base, ld):
        log = load_batch(batch_id, ld)
        kept: list[dict] = []
        dropped: list[dict] = []
        for rec in log.get("records", []):
            paths = _valid_record_paths(rec, base)
            if paths is not None and os.path.lexists(paths[1]):
                kept.append(rec)
            else:
                dropped.append(rec)
        log["adopted_at"] = datetime.now().isoformat(timespec="seconds")
        log["finished_at"] = log.get("finished_at") or log["adopted_at"]
        log["adopted_from_interrupted"] = True
        if dropped:
            log["unresolved_records"] = log.get("unresolved_records", []) + dropped
        if kept:
            log["status"] = "success"
            log["records"] = kept
        else:
            log["status"] = "rolled_back"
            log["records"] = log.get("records", [])
        save_batch(log, ld)
    _safe_prune(ld)
    return log
