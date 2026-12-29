"""方案执行：准入与新鲜度校验、建目录、逐条落盘移动、失败逆序回滚。"""

from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..models import Plan
from .guard import assert_allowed_directory
from .locking import DirectoryLockedError, operation_lock
from .log_store import default_log_dir, make_batch_id, prune_batches, save_batch
from .planner import build_plan, plan_summary, plan_stats
from .scanner import is_reparse_path


class PlanStaleError(RuntimeError):
    """预览后目录内容或方案发生变化，拒绝执行。"""


class ExecutionError(RuntimeError):
    """执行过程中发生错误（已尝试回滚或因安全前置检查未开始）。"""

    def __init__(
        self,
        message: str,
        *,
        rolled_back: bool = False,
        batch_id: str | None = None,
        rollback_failures: list[dict] | None = None,
    ) -> None:
        super().__init__(message)
        self.rolled_back = rolled_back
        self.batch_id = batch_id
        self.rollback_failures = rollback_failures or []


class _UserCancelled(Exception):
    pass


@dataclass
class ExecutionResult:
    batch_id: str
    root: Path
    rule: str
    total_files: int
    moved: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    created_folders: list[str] = field(default_factory=list)
    reused_folders: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    log_path: Path | None = None
    warning: str = ""


def _rollback(records: list[dict]) -> list[dict]:
    """按逆序把已移动的文件移回原位置；只移动文件，不删除任何目录或文件。"""
    failures: list[dict] = []
    for rec in reversed(records):
        dest, src = Path(rec["dest"]), Path(rec["src"])
        try:
            if not os.path.lexists(dest):
                if not os.path.lexists(src):
                    failures.append({"name": rec["name"], "reason": "待回滚文件已不在目标位置"})
                continue
            if os.path.lexists(src):
                failures.append({"name": rec["name"], "reason": "原位置已被占用，未覆盖"})
                continue
            os.rename(dest, src)
        except OSError as exc:
            failures.append({"name": rec["name"], "reason": str(exc)})
    return failures


def _plan_signature(plan: Plan) -> tuple:
    return (
        plan.rule,
        bool(plan.merge_existing),
        bool(plan.include_hidden),
        [
            (
                e.item.name,
                str(e.item.src),
                e.item.size,
                e.item.created_at,
                e.base_dir,
                e.target_dir,
                str(e.dest),
                e.status,
                e.reason,
            )
            for e in plan.entries
        ],
    )


def _valid_component(name: str) -> bool:
    return bool(name) and name not in (".", "..") and Path(name).name == name and "/" not in name and "\\" not in name


def _verify_and_canonicalize_plan(
    plan: Plan, base: Path, project_root: Path | None
) -> Plan:
    """重新从磁盘规划并与传入方案全量比对，防止预览后变化或伪造 Plan 越界。"""
    if any(not _valid_component(e.target_dir) for e in plan.entries):
        raise PlanStaleError("方案包含非法目标文件夹路径，已拒绝执行")
    fresh = build_plan(
        base,
        plan.rule,
        merge_existing=plan.merge_existing,
        include_hidden=plan.include_hidden,
        project_root=project_root,
    )
    if _plan_signature(fresh) != _plan_signature(plan):
        raise PlanStaleError("目录内容、目标目录或同名冲突在预览后发生变化，请重新预览后再执行")
    return fresh


def _safe_prune(ld: Path) -> None:
    try:
        prune_batches(log_dir=ld)
    except OSError:
        pass


def execute_plan(
    plan: Plan,
    *,
    log_dir: str | Path | None = None,
    progress=None,
    cancel_event=None,
    project_root: Path | None = None,
) -> ExecutionResult:
    """执行 Plan；仅使用同目录树内的 os.rename，失败立即逆序回滚。"""
    base = assert_allowed_directory(plan.root, project_root=project_root)
    ld = Path(log_dir) if log_dir is not None else default_log_dir()

    try:
        lock_ctx = operation_lock(base, ld)
        lock_ctx.__enter__()
    except DirectoryLockedError as exc:
        raise ExecutionError(f"无法开始整理：{exc}", rolled_back=False) from exc

    try:
        canonical = _verify_and_canonicalize_plan(plan, base, project_root)
        batch_id = make_batch_id()
        started_at = datetime.now().isoformat(timespec="seconds")
        result = ExecutionResult(
            batch_id=batch_id,
            root=base,
            rule=canonical.rule,
            total_files=len(canonical.entries),
            stats=plan_stats(canonical),
            summary=plan_summary(canonical),
        )
        result.skipped.extend(
            {
                "name": e.item.name,
                "src": str(e.item.src),
                "dest": str(e.dest),
                "reason": e.reason,
            }
            for e in canonical.entries
            if e.status == "skip"
        )

        def make_log(status: str, records: list[dict], finished_at: str = "") -> dict:
            return {
                "batch_id": batch_id,
                "root": str(base),
                "rule": canonical.rule,
                "merge_existing": canonical.merge_existing,
                "started_at": started_at,
                "finished_at": finished_at,
                "status": status,
                "records": list(records),
                "skipped": list(result.skipped),
                "created_folders": list(result.created_folders),
                "reused_folders": list(result.reused_folders),
                "stats": result.stats,
            }

        # 前置落盘：日志不可写时，在创建目录和移动任何文件之前就失败。
        try:
            result.log_path = save_batch(make_log("running", []), ld)
        except OSError as exc:
            raise ExecutionError(
                f"无法写入批次日志，本次未创建目录也未移动文件：{exc}", rolled_back=False
            ) from exc

        move_entries = [e for e in canonical.entries if e.status == "move"]
        target_dirs = list(OrderedDict.fromkeys(e.target_dir for e in move_entries))

        try:
            for name in target_dirs:
                path = base / name
                if os.path.lexists(path):
                    result.reused_folders.append(name)
                else:
                    path.mkdir(parents=False, exist_ok=False)
                    result.created_folders.append(name)
                # 对复用目录和刚建目录统一复核链接属性与根目录边界。
                if is_reparse_path(path) or not path.is_dir():
                    raise OSError(f"目标位置是链接、重解析点或非普通文件夹，已拒绝使用：{name}")
                if path.resolve().parent != base.resolve():
                    raise OSError(f"目标文件夹解析后超出所选目录，已拒绝使用：{name}")

            for index, entry in enumerate(move_entries, 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise _UserCancelled()
                if is_reparse_path(entry.item.src) or not entry.item.src.is_file():
                    raise OSError(f"源文件已变为链接或不可读取，中止整理：{entry.item.name}")
                if os.path.lexists(entry.dest):
                    result.skipped.append(
                        {
                            "name": entry.item.name,
                            "src": str(entry.item.src),
                            "dest": str(entry.dest),
                            "reason": "目标位置已存在同名文件",
                        }
                    )
                    continue
                try:
                    os.rename(entry.item.src, entry.dest)
                except OSError as exc:
                    is_cross_device = getattr(exc, "winerror", None) == 17 or getattr(exc, "errno", None) == 18
                    if is_cross_device:
                        raise OSError(
                            f"目标目录位于不同卷或为跨卷挂载点，已拒绝跨卷复制删除：{entry.item.name}"
                        ) from exc
                    raise OSError(f"移动 {entry.item.name} 失败：{exc}") from exc

                rec = {
                    "name": entry.item.name,
                    "src": str(entry.item.src),
                    "dest": str(entry.dest),
                    "size": entry.item.size,
                    "created_at": entry.item.created_at,
                }
                result.moved.append(rec)
                # 每移动一个文件立即原子落盘；若写日志失败，外层会把本条一并回滚。
                try:
                    save_batch(make_log("running", result.moved), ld)
                except OSError as exc:
                    raise OSError(f"移动后写入撤销日志失败：{exc}") from exc
                if progress is not None:
                    progress(index, len(move_entries), entry.item.name)

        except Exception as exc:
            failures = _rollback(result.moved)
            unresolved = [
                rec for rec in result.moved
                if not os.path.lexists(rec["src"]) or os.path.lexists(rec["dest"])
            ]
            rolled_back = not unresolved
            now = datetime.now().isoformat(timespec="seconds")
            final_log = make_log(
                "rolled_back" if rolled_back else "partial_rollback",
                result.moved if rolled_back else unresolved,
                finished_at=now,
            )
            final_log["error"] = str(exc)
            final_log["rollback_failures"] = failures
            log_warning = ""
            try:
                save_batch(final_log, ld)
            except OSError as log_exc:
                log_warning = f"（最终状态写入日志也失败：{log_exc}）"
            _safe_prune(ld)

            if isinstance(exc, _UserCancelled):
                message = "用户取消整理"
            else:
                message = f"整理失败：{exc}"
            if rolled_back:
                message += "，已把本次已移动的文件回滚到原位置。"
            else:
                message += f"，仍有 {len(unresolved)} 个文件未回到原位置，已保留中断批次记录供恢复。"
            message += log_warning
            raise ExecutionError(
                message,
                rolled_back=rolled_back,
                batch_id=batch_id,
                rollback_failures=failures,
            ) from exc

        finished_at = datetime.now().isoformat(timespec="seconds")
        final_log = make_log("success", result.moved, finished_at=finished_at)
        try:
            result.log_path = save_batch(final_log, ld)
        except OSError:
            try:
                result.log_path = save_batch(final_log, ld)
            except OSError as exc:
                result.warning = (
                    "文件整理已完成，但最终批次状态写入失败；当前记录保留为“未完成批次”，"
                    f"可在主界面顶部选择“保留现状”转为可撤销批次（{exc}）。"
                )
        _safe_prune(ld)
        return result
    finally:
        lock_ctx.__exit__(None, None, None)
