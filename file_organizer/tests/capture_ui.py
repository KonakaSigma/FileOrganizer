"""在 offscreen 模式下渲染界面截图，用于版式与中文字体检查。

用法：QT_QPA_PLATFORM=offscreen python file_organizer/tests/capture_ui.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from file_organizer.core import build_plan  # noqa: E402
from file_organizer.core.log_store import latest_undoable  # noqa: E402
from file_organizer.tests.make_samples import make_samples  # noqa: E402
from file_organizer.ui.main_window import MainWindow  # noqa: E402
from file_organizer.ui.preview_dialog import PreviewDialog  # noqa: E402
from file_organizer.ui.progress_dialog import ProgressDialog  # noqa: E402
from file_organizer.ui.style import APP_STYLE  # noqa: E402
from file_organizer.ui.undo_dialog import UndoDialog  # noqa: E402


def _shot(widget, path: Path) -> None:
    widget.show()
    QApplication.processEvents()
    widget.grab().save(str(path))
    widget.close()


def main() -> None:
    out_dir = PROJECT_ROOT / "output" / "ui_shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(APP_STYLE)

    tmp = Path(tempfile.mkdtemp(prefix="fo_shots_"))
    try:
        root = make_samples(tmp / "samples")
        log_dir = tmp / "logs"

        # 主窗口：已加载（未勾选并入）
        win = MainWindow(log_dir=log_dir, project_root=PROJECT_ROOT)
        win._show_message = lambda *args, **kwargs: None
        win.select_directory(root)
        _shot(win, out_dir / "01_main_loaded.png")

        # 主窗口：勾选并入后的冲突跳过
        win.merge_checkbox.setChecked(True)
        _shot(win, out_dir / "02_main_merge_skip.png")

        # 预览弹窗（按类型，不并入）
        win.merge_checkbox.setChecked(False)
        plan = build_plan(root, "type")
        preview = PreviewDialog(plan)
        _shot(preview, out_dir / "03_preview_dialog.png")

        # 执行弹窗：开始前
        progress = ProgressDialog(plan, log_dir=log_dir, project_root=PROJECT_ROOT)
        _shot(progress, out_dir / "04_progress_before.png")

        # 执行完成
        progress2 = ProgressDialog(plan, log_dir=log_dir, project_root=PROJECT_ROOT)
        progress2.start_execution()
        _shot(progress2, out_dir / "05_progress_done.png")

        # 撤销弹窗
        batch = latest_undoable(log_dir)
        assert batch is not None
        undo = UndoDialog(batch, log_dir=log_dir, project_root=PROJECT_ROOT)
        _shot(undo, out_dir / "06_undo_confirm.png")

        undo2 = UndoDialog(batch, log_dir=log_dir, project_root=PROJECT_ROOT)
        undo2.confirm_undo()
        _shot(undo2, out_dir / "07_undo_done.png")

        # 主窗口：目录被拒绝
        win.close()
        win2 = MainWindow(log_dir=log_dir, project_root=PROJECT_ROOT)
        win2._show_message = lambda *args, **kwargs: None
        win2.select_directory(PROJECT_ROOT / "file_organizer")
        _shot(win2, out_dir / "08_main_rejected.png")
        win2.close()

        print(f"screenshots saved to {out_dir}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
