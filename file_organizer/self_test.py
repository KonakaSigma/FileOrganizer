"""打包/源码通用自检：仅在指定的空测试目录内执行预览→执行→校验→撤销→中断恢复。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from .core import (
    build_plan,
    execute_plan,
    forbidden_reasons,
    latest_undoable,
    recover_interrupted_batch,
    undo_batch,
)
from .core.log_store import save_batch


def _snapshot(root: Path) -> list[tuple[str, str]]:
    return sorted(
        (str(p.relative_to(root)), hashlib.sha256(p.read_bytes()).hexdigest())
        for p in root.rglob("*")
        if p.is_file()
    )


def _name_hash_multiset(root: Path) -> list[tuple[str, str]]:
    return sorted(
        (p.name, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in root.rglob("*")
        if p.is_file()
    )


def run_self_test(work_dir: str | Path) -> dict:
    """在必须为空目录的 work_dir 内完成全流程自检，结束后清理自建内容。"""
    work = Path(work_dir).resolve()
    if work.exists():
        if not work.is_dir():
            raise ValueError(f"自检路径不是目录：{work}")
        if any(work.iterdir()):
            raise ValueError(f"自检目录必须为空目录，拒绝触碰已有内容：{work}")
    else:
        work.mkdir(parents=True)

    target = work / "target"
    logs = work / "logs"
    target.mkdir()
    checks: dict[str, bool] = {}
    details: dict = {}

    try:
        (target / "JPG").mkdir()
        (target / "JPG" / "keep.jpg").write_bytes(b"KEEP" * 8)
        samples = {
            "photo.jpg": b"JPG-DATA",
            "clip.mp4": b"MP4-DATA",
            "报告.pdf": b"PDF-DATA",
            "archive.tar.gz": b"GZ-DATA",
            "README": b"README-DATA",
            "素材.con": b"CON-DATA",
        }
        for name, data in samples.items():
            (target / name).write_bytes(data)

        # 1. 大小写同名目录不并入
        before = _snapshot(target)
        plan1 = build_plan(target, "type", merge_existing=False)
        jpg_targets = {e.target_dir for e in plan1.entries if e.item.suffix.lower() == ".jpg"}
        checks["casefold_distinguish_plan"] = jpg_targets == {"jpg_1"}
        result1 = execute_plan(plan1, log_dir=logs)
        checks["casefold_distinguish_execute"] = (
            (target / "jpg_1" / "photo.jpg").is_file()
            and (target / "JPG" / "keep.jpg").read_bytes() == b"KEEP" * 8
            and _name_hash_multiset(target) == _name_hash_multiset_from_snapshot(before)
        )
        undo1 = undo_batch(root=target, log_dir=logs)
        checks["undo_round1"] = (
            len(undo1.restored) == len(samples) and _snapshot(target) == before
        )

        # 2. 按日期规则执行与撤销
        plan2 = build_plan(target, "date")
        execute_plan(plan2, log_dir=logs)
        checks["date_rule_hash_unchanged"] = _name_hash_multiset(target) == _name_hash_multiset_from_snapshot(before)
        undo2 = undo_batch(root=target, log_dir=logs)
        checks["undo_round2"] = _snapshot(target) == before

        # 3. 模拟进程中断后的启动恢复
        mid_src = target / "photo.jpg"
        mid_dest = target / "JPG" / "photo.jpg"
        mid_size = mid_src.stat().st_size
        os.rename(mid_src, mid_dest)
        bid = "20260101-000000-selftest"
        save_batch(
            {
                "batch_id": bid,
                "root": str(target),
                "rule": "type",
                "started_at": "2026-01-01T00:00:00",
                "finished_at": "",
                "status": "running",
                "records": [
                    {
                        "name": "photo.jpg",
                        "src": str(mid_src),
                        "dest": str(mid_dest),
                        "size": mid_size,
                        "created_at": 0.0,
                    }
                ],
                "skipped": [],
            },
            logs,
        )
        rec = recover_interrupted_batch(bid, log_dir=logs)
        checks["interrupted_recovery"] = (
            rec.status == "rolled_back" and mid_src.is_file() and _snapshot(target) == before
        )
        checks["no_leftover_undoable"] = latest_undoable(logs, root=target) is None
        checks["guard_rejects_exe_dir"] = bool(forbidden_reasons(Path(sys.executable).parent))

        details["moved_round1"] = len(result1.moved)
        details["restored_round1"] = len(undo1.restored)
        details["restored_recovery"] = len(rec.restored)
    finally:
        # 只清理本函数在已确认空目录内创建的两个子目录。
        for created in (target, logs):
            if created.exists() and created.parent == work:
                shutil.rmtree(created)

    return {"ok": all(checks.values()), "version": "1.2.0", "checks": checks, "details": details}


def _name_hash_multiset_from_snapshot(snapshot: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return sorted((Path(rel).name, digest) for rel, digest in snapshot)


def run_gui_self_test(work_dir: str | Path) -> dict:
    """在打包或源码环境内驱动真实 Qt 模态弹窗完成 预览→执行→撤销 闭环。"""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow
    from .ui.preview_dialog import PreviewDialog
    from .ui.progress_dialog import ProgressDialog
    from .ui.style import APP_STYLE
    from .ui.undo_dialog import UndoDialog

    work = Path(work_dir).resolve()
    if work.exists():
        if not work.is_dir() or any(work.iterdir()):
            raise ValueError(f"GUI 自检目录必须为空目录：{work}")
    else:
        work.mkdir(parents=True)

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(APP_STYLE)
    target = work / "target"
    logs = work / "logs"
    target.mkdir()
    for name in ("photo.jpg", "文档.pdf", "video.mp4", "README"):
        (target / name).write_bytes(("DATA-" + name).encode("utf-8"))
    (target / "JPG").mkdir()
    (target / "JPG" / "keep.jpg").write_bytes(b"KEEP")
    before = _snapshot(target)
    checks: dict[str, bool] = {}
    messages: list[tuple] = []

    def drive_modal(handler, timeout_ms: int = 10000) -> None:
        deadline = time.monotonic() + timeout_ms / 1000.0

        def step():
            dialog = QApplication.activeModalWidget()
            if dialog is not None:
                handler(dialog)
                return
            if time.monotonic() < deadline:
                QTimer.singleShot(20, step)

        QTimer.singleShot(0, step)

    try:
        window = MainWindow(log_dir=logs)
        window._show_message = lambda kind, title, text: messages.append((kind, title, text))
        window.select_directory(target)
        checks["load_4_files"] = window.table.rowCount() == 4 and window.state == "S1"

        def confirm_preview(dlg):
            if isinstance(dlg, PreviewDialog):
                dlg.confirm()

        drive_modal(confirm_preview)
        window._on_preview()
        checks["preview_unlocks_execute"] = window.state == "S2" and window.execute_btn.isEnabled()

        def run_progress(dlg):
            if isinstance(dlg, ProgressDialog):
                dlg.start_execution()
                dlg.accept()

        drive_modal(run_progress)
        window._on_execute()
        checks["execute_moves_and_keeps_hash"] = (
            window.state == "S4"
            and (target / "jpg_1" / "photo.jpg").is_file()
            and (target / "JPG" / "keep.jpg").read_bytes() == b"KEEP"
            and _name_hash_multiset(target) == _name_hash_multiset_from_snapshot(before)
        )

        def run_undo(dlg):
            if isinstance(dlg, UndoDialog):
                dlg.confirm_undo()
                dlg.accept()

        drive_modal(run_undo)
        window._on_undo()
        checks["undo_restores_snapshot"] = window.state == "S5" and _snapshot(target) == before

        window.close()
        window.deleteLater()
        app.processEvents()
    finally:
        for created in (target, logs):
            if created.exists() and created.parent == work:
                shutil.rmtree(created)

    return {"ok": all(checks.values()), "mode": "gui-modal-offscreen", "checks": checks}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("用法：self-test <空目录> | gui-self-test <空目录>", file=sys.stderr)
        return 2
    if args[0] == "gui-self-test":
        report = run_gui_self_test(args[1])
    else:
        report = run_self_test(args[0])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1
