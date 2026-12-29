"""V1.2.0 界面交互补充测试（Qt offscreen，不触碰真实用户目录）。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from file_organizer.core import ExecutionError, build_plan, execute_plan  # noqa: E402
from file_organizer.core.log_store import latest_undoable, save_batch  # noqa: E402
from file_organizer.tests.test_ui import _answer_modal, _ensure_app  # noqa: E402
from file_organizer.ui.main_window import MainWindow  # noqa: E402
from file_organizer.ui.preview_dialog import PreviewDialog  # noqa: E402
from file_organizer.ui.progress_dialog import ProgressDialog  # noqa: E402
from file_organizer.ui.recovery_dialog import RecoveryDialog  # noqa: E402
from file_organizer.ui.undo_dialog import UndoDialog  # noqa: E402


class UIV12Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_app()
        QApplication.setQuitOnLastWindowClosed(False)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fo_ui12_")
        self.base = Path(self._tmp.name)
        self.root = self.base / "samples"
        self.root.mkdir()
        self.log_dir = self.base / "logs"
        self.windows: list[MainWindow] = []

    def tearDown(self) -> None:
        for w in self.windows:
            w.close()
            w.deleteLater()
        self.app.processEvents()
        self._tmp.cleanup()

    def make_window(self) -> MainWindow:
        w = MainWindow(log_dir=self.log_dir, project_root=PROJECT_ROOT)
        w._show_message = lambda *args: None
        self.windows.append(w)
        return w


class PreviewFilterTests(UIV12Base):
    def test_filter_expand_and_collapse(self) -> None:
        (self.root / "a.jpg").write_bytes(b"A")
        (self.root / "b.pdf").write_bytes(b"B")
        dialog = PreviewDialog(build_plan(self.root, "type"))
        self.assertEqual(dialog.tree.topLevelItemCount(), 2)

        dialog.filter_edit.setText("JPG")
        visible = [
            dialog.tree.topLevelItem(i).text(0)
            for i in range(dialog.tree.topLevelItemCount())
            if not dialog.tree.topLevelItem(i).isHidden()
        ]
        self.assertEqual(visible, ["jpg/"])

        dialog.filter_edit.setText("不存在目录")
        hidden_count = sum(
            dialog.tree.topLevelItem(i).isHidden() for i in range(dialog.tree.topLevelItemCount())
        )
        self.assertEqual(hidden_count, 2)

        dialog.filter_edit.clear()
        dialog.collapse_btn.click()
        self.assertTrue(all(not dialog.tree.topLevelItem(i).isExpanded() for i in range(dialog.tree.topLevelItemCount())))
        dialog.expand_btn.click()
        self.assertTrue(all(dialog.tree.topLevelItem(i).isExpanded() for i in range(dialog.tree.topLevelItemCount())))
        dialog.close()

    def test_confirm_disabled_when_all_files_conflict(self) -> None:
        (self.root / "a.jpg").write_bytes(b"A")
        (self.root / "jpg").mkdir()
        (self.root / "jpg" / "a.jpg").write_bytes(b"OLD")
        plan = build_plan(self.root, "type", merge_existing=True)
        dialog = PreviewDialog(plan)
        self.assertFalse(dialog.confirm_btn.isEnabled())
        dialog.close()

        window = self.make_window()
        window.select_directory(self.root)
        window.merge_checkbox.setChecked(True)
        window.plan = build_plan(self.root, "type", merge_existing=True)
        window.preview_valid = True
        window._apply_state("S2")
        self.assertFalse(window.execute_btn.isEnabled())


class ProgressSafetyTests(UIV12Base):
    def test_reject_and_close_event_during_run_only_request_cancel(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        dialog = ProgressDialog(build_plan(self.root, "type"), log_dir=self.log_dir)
        dialog._started = True  # 模拟已进入执行但未结束状态
        with mock.patch.object(dialog, "done") as done_spy:
            dialog.reject()
            done_spy.assert_not_called()
        self.assertTrue(dialog._cancel_event.is_set())

        dialog._cancel_event.clear()
        event = QCloseEvent()
        dialog.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertTrue(dialog._cancel_event.is_set())
        dialog._started = False
        dialog.close()

    def test_unexpected_oserror_is_shown_in_dialog(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        dialog = ProgressDialog(build_plan(self.root, "type"), log_dir=self.log_dir)
        with mock.patch("file_organizer.ui.progress_dialog.execute_plan", side_effect=OSError(28, "磁盘空间不足")):
            dialog.start_execution()
        self.assertIsNotNone(dialog.error)
        self.assertIn("磁盘空间不足", dialog.status_label.text())
        self.assertTrue(dialog.done_btn.isVisibleTo(dialog))
        dialog.close()

    def test_partial_rollback_message_is_honest(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        dialog = ProgressDialog(build_plan(self.root, "type"), log_dir=self.log_dir)
        exc = ExecutionError("整理失败：模拟错误，仍有 1 个文件未回到原位置", rolled_back=False, batch_id="b1")
        with mock.patch("file_organizer.ui.progress_dialog.execute_plan", side_effect=exc):
            dialog.start_execution()
        self.assertIn("仍有 1 个文件未回到原位置", dialog.status_label.text())
        self.assertNotIn("已全部回滚", dialog.status_label.text())
        dialog.close()


class ScopedUndoAndRecoveryTests(UIV12Base):
    def test_undo_scoped_to_selected_directory_and_shows_root(self) -> None:
        root_a = self.root
        root_b = self.base / "dir_b"
        root_b.mkdir()
        (root_a / "a.txt").write_bytes(b"A")
        (root_b / "b.txt").write_bytes(b"B")
        execute_plan(build_plan(root_a, "type"), log_dir=self.log_dir)

        window = self.make_window()
        window.select_directory(root_b)
        self.assertFalse(window.undo_btn.isEnabled())
        self.assertIn("当前目录暂无可撤销批次", window.status_label.text())

        window.select_directory(root_a)
        self.assertTrue(window.undo_btn.isEnabled())
        self.assertIn("上次整理：20", window.status_label.text())
        self.assertIn("1.2.0", window.windowTitle())

        batch = latest_undoable(self.log_dir, root=root_a)
        undo_dialog = UndoDialog(batch, log_dir=self.log_dir)
        self.assertIn(str(root_a), undo_dialog.info_label.text())

        def run_undo(dlg):
            dlg.confirm_undo()
            dlg.accept()

        _answer_modal(run_undo)
        window._on_undo()
        self.assertTrue((root_a / "a.txt").exists())
        self.assertTrue((root_b / "txt").exists() is False and (root_b / "b.txt").exists())

    def test_recovery_banner_dialog_restore_and_adopt(self) -> None:
        # 构造两个不同根目录的中断批次：一个恢复，一个保留现状
        root2 = self.base / "samples2"
        root2.mkdir()
        for idx, folder in enumerate((self.root, root2), 1):
            src = folder / f"f{idx}.txt"
            src.write_bytes(b"DATA")
            (folder / "txt").mkdir()
            dest = folder / "txt" / src.name
            os.rename(src, dest)
            save_batch(
                {
                    "batch_id": f"running-{idx}",
                    "root": str(folder),
                    "rule": "type",
                    "started_at": f"2026-12-28T10:00:0{idx}",
                    "finished_at": "",
                    "status": "running",
                    "records": [
                        {"name": src.name, "src": str(src), "dest": str(dest), "size": 4, "created_at": 1.0}
                    ],
                    "skipped": [],
                },
                self.log_dir,
            )

        window = self.make_window()
        self.assertFalse(window.recovery_banner.isHidden())
        self.assertIn("2 个未完成", window.recovery_label.text())

        dialog = RecoveryDialog(log_dir=self.log_dir, project_root=PROJECT_ROOT)
        dialog.table.selectRow(0)
        dialog.restore_selected()
        dialog.adopt_selected()  # 此时选中行已自动顺延到剩余的另一批
        self.assertEqual(dialog.table.rowCount(), 0)
        dialog.close()

        window._refresh_recovery_banner()
        self.assertTrue(window.recovery_banner.isHidden())
        self.assertTrue((self.root / "f1.txt").exists() or (self.root / "txt" / "f1.txt").exists())
        self.assertIsNotNone(latest_undoable(self.log_dir))

    def test_corrupt_log_notice_in_status_bar(self) -> None:
        self.log_dir.mkdir(parents=True)
        (self.log_dir / "batch_broken.json").write_text("broken{", encoding="utf-8")
        window = self.make_window()
        self.assertIn("损坏日志已忽略", window.status_label.text())

    def test_gui_self_test_runner(self) -> None:
        from file_organizer.self_test import run_gui_self_test

        report = run_gui_self_test(self.base / "gui_selftest")
        self.assertTrue(report["ok"], report)
        self.assertTrue(all(report["checks"].values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
