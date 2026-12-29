"""批次操作日志持久化（固定位于程序数据目录，不污染用户目录）。"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

_BATCH_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
UNDOABLE_STATUSES = frozenset({"success", "partial_undone"})
INTERRUPTED_STATUSES = frozenset({"running", "partial_rollback"})


def default_log_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "FileOrganizer" / "logs"


def make_batch_id(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return now.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


def _resolve_log_dir(log_dir: str | Path | None) -> Path:
    return Path(log_dir) if log_dir is not None else default_log_dir()


def _batch_path(batch_id: str, ld: Path) -> Path:
    if not _BATCH_ID_PATTERN.match(batch_id):
        raise ValueError("非法批次号")
    return ld / f"batch_{batch_id}.json"


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _same_root(value: str | None, root: str | Path | None) -> bool:
    if value is None:
        return root is None
    if root is None:
        return True
    try:
        left = os.path.normcase(os.path.normpath(str(Path(value).resolve())))
        right = os.path.normcase(os.path.normpath(str(Path(root).resolve())))
    except OSError:
        left = os.path.normcase(os.path.normpath(str(value)))
        right = os.path.normcase(os.path.normpath(str(root)))
    return left == right


def _refresh_latest_pointer(ld: Path) -> None:
    latest = latest_undoable(ld)
    pointer = ld / "latest.json"
    if latest is not None:
        _atomic_write(pointer, {"batch_id": latest["batch_id"]})
    else:
        pointer.unlink(missing_ok=True)


def save_batch(log: dict, log_dir: str | Path | None = None) -> Path:
    """原子并落盘写入批次日志；同步维护 latest.json 指针。"""
    ld = _resolve_log_dir(log_dir)
    path = _batch_path(log["batch_id"], ld)
    status = log.get("status")
    if status in UNDOABLE_STATUSES:
        _atomic_write(path, log)
        _atomic_write(ld / "latest.json", {"batch_id": log["batch_id"]})
    else:
        _atomic_write(path, log)
        if status == "undone":
            _refresh_latest_pointer(ld)
    return path


def load_batch(batch_id: str, log_dir: str | Path | None = None) -> dict:
    path = _batch_path(batch_id, _resolve_log_dir(log_dir))
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def list_batches(log_dir: str | Path | None = None) -> list[dict]:
    ld = _resolve_log_dir(log_dir)
    if not ld.is_dir():
        return []
    logs: list[dict] = []
    for path in sorted(ld.glob("batch_*.json")):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict) and isinstance(data.get("batch_id"), str):
                logs.append(data)
        except (OSError, json.JSONDecodeError):
            continue
    logs.sort(key=lambda item: (item.get("started_at", ""), item.get("batch_id", "")))
    return logs


def list_corrupt_logs(log_dir: str | Path | None = None) -> list[str]:
    """返回 JSON 损坏或结构无效的批次日志文件名（不做猜测性恢复）。"""
    ld = _resolve_log_dir(log_dir)
    if not ld.is_dir():
        return []
    corrupt: list[str] = []
    for path in sorted(ld.glob("batch_*.json")):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict) or not isinstance(data.get("batch_id"), str):
                corrupt.append(path.name)
        except (OSError, json.JSONDecodeError):
            corrupt.append(path.name)
    return corrupt


def latest_undoable(
    log_dir: str | Path | None = None, *, root: str | Path | None = None
) -> dict | None:
    """返回最近一个可撤销批次；传入 root 时仅返回该目录的批次。"""
    for log in reversed(list_batches(log_dir)):
        if log.get("status") in UNDOABLE_STATUSES and _same_root(log.get("root"), root):
            return log
    return None


def latest_activity(
    log_dir: str | Path | None = None, *, root: str | Path | None = None
) -> dict | None:
    """返回指定目录最近一次已完成/撤销整理（用于状态栏时间展示）。"""
    candidates = [
        log for log in list_batches(log_dir)
        if log.get("status") in ("success", "partial_undone", "undone") and _same_root(log.get("root"), root)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.get("finished_at") or item.get("started_at", ""))


def find_interrupted_batches(log_dir: str | Path | None = None) -> list[dict]:
    """返回因崩溃、强杀或部分回滚而未完成处理的批次。"""
    return [
        log for log in list_batches(log_dir)
        if log.get("status") in INTERRUPTED_STATUSES
    ]


def mark_undone(batch_id: str, log_dir: str | Path | None = None) -> dict:
    log = load_batch(batch_id, log_dir)
    log["status"] = "undone"
    log["undone_at"] = datetime.now().isoformat(timespec="seconds")
    save_batch(log, log_dir)
    return log


def prune_batches(
    *,
    keep: int = 20,
    max_age_days: int = 90,
    log_dir: str | Path | None = None,
) -> list[str]:
    """清理超出保留期的已撤销/已回滚日志；绝不删除可撤销或待恢复批次。"""
    ld = _resolve_log_dir(log_dir)
    cutoff = datetime.now() - timedelta(days=max_age_days)
    removed: list[str] = []

    def is_protected(log: dict) -> bool:
        return log.get("status") in (UNDOABLE_STATUSES | INTERRUPTED_STATUSES)

    def safe_unlink(log: dict) -> bool:
        try:
            _batch_path(log["batch_id"], ld).unlink(missing_ok=True)
            return True
        except OSError:
            return False

    for log in list_batches(ld):
        if is_protected(log):
            continue
        try:
            stamp = datetime.fromisoformat(log.get("finished_at") or log.get("started_at") or "")
        except ValueError:
            continue
        if stamp < cutoff and safe_unlink(log):
            removed.append(log["batch_id"])

    logs = list_batches(ld)
    if len(logs) > keep:
        for log in logs[: len(logs) - keep]:
            if not is_protected(log) and safe_unlink(log):
                removed.append(log["batch_id"])
    return removed
