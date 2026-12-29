"""程序入口：启动 PySide6 桌面界面，或运行 --self-test 自检。"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from file_organizer import __version__  # noqa: E402
from file_organizer.ui.main_window import MainWindow  # noqa: E402
from file_organizer.ui.style import APP_STYLE  # noqa: E402


def main() -> int:
    args = sys.argv[1:]
    if "--self-test" in args:
        from file_organizer.self_test import main as self_test_main

        idx = args.index("--self-test")
        if idx + 1 >= len(args):
            print("用法：--self-test <空目录>", file=sys.stderr)
            return 2
        return self_test_main([args[idx + 1]])
    if "--gui-self-test" in args:
        from file_organizer.self_test import run_gui_self_test

        import json

        idx = args.index("--gui-self-test")
        if idx + 1 >= len(args):
            print("用法：--gui-self-test <空目录>", file=sys.stderr)
            return 2
        report = run_gui_self_test(args[idx + 1])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    if "--version" in args:
        print(f"FileOrganizer {__version__}")
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName("FileOrganizer")
    app.setApplicationVersion(__version__)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.show()
    QTimer.singleShot(150, window.check_startup_recovery)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
