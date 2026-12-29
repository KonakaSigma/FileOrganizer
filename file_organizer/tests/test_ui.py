"""界面层无头测试（offscreen 平台）。

运行：python -m unittest file_organizer.tests.test_ui -v
需先安装 PySide6。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from file_organizer.core import build_plan  # noqa: E402
from file_organizer.core.log_store import latest_undoable  # noqa: E402
from file_organizer.tests.make_samples import make_samples  # noqa: E402
from file_organizer.ui.main_window import MainWindow  # noqa: E402
from file_organizer.ui.preview_dialog import PreviewDialog  # noqa: E402
from file_organizer.ui.progress_dialog import ProgressDialog  # noqa: E402
from file_organizer.ui.style import APP_STYLE  # noqa: E402
from file_organizer.ui.undo_dialog import UndoDialog  # noqa: E402


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    app.setStyleSheet(APP_STYLE)
    return app


def _answer_modal(callback, retries: int = 50) -> None:
    """在模态对话框出现后执行 callback（测试驱动用）。"""

    def run() -> None:
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            if retries > 0:
                QTimer.singleShot(20, lambda: _answer_modal(callback, retries - 1))
            return
        callback(dialog)

    QTimer.singleShot(0, run)


def _column_texts(window: MainWindow, column: int) -> dict[str, str]:
    result = {}
    for row in range(window.table.rowCount()):
        name = window.table.item(row, 0).text()
        result[name] = window.table.item(row, column).text()
    return result


class UITestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_app()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fo_ui_")
        self.base = Path(self._tmp.name)
        self.root = self.base / "samples"
        self.log_dir = self.base / "logs"
        make_samples(self.root)
        self.messages: list[tuple[str, str, str]] = []
        self.window = MainWindow(log_dir=self.log_dir, project_root=PROJECT_ROOT)
        self.window._show_message = lambda kind, title, text: self.messages.append((kind, title, text))

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self._tmp.cleanup()


class MainWindowFlowTests(UITestBase):
    def test_initial_state(self) -> None:
        self.assertEqual(self.window.state, "S0")
        self.assertFalse(self.window.preview_btn.isEnabled())
        self.assertFalse(self.window.execute_btn.isEnabled())
        self.assertFalse(self.window.undo_btn.isEnabled())
        self.assertEqual(self.window.table.rowCount(), 0)

    def test_reject_program_source_directory(self) -> None:
        ok = self.window.select_directory(PROJECT_ROOT / "file_organizer")
        self.assertFalse(ok)
        self.assertEqual(self.window.state, "S6")
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertFalse(self.window.preview_btn.isEnabled())
        self.assertFalse(self.window.execute_btn.isEnabled())
        self.assertFalse(self.window.undo_btn.isEnabled())
        self.assertTrue(self.messages)
        self.assertEqual(self.messages[-1][1], "无法整理该目录")
        self.assertIn("程序源码所在目录", self.messages[-1][2])
        self.assertIn("无法启动", self.messages[-1][2])

    def test_load_rules_and_checkbox(self) -> None:
        self.assertTrue(self.window.select_directory(self.root))
        self.assertEqual(self.window.state, "S1")
        self.assertEqual(self.window.table.rowCount(), 8)
        self.assertTrue(self.window.preview_btn.isEnabled())
        self.assertFalse(self.window.execute_btn.isEnabled())

        # 默认不勾选：预置 jpg/ 存在 → 自动区分 jpg_1
        targets = _column_texts(self.window, 4)
        self.assertEqual(targets["photo_01.jpg"], "jpg_1")
        self.assertEqual(targets["README"], "无扩展名")
        self.assertEqual(targets["素材.con"], "_con")

        # 勾选并入：jpg/ 已存在且 photo_01.jpg 冲突 → 跳过
        self.window.merge_checkbox.setChecked(True)
        targets = _column_texts(self.window, 4)
        self.assertEqual(targets["photo_01.jpg"], "jpg（跳过）")
        self.assertEqual(targets["IMG_20250612.JPG"], "jpg")
        self.assertFalse(self.window.skip_label.isHidden())
        self.assertIn("跳过", self.window.skip_label.text())

        # 切换按日期
        self.window.radio_date.setChecked(True)
        targets = _column_texts(self.window, 4)
        self.assertEqual(targets["photo_01.jpg"], "2025-06")
        self.assertEqual(targets["README"], "2023-02")

    def test_preview_cancel_keeps_execute_disabled(self) -> None:
        self.window.select_directory(self.root)
        _answer_modal(lambda dlg: dlg.reject() if isinstance(dlg, PreviewDialog) else None)
        self.window._on_preview()
        self.assertEqual(self.window.state, "S1")
        self.assertFalse(self.window.preview_valid)
        self.assertFalse(self.window.execute_btn.isEnabled())

    def test_preview_execute_undo_full_flow(self) -> None:
        self.window.select_directory(self.root)
        _answer_modal(lambda dlg: dlg.confirm() if isinstance(dlg, PreviewDialog) else None)
        self.window._on_preview()
        self.assertEqual(self.window.state, "S2")
        self.assertTrue(self.window.preview_valid)
        self.assertTrue(self.window.execute_btn.isEnabled())

        def run_execute(dlg) -> None:
            self.assertIsInstance(dlg, ProgressDialog)
            dlg.start_execution()
            dlg.accept()

        _answer_modal(run_execute)
        self.window._on_execute()
        self.assertEqual(self.window.state, "S4")
        self.assertIsNotNone(latest_undoable(self.log_dir))
        self.assertTrue(self.window.undo_btn.isEnabled())
        self.assertFalse(self.window.execute_btn.isEnabled())
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertTrue((self.root / "jpg_1" / "photo_01.jpg").exists())
        self.assertTrue((self.root / "jpg" / "photo_01.jpg").exists())
        self.assertTrue(self.messages and self.messages[-1][1] == "整理完成")

        def run_undo(dlg) -> None:
            self.assertIsInstance(dlg, UndoDialog)
            dlg.confirm_undo()
            dlg.accept()

        _answer_modal(run_undo)
        self.window._on_undo()
        self.assertEqual(self.window.state, "S5")
        self.assertEqual(self.window.table.rowCount(), 8)
        self.assertTrue((self.root / "photo_01.jpg").exists())
        self.assertTrue((self.root / "jpg_1").is_dir())  # 撤销不删除文件夹
        self.assertFalse(self.window.undo_btn.isEnabled())
        self.assertFalse(self.window.execute_btn.isEnabled())
        self.assertIsNone(latest_undoable(self.log_dir))

    def test_merge_checkbox_flow(self) -> None:
        self.window.select_directory(self.root)
        self.window.merge_checkbox.setChecked(True)
        _answer_modal(lambda dlg: dlg.confirm() if isinstance(dlg, PreviewDialog) else None)
        self.window._on_preview()
        self.assertEqual(self.window.state, "S2")

        _answer_modal(lambda dlg: (dlg.start_execution(), dlg.accept()))
        self.window._on_execute()
        self.assertEqual(self.window.state, "S4")
        self.assertFalse((self.root / "jpg_1").exists())
        self.assertTrue((self.root / "jpg" / "IMG_20250612.JPG").exists())
        self.assertEqual((self.root / "jpg" / "photo_01.jpg").read_bytes(), b"EXISTING" * 16)
        self.assertEqual(self.window.table.rowCount(), 1)  # 冲突文件留在顶层

        _answer_modal(lambda dlg: (dlg.confirm_undo(), dlg.accept()))
        self.window._on_undo()
        self.assertEqual(self.window.table.rowCount(), 8)
        self.assertTrue((self.root / "photo_01.jpg").exists())


class DialogTests(UITestBase):
    def test_preview_dialog_structure(self) -> None:
        plan = build_plan(self.root, "type")
        dialog = PreviewDialog(plan)
        folders = [dialog.tree.topLevelItem(i).text(0) for i in range(dialog.tree.topLevelItemCount())]
        self.assertIn("jpg_1/", folders)
        self.assertIn("无扩展名/", folders)
        jpg_item = next(
            dialog.tree.topLevelItem(i)
            for i in range(dialog.tree.topLevelItemCount())
            if dialog.tree.topLevelItem(i).text(0) == "jpg_1/"
        )
        self.assertIn("自动区分为 jpg_1", jpg_item.text(4))
        self.assertEqual(jpg_item.childCount(), 2)
        self.assertFalse(dialog.confirmed)
        dialog.confirm()
        self.assertTrue(dialog.confirmed)

    def test_preview_dialog_marks_conflicts(self) -> None:
        plan = build_plan(self.root, "type", merge_existing=True)
        dialog = PreviewDialog(plan)
        texts = []
        for i in range(dialog.tree.topLevelItemCount()):
            folder = dialog.tree.topLevelItem(i)
            for j in range(folder.childCount()):
                texts.append(folder.child(j).text(0) + "|" + folder.child(j).text(4))
        self.assertTrue(any("photo_01.jpg（跳过）" in t and "跳过：" in t for t in texts))

    def test_progress_and_undo_dialog_content(self) -> None:
        plan = build_plan(self.root, "type")
        progress = ProgressDialog(plan, log_dir=self.log_dir, project_root=PROJECT_ROOT)
        self.assertEqual(progress.type_table.rowCount(), 7)  # _con/gz/jpg/mp4/pdf/txt/无扩展名
        self.assertEqual(progress.date_table.rowCount(), 5)
        self.assertTrue(progress.start_btn.isVisibleTo(progress))
        progress.close()

        progress.start_execution()
        self.assertIsNotNone(progress.result)
        self.assertEqual(len(progress.result.moved), 8)
        self.assertFalse(progress.start_btn.isVisibleTo(progress))
        self.assertTrue(progress.done_btn.isVisibleTo(progress))
        self.assertIn("请确认结果", progress.status_label.text())

        batch = latest_undoable(self.log_dir)
        assert batch is not None
        undo = UndoDialog(batch, log_dir=self.log_dir, project_root=PROJECT_ROOT)
        self.assertEqual(undo.table.rowCount(), 8)
        self.assertTrue(undo.confirm_btn.isVisibleTo(undo))
        undo.confirm_undo()
        self.assertIsNotNone(undo.result)
        self.assertEqual(len(undo.result.restored), 8)
        self.assertTrue(undo.done_btn.isVisibleTo(undo))
        self.assertIn("恢复完成", undo.status_label.text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
