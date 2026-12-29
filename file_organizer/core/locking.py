"""同一目标目录的跨进程操作锁，防止并发整理/撤销互相踩踏。"""

from __future__ import annotations

import hashlib
import os
import threading
from contextlib import contextmanager
from pathlib import Path


class DirectoryLockedError(RuntimeError):
    """目标目录正在被另一个整理或撤销任务占用。"""


_PROCESS_LOCK = threading.Lock()
_PROCESS_HELD: set[str] = set()


def _key(root: Path) -> str:
    norm = os.path.normcase(os.path.normpath(str(root.resolve())))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:20]


@contextmanager
def operation_lock(root: str | Path, log_dir: str | Path):
    """获取目录排他锁；进程退出或被强杀时由操作系统自动释放。"""
    root_path = Path(root)
    key = _key(root_path)
    with _PROCESS_LOCK:
        if key in _PROCESS_HELD:
            raise DirectoryLockedError("该目录正在被另一个整理或撤销任务处理，请稍后再试")
        _PROCESS_HELD.add(key)

    fd = None
    locked_os = False
    try:
        locks_dir = Path(log_dir) / "locks"
        locks_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(locks_dir / f"{key}.lock"), os.O_CREAT | os.O_RDWR, 0o600)
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise DirectoryLockedError("该目录正在被另一个程序实例整理或撤销，请稍后再试") from exc
            locked_os = True
        yield
    finally:
        if fd is not None:
            if locked_os and os.name == "nt":
                import msvcrt

                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass
        with _PROCESS_LOCK:
            _PROCESS_HELD.discard(key)
