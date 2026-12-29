"""核心层：准入守卫、扫描、规则、规划、执行、日志、撤销与中断恢复。"""

from ..models import BatchLog, FileItem, Plan, PlanEntry
from .executor import ExecutionError, ExecutionResult, PlanStaleError, execute_plan
from .guard import ForbiddenDirectoryError, assert_allowed_directory, forbidden_reasons
from .locking import DirectoryLockedError
from .log_store import (
    default_log_dir,
    find_interrupted_batches,
    latest_undoable,
    list_corrupt_logs,
    save_batch,
)
from .planner import build_plan, plan_stats, plan_summary
from .rules import base_folder_name, created_month, resolve_target_dir, safe_folder
from .scanner import scan_directory
from .undo_manager import (
    NoUndoableBatchError,
    UndoResult,
    adopt_interrupted_batch,
    recover_interrupted_batch,
    undo_batch,
)

__all__ = [
    "BatchLog",
    "FileItem",
    "Plan",
    "PlanEntry",
    "ExecutionError",
    "ExecutionResult",
    "PlanStaleError",
    "execute_plan",
    "ForbiddenDirectoryError",
    "assert_allowed_directory",
    "forbidden_reasons",
    "DirectoryLockedError",
    "default_log_dir",
    "find_interrupted_batches",
    "latest_undoable",
    "list_corrupt_logs",
    "save_batch",
    "build_plan",
    "plan_stats",
    "plan_summary",
    "base_folder_name",
    "created_month",
    "resolve_target_dir",
    "safe_folder",
    "scan_directory",
    "NoUndoableBatchError",
    "UndoResult",
    "undo_batch",
    "recover_interrupted_batch",
    "adopt_interrupted_batch",
]
