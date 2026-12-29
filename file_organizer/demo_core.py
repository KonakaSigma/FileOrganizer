"""核心层命令行演示：先用测试目录验证预览 / 执行 / 撤销。

示例：
    python demo_core.py ..\\test_samples --rule type
    python demo_core.py ..\\test_samples --rule type --execute
    python demo_core.py ..\\test_samples --undo
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from file_organizer.core import (  # noqa: E402
    ExecutionError,
    ForbiddenDirectoryError,
    NoUndoableBatchError,
    build_plan,
    execute_plan,
    plan_stats,
    plan_summary,
    undo_batch,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="电脑文件自动整理工具 · 核心层演示")
    parser.add_argument("root", help="要整理的目录（请使用测试目录）")
    parser.add_argument("--rule", choices=("type", "date"), default="type")
    parser.add_argument("--merge-existing", action="store_true", help="允许并入已存在的同名文件夹")
    parser.add_argument("--execute", action="store_true", help="实际执行整理（默认仅预览）")
    parser.add_argument("--undo", action="store_true", help="撤销最近一次成功批次")
    parser.add_argument("--log-dir", help="批次日志目录（默认 %APPDATA%\\FileOrganizer\\logs）")
    args = parser.parse_args()

    try:
        if args.undo:
            result = undo_batch(log_dir=args.log_dir)
            print(f"撤销批次 {result.batch_id}：恢复 {len(result.restored)} 个，跳过 {len(result.skipped)} 个")
            for skipped in result.skipped:
                print(f"  跳过 {skipped['name']}：{skipped['reason']}")
            return

        plan = build_plan(args.root, args.rule, merge_existing=args.merge_existing)
        summary = plan_summary(plan)
        stats = plan_stats(plan)
        print(f"目录：{plan.root}")
        print(f"规则：{'按文件类型' if plan.rule == 'type' else '按日期'} | 并入同名目录：{plan.merge_existing}")
        print(f"总文件 {summary['total_files']} | 拟移动 {summary['move_count']} | 跳过 {summary['skip_count']} | 拟新建文件夹 {summary['new_folder_count']}")
        print("按类型分布：", dict(stats["by_type"]))
        print("按年月分布：", dict(stats["by_date"]))
        groups: dict[str, list[str]] = {}
        for entry in plan.entries:
            groups.setdefault(entry.target_dir, []).append(
                entry.item.name + (f"（跳过：{entry.reason}）" if entry.status == "skip" else "")
            )
        for folder, names in sorted(groups.items()):
            note = plan.folder_notes.get(folder, "")
            print(f"  [{folder}] {note}")
            for name in names:
                print(f"    - {name}")

        if not args.execute:
            print("仅预览，未修改任何文件。确认后加 --execute 执行。")
            return

        result = execute_plan(plan, log_dir=args.log_dir)
        print(f"执行完成：批次 {result.batch_id}，已移动 {len(result.moved)}，跳过 {len(result.skipped)}")
    except ForbiddenDirectoryError as exc:
        print(f"拒绝整理：{exc}", file=sys.stderr)
        sys.exit(2)
    except NoUndoableBatchError as exc:
        print(f"无法撤销：{exc}", file=sys.stderr)
        sys.exit(2)
    except ExecutionError as exc:
        print(f"执行失败（已回滚={exc.rolled_back}）：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
