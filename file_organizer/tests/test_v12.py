"""V1.2.0 安全、崩溃恢复、并发、故障注入与性能专项测试（全部使用临时目录）。"""

from __future__ import annotations

import dataclasses
import errno
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from file_organizer.core import (  # noqa: E402
    ExecutionError,
    ForbiddenDirectoryError,
    NoUndoableBatchError,
    PlanStaleError,
    adopt_interrupted_batch,
    build_plan,
    execute_plan,
    find_interrupted_batches,
    forbidden_reasons,
    latest_undoable,
    list_corrupt_logs,
    recover_interrupted_batch,
    undo_batch,
)
from file_organizer.core.locking import DirectoryLockedError, operation_lock  # noqa: E402
from file_organizer.core.log_store import load_batch, save_batch  # noqa: E402
from file_organizer.core.planner import plan_summary  # noqa: E402
from file_organizer.core.rules import top_level_kinds  # noqa: E402
import file_organizer as package_module  # noqa: E402


def multiset(root: Path) -> list[tuple[str, str]]:
    return sorted(
        (p.name, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in root.rglob("*")
        if p.is_file()
    )


def write_running_batch(log_dir: Path, root: Path, pairs: list[tuple[Path, Path]], bid: str) -> dict:
    log = {
        "batch_id": bid,
        "root": str(root),
        "rule": "type",
        "started_at": "2026-12-28T10:00:00",
        "finished_at": "",
        "status": "running",
        "records": [
            {
                "name": src.name,
                "src": str(src),
                "dest": str(dest),
                "size": dest.stat().st_size if dest.exists() else 0,
                "created_at": 1700000000.0,
            }
            for src, dest in pairs
        ],
        "skipped": [],
    }
    save_batch(log, log_dir)
    return log


class V12Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="fo_v12_")
        self.base = Path(self._tmp.name)
        self.root = self.base / "samples"
        self.root.mkdir()
        self.log_dir = self.base / "logs"

    def tearDown(self) -> None:
        self._tmp.cleanup()


class CaseFoldAndCollisionTests(V12Base):
    def test_casefold_non_merge_creates_suffixed_dir(self) -> None:
        (self.root / "JPG").mkdir()
        (self.root / "JPG" / "keep.jpg").write_bytes(b"KEEP")
        (self.root / "a.jpg").write_bytes(b"A")
        (self.root / "b.JPG").write_bytes(b"B")
        plan = build_plan(self.root, "type", merge_existing=False)
        jpg_entries = [e for e in plan.entries if e.base_dir == "jpg"]
        self.assertTrue(jpg_entries)
        self.assertEqual({e.target_dir for e in jpg_entries}, {"jpg_1"})
        result = execute_plan(plan, log_dir=self.log_dir)
        self.assertEqual(len(result.moved), 2)
        self.assertTrue((self.root / "jpg_1" / "a.jpg").exists())
        self.assertEqual((self.root / "JPG" / "keep.jpg").read_bytes(), b"KEEP")
        self.assertFalse((self.root / "JPG" / "a.jpg").exists())
        undo = undo_batch(root=self.root, log_dir=self.log_dir)
        self.assertEqual(len(undo.restored), 2)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.is_file()), ["a.jpg", "b.JPG"])

    def test_casefold_merge_reuses_actual_existing_dir(self) -> None:
        (self.root / "JPG").mkdir()
        (self.root / "a.jpg").write_bytes(b"A")
        plan = build_plan(self.root, "type", merge_existing=True)
        self.assertEqual(plan.entries[0].target_dir, "JPG")
        summary = plan_summary(plan)
        self.assertEqual(summary["new_folder_count"], 0)
        self.assertEqual(summary["merge_folder_count"], 1)
        execute_plan(plan, log_dir=self.log_dir)
        jpg_dirs = [p.name for p in self.root.iterdir() if p.is_dir() and p.name.lower() == "jpg"]
        self.assertEqual(jpg_dirs, ["JPG"])
        self.assertTrue((self.root / "JPG" / "a.jpg").exists())

    def test_allocated_targets_do_not_collide_across_categories(self) -> None:
        (self.root / "JPG").mkdir()
        (self.root / "photo.jpg").write_bytes(b"P")
        (self.root / "data.jpg_1").write_bytes(b"D")
        plan = build_plan(self.root, "type", merge_existing=False)
        by_base = {e.base_dir: e.target_dir for e in plan.entries}
        self.assertEqual(set(by_base), {"jpg", "jpg_1"})
        self.assertNotEqual(by_base["jpg"].casefold(), by_base["jpg_1"].casefold())
        execute_plan(plan, log_dir=self.log_dir)
        self.assertTrue((self.root / by_base["jpg"] / "photo.jpg").exists())
        self.assertTrue((self.root / by_base["jpg_1"] / "data.jpg_1").exists())
        undo_batch(root=self.root, log_dir=self.log_dir)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.is_file()), ["data.jpg_1", "photo.jpg"])

    def test_casefold_existing_file_also_blocks_suffix_candidate(self) -> None:
        (self.root / "JPG").mkdir()
        (self.root / "jpg_1").write_bytes(b"FILE-NOT-DIR")
        (self.root / "a.jpg").write_bytes(b"A")
        plan = build_plan(self.root, "type", merge_existing=False)
        jpg_target = next(e.target_dir for e in plan.entries if e.item.name == "a.jpg")
        self.assertEqual(jpg_target, "jpg_2")
        result = execute_plan(plan, log_dir=self.log_dir)
        moved_by_name = {rec["name"]: Path(rec["dest"]) for rec in result.moved}
        self.assertEqual(moved_by_name["a.jpg"].parent.name, "jpg_2")
        # 名为 jpg_1 的普通顶层文件也按后缀规则被整理，且字节内容不被覆盖或修改。
        self.assertEqual(moved_by_name["jpg_1"].read_bytes(), b"FILE-NOT-DIR")

    def test_directory_symlink_never_used_for_merge(self) -> None:
        import subprocess

        outside = self.base / "outside"
        outside.mkdir()
        (outside / "sentinel.txt").write_bytes(b"S")
        link = self.root / "jpg"
        is_junction = False
        try:
            try:
                os.symlink(str(outside), str(link), target_is_directory=True)
            except OSError:
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                    capture_output=True,
                )
                if proc.returncode != 0:
                    detail = (proc.stderr or proc.stdout).decode("gbk", errors="replace")
                    self.skipTest(f"当前环境无法创建目录链接或 Junction：{detail}")
                is_junction = True
            kinds = top_level_kinds(self.root)
            self.assertEqual(kinds["jpg"], "other")
            (self.root / "a.jpg").write_bytes(b"A")
            plan = build_plan(self.root, "type", merge_existing=True)
            self.assertEqual(plan.entries[0].target_dir, "jpg_1")
            execute_plan(plan, log_dir=self.log_dir)
            self.assertTrue((self.root / "jpg_1" / "a.jpg").exists())
            self.assertFalse((outside / "a.jpg").exists())
        finally:
            if link.is_symlink():
                os.unlink(link)
            elif is_junction and os.path.lexists(link):
                os.rmdir(link)


class GuardAndTamperTests(V12Base):
    def test_system_subdirectory_and_source_package_subdirectory_rejected(self) -> None:
        fake_win = self.base / "FakeWin"
        system32 = fake_win / "System32"
        system32.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"WINDIR": str(fake_win)}):
            self.assertTrue(forbidden_reasons(system32))
            with self.assertRaises(ForbiddenDirectoryError):
                build_plan(system32, "type")
        package_dir = Path(package_module.__file__).resolve().parent
        self.assertTrue(forbidden_reasons(package_dir / "core"))
        self.assertEqual(forbidden_reasons(self.root), [])

    def test_undo_rejects_records_outside_root(self) -> None:
        (self.root / "real.txt").write_bytes(b"REAL")
        outside_src = self.base / "outside_secret.txt"
        outside_dest = self.base / "stolen_copy.txt"
        outside_src.write_bytes(b"SECRET")

        plan = build_plan(self.root, "type")
        result = execute_plan(plan, log_dir=self.log_dir)
        log = load_batch(result.batch_id, self.log_dir)
        log["records"].append(
            {
                "name": "outside_secret.txt",
                "src": str(outside_src),
                "dest": str(outside_dest),
            }
        )
        save_batch(log, self.log_dir)
        undo = undo_batch(result.batch_id, log_dir=self.log_dir)
        self.assertIn("real.txt", undo.restored)
        self.assertNotIn("outside_secret.txt", undo.restored)
        self.assertEqual(outside_src.read_bytes(), b"SECRET")
        self.assertFalse(outside_dest.exists())
        self.assertTrue(any("不在原整理目录" in s["reason"] for s in undo.skipped))

    def test_undo_rejects_nested_deeper_dest(self) -> None:
        nested = self.root / "txt" / "deep" / "a.txt"
        nested.parent.mkdir(parents=True)
        nested.write_bytes(b"A")
        save_batch(
            {
                "batch_id": "bad-nested",
                "root": str(self.root),
                "rule": "type",
                "started_at": "2026-01-01T00:00:00",
                "finished_at": "2026-01-01T00:00:01",
                "status": "success",
                "records": [{"name": "a.txt", "src": str(self.root / "a.txt"), "dest": str(nested)}],
                "skipped": [],
            },
            self.log_dir,
        )
        undo = undo_batch("bad-nested", log_dir=self.log_dir)
        self.assertEqual(undo.restored, [])
        self.assertTrue(nested.exists())

    def test_forged_plan_target_traversal_rejected(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        plan = build_plan(self.root, "type")
        outside_dir = self.base / "escaped"
        entry = dataclasses.replace(
            plan.entries[0], target_dir="../escaped", dest=outside_dir / "a.txt"
        )
        forged = dataclasses.replace(plan, entries=[entry])
        with self.assertRaises(PlanStaleError):
            execute_plan(forged, log_dir=self.log_dir)
        self.assertFalse(outside_dir.exists())
        self.assertTrue((self.root / "a.txt").exists())


class PartialAndScopedUndoTests(V12Base):
    def test_partial_undo_retryable_after_conflict_cleared(self) -> None:
        (self.root / "a.jpg").write_bytes(b"A")
        (self.root / "b.txt").write_bytes(b"B")
        before = multiset(self.root)
        execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        (self.root / "a.jpg").write_bytes(b"CONFLICT")

        u1 = undo_batch(root=self.root, log_dir=self.log_dir)
        self.assertEqual(u1.restored, ["b.txt"])
        self.assertEqual(u1.unresolved, 1)
        self.assertEqual(u1.status, "partial_undone")
        self.assertIsNotNone(latest_undoable(self.log_dir, root=self.root))
        self.assertTrue((self.root / "a.jpg").read_bytes() == b"CONFLICT")

        (self.root / "a.jpg").unlink()  # 仅删除测试自己创建的冲突占位文件
        u2 = undo_batch(root=self.root, log_dir=self.log_dir)
        self.assertEqual(u2.restored, ["a.jpg"])
        self.assertEqual(u2.unresolved, 0)
        self.assertEqual(u2.status, "undone")
        self.assertIsNone(latest_undoable(self.log_dir, root=self.root))
        with self.assertRaises(NoUndoableBatchError):
            undo_batch(root=self.root, log_dir=self.log_dir)
        self.assertEqual(multiset(self.root), before)

    def test_undo_scoped_by_directory(self) -> None:
        root_b = self.base / "dir_b"
        root_b.mkdir()
        (self.root / "a.txt").write_bytes(b"A")
        (root_b / "b.txt").write_bytes(b"B")
        ra = execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        rb = execute_plan(build_plan(root_b, "type"), log_dir=self.log_dir)
        self.assertEqual(latest_undoable(self.log_dir, root=self.root)["batch_id"], ra.batch_id)
        self.assertEqual(latest_undoable(self.log_dir, root=root_b)["batch_id"], rb.batch_id)
        u = undo_batch(root=root_b, log_dir=self.log_dir)
        self.assertEqual(u.batch_id, rb.batch_id)
        self.assertTrue((self.root / "txt" / "a.txt").exists())
        self.assertTrue((root_b / "b.txt").exists())


class CrashRecoveryTests(V12Base):
    def test_hard_interrupt_leaves_running_log_and_recovers(self) -> None:
        for name in ("1.txt", "2.txt", "3.txt"):
            (self.root / name).write_bytes(name.encode())
        before = multiset(self.root)
        plan = build_plan(self.root, "type")
        real_rename = os.rename
        forward_calls = 0

        def fake_rename(src, dst):
            nonlocal forward_calls
            src_p, dst_p = Path(src), Path(dst)
            if src_p.parent == self.root and dst_p.parent != self.root:
                forward_calls += 1
                if forward_calls == 2:
                    raise KeyboardInterrupt("simulated power/process loss")
            return real_rename(src, dst)

        with mock.patch("file_organizer.core.executor.os.rename", side_effect=fake_rename):
            with self.assertRaises(KeyboardInterrupt):
                execute_plan(plan, log_dir=self.log_dir)

        interrupted = find_interrupted_batches(self.log_dir)
        self.assertEqual(len(interrupted), 1)
        self.assertEqual(interrupted[0]["status"], "running")
        self.assertEqual(len(interrupted[0]["records"]), 1)

        rec = recover_interrupted_batch(interrupted[0]["batch_id"], log_dir=self.log_dir)
        self.assertEqual(len(rec.restored), 1)
        self.assertEqual(rec.status, "rolled_back")
        self.assertEqual(find_interrupted_batches(self.log_dir), [])
        self.assertEqual(multiset(self.root), before)

    def test_adopt_interrupted_batch_becomes_undoable(self) -> None:
        src = self.root / "a.txt"
        src.write_bytes(b"A")
        target_dir = self.root / "txt"
        target_dir.mkdir()
        dest = target_dir / "a.txt"
        os.rename(src, dest)
        write_running_batch(self.log_dir, self.root, [(src, dest)], "running-adopt")

        log = adopt_interrupted_batch("running-adopt", log_dir=self.log_dir)
        self.assertEqual(log["status"], "success")
        self.assertEqual(find_interrupted_batches(self.log_dir), [])
        self.assertEqual(latest_undoable(self.log_dir, root=self.root)["batch_id"], "running-adopt")
        u = undo_batch(root=self.root, log_dir=self.log_dir)
        self.assertEqual(u.restored, ["a.txt"])
        self.assertTrue(src.exists())

    def test_interrupted_recovery_conflict_kept_for_retry(self) -> None:
        src = self.root / "a.txt"
        src.write_bytes(b"A")
        dest_dir = self.root / "txt"
        dest_dir.mkdir()
        dest = dest_dir / "a.txt"
        os.rename(src, dest)
        write_running_batch(self.log_dir, self.root, [(src, dest)], "running-conflict")
        src.write_bytes(b"CONFLICT")

        r1 = recover_interrupted_batch("running-conflict", log_dir=self.log_dir)
        self.assertEqual(r1.status, "partial_rollback")
        self.assertEqual(r1.unresolved, 1)
        self.assertEqual(len(find_interrupted_batches(self.log_dir)), 1)

        src.unlink()
        r2 = recover_interrupted_batch("running-conflict", log_dir=self.log_dir)
        self.assertEqual(r2.status, "rolled_back")
        self.assertEqual(r2.restored, ["a.txt"])
        self.assertEqual(find_interrupted_batches(self.log_dir), [])

    def test_corrupt_logs_reported_and_skipped(self) -> None:
        self.log_dir.mkdir(parents=True)
        (self.log_dir / "batch_corrupt.json").write_bytes(b"{not valid json")
        (self.root / "ok.txt").write_bytes(b"OK")
        execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertEqual(list_corrupt_logs(self.log_dir), ["batch_corrupt.json"])
        self.assertIsNotNone(latest_undoable(self.log_dir))


class FailureInjectionTests(V12Base):
    def test_mkdir_oserror_wrapped_and_files_untouched(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        before = multiset(self.root)
        real_mkdir = os.mkdir

        def fake_mkdir(path, mode=0o777, *args, **kwargs):
            p = Path(path)
            if p.parent == self.root and p.name == "txt":
                raise PermissionError(13, "拒绝访问（模拟）")
            return real_mkdir(path, mode, *args, **kwargs)

        with mock.patch("file_organizer.core.executor.os.mkdir", side_effect=fake_mkdir):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertTrue(ctx.exception.rolled_back)
        self.assertEqual(multiset(self.root), before)
        batches = list((self.log_dir).glob("batch_*.json"))
        self.assertEqual(len(batches), 1)
        import json

        data = json.loads(batches[0].read_text(encoding="utf-8"))
        self.assertEqual(data["status"], "rolled_back")

    def test_mid_move_failure_rolls_back_everything(self) -> None:
        for name in ("1.txt", "2.txt", "3.txt"):
            (self.root / name).write_bytes(name.encode())
        before = multiset(self.root)
        real_rename = os.rename
        forward = 0

        def fake_rename(src, dst):
            nonlocal forward
            src_p, dst_p = Path(src), Path(dst)
            if src_p.parent == self.root and dst_p.parent != self.root:
                forward += 1
                if forward == 2:
                    raise PermissionError(5, "文件被其他程序占用（模拟）")
            return real_rename(src, dst)

        with mock.patch("file_organizer.core.executor.os.rename", side_effect=fake_rename):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertTrue(ctx.exception.rolled_back)
        self.assertEqual(multiset(self.root), before)
        self.assertIsNone(latest_undoable(self.log_dir))

    def test_rollback_failure_keeps_recoverable_partial_batch(self) -> None:
        for name in ("1.txt", "2.txt", "3.txt"):
            (self.root / name).write_bytes(name.encode())
        before = multiset(self.root)
        real_rename = os.rename
        forward = 0

        def fake_rename(src, dst):
            nonlocal forward
            src_p, dst_p = Path(src), Path(dst)
            if src_p.parent == self.root and dst_p.parent != self.root:
                forward += 1
                if forward == 3:
                    raise PermissionError(5, "第三个文件移动失败")
            elif dst_p.parent == self.root and src_p.name == "1.txt":
                raise PermissionError(5, "回滚 1.txt 被占用")
            return real_rename(src, dst)

        with mock.patch("file_organizer.core.executor.os.rename", side_effect=fake_rename):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertFalse(ctx.exception.rolled_back)
        self.assertTrue(ctx.exception.rollback_failures)
        interrupted = find_interrupted_batches(self.log_dir)
        self.assertEqual(len(interrupted), 1)
        self.assertEqual(interrupted[0]["status"], "partial_rollback")

        rec = recover_interrupted_batch(interrupted[0]["batch_id"], log_dir=self.log_dir)
        self.assertEqual(rec.status, "rolled_back")
        self.assertEqual(multiset(self.root), before)

    def test_log_preflight_failure_touches_nothing(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        (self.root / "b.jpg").write_bytes(b"B")
        before_top = sorted(p.name for p in self.root.iterdir())
        before = multiset(self.root)
        with mock.patch("file_organizer.core.executor.save_batch", side_effect=OSError(28, "磁盘已满")):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertFalse(ctx.exception.rolled_back)
        self.assertIsNone(ctx.exception.batch_id)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), before_top)
        self.assertEqual(multiset(self.root), before)

    def test_post_move_log_failure_triggers_rollback(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        real_save = save_batch
        failed_once = False

        def flaky_save(log, log_dir=None):
            nonlocal failed_once
            if log.get("status") == "running" and len(log.get("records", [])) == 1 and not failed_once:
                failed_once = True
                raise OSError(28, "模拟写日志失败")
            return real_save(log, log_dir)

        with mock.patch("file_organizer.core.executor.save_batch", side_effect=flaky_save):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertTrue(failed_once)
        self.assertTrue(ctx.exception.rolled_back)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertIsNone(latest_undoable(self.log_dir))

    def test_cross_volume_never_falls_back_to_copy_delete(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        err = OSError(errno.EXDEV, "跨设备链接")
        err.winerror = 17
        with mock.patch("file_organizer.core.executor.os.rename", side_effect=err), mock.patch(
            "shutil.move", side_effect=AssertionError("禁止调用 shutil.move")
        ):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertIn("跨卷", str(ctx.exception))
        self.assertTrue((self.root / "a.txt").exists())

    def test_reparse_target_folder_blocked_in_executor(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")

        def fake_reparse(path):
            p = Path(path)
            return p.name == "txt" and p.is_dir()

        with mock.patch("file_organizer.core.executor.is_reparse_path", side_effect=fake_reparse):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
        self.assertIn("重解析点", str(ctx.exception))
        self.assertTrue((self.root / "a.txt").exists())


class StaleLockAndPerfTests(V12Base):
    def test_target_dir_change_and_new_conflict_invalidate_plan(self) -> None:
        (self.root / "a.jpg").write_bytes(b"A")
        plan = build_plan(self.root, "type", merge_existing=False)
        (self.root / "jpg").mkdir()  # 预览后出现了原本要新建的目标目录
        with self.assertRaises(PlanStaleError):
            execute_plan(plan, log_dir=self.log_dir)

    def test_merge_new_conflict_after_preview_invalidates(self) -> None:
        (self.root / "jpg").mkdir()
        (self.root / "a.jpg").write_bytes(b"A")
        plan = build_plan(self.root, "type", merge_existing=True)
        (self.root / "jpg" / "a.jpg").write_bytes(b"LATE")
        with self.assertRaises(PlanStaleError):
            execute_plan(plan, log_dir=self.log_dir)

    def test_directory_operation_lock_blocks_concurrent_work(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        plan = build_plan(self.root, "type")
        with operation_lock(self.root, self.log_dir):
            with self.assertRaises(ExecutionError) as ctx:
                execute_plan(plan, log_dir=self.log_dir)
            self.assertIn("另一个", str(ctx.exception))
        execute_plan(plan, log_dir=self.log_dir)

        with operation_lock(self.root, self.log_dir):
            with self.assertRaises(DirectoryLockedError):
                undo_batch(root=self.root, log_dir=self.log_dir)

    def test_prune_batches_hooked_after_execute_and_undo(self) -> None:
        (self.root / "a.txt").write_bytes(b"A")
        real_exec_prune = __import__("file_organizer.core.executor", fromlist=["prune_batches"]).prune_batches
        real_undo_prune = __import__("file_organizer.core.undo_manager", fromlist=["prune_batches"]).prune_batches
        with mock.patch("file_organizer.core.executor.prune_batches", wraps=real_exec_prune) as ep, mock.patch(
            "file_organizer.core.undo_manager.prune_batches", wraps=real_undo_prune
        ) as up:
            execute_plan(build_plan(self.root, "type"), log_dir=self.log_dir)
            self.assertGreaterEqual(ep.call_count, 1)
            undo_batch(root=self.root, log_dir=self.log_dir)
            self.assertGreaterEqual(up.call_count, 1)

    def test_1000_files_planning_under_2_seconds(self) -> None:
        (self.root / "JPG").mkdir()
        for i in range(1000):
            (self.root / f"f_{i:04d}.jpg").write_bytes(b"x")
        start = time.perf_counter()
        plan = build_plan(self.root, "type", merge_existing=False)
        elapsed = time.perf_counter() - start
        self.assertEqual(len(plan.entries), 1000)
        self.assertEqual({e.target_dir for e in plan.entries}, {"jpg_1"})
        self.assertLess(elapsed, 2.0)
        print(f"\n[benchmark] 1000 files build_plan: {elapsed * 1000:.1f} ms")


if __name__ == "__main__":
    unittest.main(verbosity=2)
