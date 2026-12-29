"""核心层单元测试与端到端验证。

运行：python -m unittest discover -s file_organizer/tests -v
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from file_organizer.core import (  # noqa: E402
    ExecutionError,
    ForbiddenDirectoryError,
    NoUndoableBatchError,
    PlanStaleError,
    assert_allowed_directory,
    base_folder_name,
    build_plan,
    created_month,
    execute_plan,
    forbidden_reasons,
    latest_undoable,
    plan_stats,
    plan_summary,
    resolve_target_dir,
    safe_folder,
    undo_batch,
)
from file_organizer.core.log_store import (  # noqa: E402
    list_batches,
    load_batch,
    make_batch_id,
    prune_batches,
    save_batch,
)
from file_organizer.core.rules import UnknownRuleError  # noqa: E402
from file_organizer.tests.make_samples import make_samples  # noqa: E402


class CoreTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fo_test_")
        self.base = Path(self._tmp.name)
        self.root = self.base / "samples"
        self.log_dir = self.base / "logs"
        make_samples(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def snapshot_files(self, folder: Path) -> list[tuple[str, str]]:
        """文件名 + 内容哈希的多重集合，与所在文件夹无关。"""
        return sorted(
            (p.name, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in folder.rglob("*")
            if p.is_file()
        )

    def assert_only_moves(self, before: list[tuple[str, str]], after: list[tuple[str, str]]) -> None:
        """校验名称与内容集合完全不变（不改名、不改内容、不删除、不新增）。"""
        self.assertEqual(before, after)


class RuleTests(CoreTestBase):
    def test_safe_folder_and_naming(self) -> None:
        self.assertEqual(safe_folder("CON"), "_CON")
        self.assertEqual(safe_folder("lpt9 "), "_lpt9")
        self.assertEqual(safe_folder(""), "其他")
        self.assertEqual(base_folder_name(Path("A.JPG"), "type", 0), "jpg")
        self.assertEqual(base_folder_name(Path("archive.tar.gz"), "type", 0), "gz")
        self.assertEqual(base_folder_name(Path("README"), "type", 0), "无扩展名")
        self.assertEqual(base_folder_name(Path("a.con"), "type", 0), "_con")
        self.assertEqual(base_folder_name(Path("a.jpg"), "date", 1750000000.0), created_month(1750000000.0))
        self.assertEqual(base_folder_name(Path("a.jpg"), "date", 0.0), "未知日期")
        with self.assertRaises(UnknownRuleError):
            base_folder_name(Path("a.jpg"), "invalid", 0.0)

    def test_resolve_target_dir_merge_and_distinguish(self) -> None:
        self.assertEqual(
            resolve_target_dir(self.root, "jpg", True),
            ("jpg", "并入已存在的同名文件夹"),
        )
        distinguish, note = resolve_target_dir(self.root, "jpg", False)
        self.assertEqual(distinguish, "jpg_1")
        self.assertIn("同名文件夹", note)
        # jpg_1 / jpg_2 均已占用时取 _3
        (self.root / "jpg_1").mkdir()
        (self.root / "jpg_2").mkdir()
        self.assertEqual(resolve_target_dir(self.root, "jpg", False)[0], "jpg_3")
        # 同名文件夹且勾选并入时仍返回原目录名
        self.assertEqual(resolve_target_dir(self.root, "jpg", True)[0], "jpg")


class GuardTests(CoreTestBase):
    def test_forbidden_directories(self) -> None:
        exe_dir = Path(sys.executable).resolve().parent
        project_root = Path(__file__).resolve().parents[1]
        self.assertIn("程序可执行文件所在目录", forbidden_reasons(exe_dir))
        self.assertIn("程序源码所在目录", forbidden_reasons(project_root))
        drive_root = Path(self.root.anchor)
        self.assertIn("盘符根目录", forbidden_reasons(drive_root))
        with self.assertRaises(ForbiddenDirectoryError):
            assert_allowed_directory(exe_dir)
        with self.assertRaises(ForbiddenDirectoryError):
            build_plan(project_root, "type")
        self.assertEqual(forbidden_reasons(self.root), [])


class PlannerTests(CoreTestBase):
    def test_plan_by_type_and_stats(self) -> None:
        plan = build_plan(self.root, "type")
        summary = plan_summary(plan)
        stats = plan_stats(plan)
        self.assertEqual(summary["total_files"], 8)
        self.assertEqual(summary["skip_count"], 0)
        self.assertEqual(summary["move_count"], 8)
        self.assertEqual(summary["new_folder_count"], 7)  # jpg_1 等新建，jpg 复用
        self.assertEqual(sum(stats["by_type"].values()), 8)
        self.assertEqual(sum(stats["by_date"].values()), 8)
        targets = {e.target_dir for e in plan.entries}
        self.assertIn("jpg_1", targets)
        self.assertIn("_con", targets)
        self.assertIn("无扩展名", targets)
        self.assertIn("gz", targets)

        merged = build_plan(self.root, "type", merge_existing=True)
        self.assertEqual(plan_summary(merged)["skip_count"], 1)  # jpg/photo_01.jpg 冲突
        skip = [e for e in merged.entries if e.status == "skip"][0]
        self.assertEqual(skip.item.name, "photo_01.jpg")
        self.assertIn("已存在同名文件", skip.reason)

    def test_plan_by_date(self) -> None:
        plan = build_plan(self.root, "date")
        stats = plan_stats(plan)
        self.assertEqual(stats["by_date"]["2025-06"], 3)
        self.assertEqual(stats["by_date"]["2025-07"], 2)
        self.assertEqual(stats["by_date"]["未知日期"], 1)
        self.assertIn("2023-02", {e.target_dir for e in plan.entries})

    def test_plan_distinguish_vs_merge(self) -> None:
        plan_no_merge = build_plan(self.root, "type", merge_existing=False)
        jpg_entries = [e for e in plan_no_merge.entries if e.base_dir == "jpg"]
        self.assertTrue(all(e.target_dir == "jpg_1" for e in jpg_entries))
        self.assertIn("自动区分为 jpg_1", plan_no_merge.folder_notes["jpg_1"])

        plan_merge = build_plan(self.root, "type", merge_existing=True)
        jpg_entries = [e for e in plan_merge.entries if e.base_dir == "jpg"]
        self.assertTrue(all(e.target_dir == "jpg" for e in jpg_entries))
        self.assertEqual([e.status for e in jpg_entries], ["move", "skip"])


class ExecutionAndUndoTests(CoreTestBase):
    def test_execute_and_undo_full_flow_with_conflict(self) -> None:
        """默认不并入时自动区分命名；另测并入模式下的冲突跳过与撤销。"""
        before = self.snapshot_files(self.root)

        # 并入模式：jpg/photo_01.jpg 已存在 → 跳过，其余 7 个移动
        plan = build_plan(self.root, "type", merge_existing=True)
        result = execute_plan(plan, log_dir=self.log_dir)
        self.assertEqual(len(result.moved), 7)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(load_batch(result.batch_id, self.log_dir)["status"], "success")

        after_exec = self.snapshot_files(self.root)
        self.assert_only_moves(before, after_exec)
        self.assertTrue((self.root / "jpg" / "photo_01.jpg").exists())
        self.assertEqual((self.root / "jpg" / "photo_01.jpg").read_bytes(), b"EXISTING" * 16)
        self.assertTrue((self.root / "jpg" / "IMG_20250612.JPG").exists())
        self.assertFalse((self.root / "jpg_1").exists())

        undo = undo_batch(log_dir=self.log_dir)
        self.assertEqual(undo.batch_id, result.batch_id)
        self.assertEqual(len(undo.restored), 7)
        self.assertEqual(undo.skipped, [])
        self.assert_only_moves(before, self.snapshot_files(self.root))
        self.assertTrue((self.root / "photo_01.jpg").exists())
        self.assertEqual(load_batch(result.batch_id, self.log_dir)["status"], "undone")
        with self.assertRaises(NoUndoableBatchError):
            undo_batch(log_dir=self.log_dir)

    def test_distinguish_mode_execute_and_undo(self) -> None:
        """不勾选并入时新建 jpg_1，且原有 jpg/ 内容零改动。"""
        before = self.snapshot_files(self.root)
        existing_bytes = (self.root / "jpg" / "photo_01.jpg").read_bytes()
        plan = build_plan(self.root, "type", merge_existing=False)
        result = execute_plan(plan, log_dir=self.log_dir)
        self.assertEqual(len(result.moved), 8)
        self.assertEqual(len(result.skipped), 0)
        self.assertTrue((self.root / "jpg_1" / "photo_01.jpg").exists())
        self.assertEqual((self.root / "jpg" / "photo_01.jpg").read_bytes(), existing_bytes)
        self.assert_only_moves(before, self.snapshot_files(self.root))
        undo = undo_batch(log_dir=self.log_dir)
        self.assertEqual(len(undo.restored), 8)
        self.assert_only_moves(before, self.snapshot_files(self.root))
        self.assertTrue((self.root / "jpg_1").is_dir())  # 撤销不删除任何文件夹

    def test_date_rule_execute_and_undo(self) -> None:
        before = self.snapshot_files(self.root)
        plan = build_plan(self.root, "date")
        result = execute_plan(plan, log_dir=self.log_dir)
        self.assertTrue((self.root / "2025-06" / "photo_01.jpg").exists())
        self.assertTrue((self.root / "未知日期" / "notes.txt").exists())
        self.assert_only_moves(before, self.snapshot_files(self.root))
        undo = undo_batch(log_dir=self.log_dir)
        self.assertEqual(len(undo.restored), len(result.moved))
        self.assert_only_moves(before, self.snapshot_files(self.root))

    def test_undo_conflict_does_not_overwrite(self) -> None:
        before = self.snapshot_files(self.root)
        plan = build_plan(self.root, "type", merge_existing=True)
        execute_plan(plan, log_dir=self.log_dir)
        # 用户在原位置新建了与被移动文件同名的文件
        (self.root / "IMG_20250612.JPG").write_bytes(b"NEW-FILE")
        undo = undo_batch(log_dir=self.log_dir)
        self.assertEqual(len(undo.restored), 6)
        self.assertEqual(len(undo.skipped), 1)
        self.assertEqual((self.root / "IMG_20250612.JPG").read_bytes(), b"NEW-FILE")
        self.assertIn("原位置已存在同名文件", undo.skipped[0]["reason"])

    def test_hidden_file_does_not_invalidate_plan(self) -> None:
        (self.root / ".hidden_tmp").write_bytes(b"skip")
        before = self.snapshot_files(self.root)
        plan = build_plan(self.root, "type")
        result = execute_plan(plan, log_dir=self.log_dir)
        self.assertEqual(len(result.moved), 8)
        self.assertTrue((self.root / ".hidden_tmp").exists())
        self.assert_only_moves(before, self.snapshot_files(self.root))

    def test_stale_plan_rejected(self) -> None:
        plan = build_plan(self.root, "type")
        (self.root / "new_file.txt").write_bytes(b"late")
        with self.assertRaises(PlanStaleError):
            execute_plan(plan, log_dir=self.log_dir)

    def test_cancel_triggers_rollback(self) -> None:
        before = self.snapshot_files(self.root)
        plan = build_plan(self.root, "type")
        event = threading.Event()
        event.set()
        with self.assertRaises(ExecutionError) as ctx:
            execute_plan(plan, log_dir=self.log_dir, cancel_event=event)
        self.assertTrue(ctx.exception.rolled_back)
        self.assert_only_moves(before, self.snapshot_files(self.root))
        self.assertIsNone(latest_undoable(self.log_dir))


class LogStoreTests(CoreTestBase):
    def test_save_load_latest_mark_undone_prune(self) -> None:
        bid = make_batch_id()
        log = {
            "batch_id": bid,
            "root": str(self.root),
            "rule": "type",
            "started_at": "2020-01-01T00:00:00",
            "finished_at": "2020-01-01T00:00:01",
            "status": "success",
            "records": [],
            "skipped": [],
        }
        save_batch(log, self.log_dir)
        self.assertEqual(latest_undoable(self.log_dir)["batch_id"], bid)
        log["status"] = "undone"
        save_batch(log, self.log_dir)
        self.assertIsNone(latest_undoable(self.log_dir))
        self.assertEqual(len(list_batches(self.log_dir)), 1)
        removed = prune_batches(keep=10, max_age_days=30, log_dir=self.log_dir)
        self.assertIn(bid, removed)
        self.assertEqual(list_batches(self.log_dir), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
