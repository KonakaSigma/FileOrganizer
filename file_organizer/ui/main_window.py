"""主窗口：目录选择、文件列表、分类规则与预览/执行/撤销入口。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.guard import ForbiddenDirectoryError
from ..core.log_store import (
    default_log_dir,
    find_interrupted_batches,
    latest_activity,
    latest_undoable,
    list_corrupt_logs,
)
from ..core.planner import build_plan
from ..core.scanner import scan_directory
from ..models import FileItem, Plan
from .formatting import format_created, format_size
from .preview_dialog import PreviewDialog
from .progress_dialog import ProgressDialog
from .recovery_dialog import RecoveryDialog
from .undo_dialog import UndoDialog

STATE_LABELS = {
    "S0": "未选择目录",
    "S1": "已加载",
    "S2": "已预览",
    "S3": "执行中",
    "S4": "已完成",
    "S5": "已撤销",
    "S6": "目录被拒绝",
}


class _SortItem(QTableWidgetItem):
    """支持按真实数值排序的表格项。"""

    def __init__(self, text: str, sort_key) -> None:
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other) -> bool:  # type: ignore[override]
        if isinstance(other, _SortItem):
            return self._sort_key < other._sort_key
        return super().__lt__(other)


class MainWindow(QMainWindow):
    def __init__(
        self,
        log_dir: str | Path | None = None,
        project_root: str | Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.log_dir = Path(log_dir) if log_dir is not None else default_log_dir()
        self.project_root = Path(project_root) if project_root is not None else None
        self.dir_path: Path | None = None
        self.items: list[FileItem] = []
        self.plan: Plan | None = None
        self.preview_valid = False
        self.state = "S0"
        self.last_error: str | None = None

        self.setWindowTitle(f"文件自动整理工具 v{__version__}")
        self.resize(1040, 740)
        self.setMinimumSize(920, 640)

        self._build_ui()
        self._refresh_recovery_banner()
        self._apply_state("S0")

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("文件自动整理工具")
        title.setObjectName("appTitle")
        subtitle = QLabel(f"v{__version__} · 只读预览 · 移动整理 · 可撤销/可恢复　（不改名、不改内容、不删除）")
        subtitle.setObjectName("appSubtitle")
        title_row.addWidget(title)
        title_row.addSpacing(12)
        title_row.addWidget(subtitle)
        title_row.addStretch(1)
        layout.addLayout(title_row)

        # 未完成批次提示条（非模态，不阻塞启动查看）
        self.recovery_banner = QFrame()
        self.recovery_banner.setObjectName("recoveryBanner")
        recovery_layout = QHBoxLayout(self.recovery_banner)
        recovery_layout.setContentsMargins(12, 8, 12, 8)
        self.recovery_label = QLabel("")
        self.recovery_label.setObjectName("recoveryText")
        self.recovery_label.setWordWrap(True)
        self.recovery_btn = QPushButton("处理未完成批次")
        self.recovery_btn.setObjectName("primaryButton")
        self.recovery_btn.clicked.connect(self.open_recovery_dialog)
        recovery_layout.addWidget(self.recovery_label, 1)
        recovery_layout.addWidget(self.recovery_btn)
        self.recovery_banner.setVisible(False)
        layout.addWidget(self.recovery_banner)

        # 1. 目录选择
        dir_card = QFrame()
        dir_card.setObjectName("card")
        dir_layout = QVBoxLayout(dir_card)
        dir_layout.setContentsMargins(14, 12, 14, 12)
        dir_layout.setSpacing(8)
        dir_row = QHBoxLayout()
        dir_row.setSpacing(10)
        self.choose_btn = QPushButton("选择目录…")
        self.choose_btn.setObjectName("primaryButton")
        self.choose_btn.clicked.connect(self._on_choose_dir)
        self.path_edit = QLineEdit()
        self.path_edit.setObjectName("pathEdit")
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("尚未选择目录（仅整理所选目录顶层的普通文件，不进入子目录）")
        self.path_edit.setClearButtonEnabled(False)
        dir_row.addWidget(self.choose_btn)
        dir_row.addWidget(self.path_edit, 1)
        dir_layout.addLayout(dir_row)
        self.dir_hint = QLabel("选定目录后会先进行准入校验；程序自身所在目录与系统关键目录会被拒绝。")
        self.dir_hint.setObjectName("hint")
        self.dir_hint.setWordWrap(True)
        dir_layout.addWidget(self.dir_hint)
        layout.addWidget(dir_card)

        # 2. 文件列表
        list_card = QFrame()
        list_card.setObjectName("card")
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(14, 12, 14, 12)
        list_layout.setSpacing(8)
        list_header = QHBoxLayout()
        list_title = QLabel("文件列表")
        list_title.setObjectName("sectionTitle")
        self.count_label = QLabel("共 0 个文件")
        self.count_label.setObjectName("hint")
        list_header.addWidget(list_title)
        list_header.addStretch(1)
        list_header.addWidget(self.count_label)
        list_layout.addLayout(list_header)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["文件名", "类型", "大小", "创建时间", "目标文件夹"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setMinimumHeight(240)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        list_layout.addWidget(self.table, 1)
        self.skip_label = QLabel("")
        self.skip_label.setObjectName("hint")
        self.skip_label.setWordWrap(True)
        self.skip_label.setVisible(False)
        list_layout.addWidget(self.skip_label)
        layout.addWidget(list_card, 1)

        # 3. 分类规则
        rule_card = QFrame()
        rule_card.setObjectName("card")
        rule_layout = QVBoxLayout(rule_card)
        rule_layout.setContentsMargins(14, 12, 14, 12)
        rule_layout.setSpacing(8)
        rule_title = QLabel("分类规则")
        rule_title.setObjectName("sectionTitle")
        rule_layout.addWidget(rule_title)
        rule_row = QHBoxLayout()
        rule_row.setSpacing(18)
        self.radio_type = QRadioButton("按文件类型（以文件后缀名命名文件夹）")
        self.radio_date = QRadioButton("按日期（年-月）")
        self.radio_type.setChecked(True)
        self.radio_type.toggled.connect(self._on_rule_changed)
        self.radio_date.toggled.connect(self._on_rule_changed)
        self.merge_checkbox = QCheckBox("将文件移入已存在的同名文件夹（不勾选则自动区分命名）")
        self.merge_checkbox.setChecked(False)
        self.merge_checkbox.toggled.connect(self._on_rule_changed)
        rule_row.addWidget(self.radio_type)
        rule_row.addWidget(self.radio_date)
        rule_row.addSpacing(12)
        rule_row.addWidget(self.merge_checkbox)
        rule_row.addStretch(1)
        rule_layout.addLayout(rule_row)
        rule_hint = QLabel("不勾选复选框时，若顶层已存在同名文件夹（含大小写不同），将新建 jpg_1、jpg_2 等区分目录；同名文件始终只跳过、不覆盖。")
        rule_hint.setObjectName("hint")
        rule_hint.setWordWrap(True)
        rule_layout.addWidget(rule_hint)
        layout.addWidget(rule_card)

        # 4. 操作按钮
        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        action_row.addStretch(1)
        self.preview_btn = QPushButton("预览")
        self.preview_btn.clicked.connect(self._on_preview)
        self.execute_btn = QPushButton("执行")
        self.execute_btn.setObjectName("primaryButton")
        self.execute_btn.clicked.connect(self._on_execute)
        self.undo_btn = QPushButton("撤销")
        self.undo_btn.setObjectName("dangerButton")
        self.undo_btn.clicked.connect(self._on_undo)
        action_row.addWidget(self.preview_btn)
        action_row.addWidget(self.execute_btn)
        action_row.addWidget(self.undo_btn)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(False)
        self.status_bar.addWidget(self.status_label, 1)

    # ------------------------------------------------------------- helpers
    def _current_rule(self) -> str:
        return "type" if self.radio_type.isChecked() else "date"

    def _merge_existing(self) -> bool:
        return self.merge_checkbox.isChecked()

    def _set_path_error(self, rejected: bool) -> None:
        self.path_edit.setProperty("rejected", "true" if rejected else "false")
        self.path_edit.style().unpolish(self.path_edit)
        self.path_edit.style().polish(self.path_edit)

    def _show_message(self, kind: str, title: str, text: str) -> None:
        """集中弹窗入口，便于测试替换。"""
        if kind == "warning":
            QMessageBox.warning(self, title, text)
        elif kind == "info":
            QMessageBox.information(self, title, text)
        else:
            QMessageBox.critical(self, title, text)

    def _set_table_items(self, plan: Plan | None) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        if plan is None:
            self.table.setSortingEnabled(True)
            return
        entries = plan.entries
        self.table.setRowCount(len(entries))
        danger = QBrush(QColor("#A33327"))
        for row, entry in enumerate(entries):
            item = entry.item
            skip = entry.status == "skip"
            target_text = f"{entry.target_dir}（跳过）" if skip else entry.target_dir
            target_item = _SortItem(target_text, entry.target_dir)
            if skip:
                target_item.setForeground(danger)
                target_item.setToolTip(f"跳过原因：{entry.reason}")
            else:
                target_item.setToolTip(entry.note)
            type_text = item.suffix if item.suffix else "无扩展名"
            cells = [
                _SortItem(item.name, item.name.lower()),
                _SortItem(type_text, type_text.lower()),
                _SortItem(format_size(item.size), item.size),
                _SortItem(format_created(item.created_at), item.created_at),
                target_item,
            ]
            if row % 2 == 1:
                for cell in cells:
                    cell.setBackground(QBrush(QColor("#F8FAFC")))
            if skip:
                for cell in cells:
                    cell.setForeground(danger)
            for column, cell in enumerate(cells):
                self.table.setItem(row, column, cell)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.AscendingOrder)

    def _refresh_plan_view(self) -> None:
        """根据当前目录、规则与复选框刷新「目标文件夹」列与统计标签。"""
        self.plan = None
        if self.dir_path is None or self.state == "S6":
            self._set_table_items(None)
            self.count_label.setText("共 0 个文件")
            self.skip_label.setVisible(False)
            return
        try:
            plan = build_plan(
                self.dir_path,
                self._current_rule(),
                merge_existing=self._merge_existing(),
                project_root=self.project_root,
            )
        except (OSError, ForbiddenDirectoryError, ValueError) as exc:
            self._set_table_items(None)
            self.count_label.setText("无法读取目录")
            self.skip_label.setText(f"目录读取或规则计算失败：{exc}")
            self.skip_label.setVisible(True)
            return
        self.plan = plan
        self._set_table_items(plan)
        move_count = sum(1 for e in plan.entries if e.status == "move")
        skip_count = len(plan.entries) - move_count
        self.count_label.setText(f"共 {len(plan.entries)} 个文件　|　拟移动 {move_count} 个")
        if skip_count:
            self.skip_label.setText(f"其中 {skip_count} 个文件因目标位置已存在同名文件而跳过（不覆盖）。")
            self.skip_label.setVisible(True)
        else:
            self.skip_label.setVisible(False)

    # ------------------------------------------------------------- states
    def _undoable_for_current_state(self, state: str) -> dict | None:
        if state in ("S0", "S3", "S6") or self.dir_path is None:
            return None
        return latest_undoable(self.log_dir, root=self.dir_path)

    def _apply_state(self, state: str) -> None:
        self.state = state
        batch = self._undoable_for_current_state(state)
        has_undo = batch is not None
        has_items = bool(self.items) and self.dir_path is not None
        has_moves = self.plan is not None and any(e.status == "move" for e in self.plan.entries)
        enabled = {
            "S0": (False, False, False),
            "S1": (has_items, False, has_undo),
            "S2": (has_items, bool(self.preview_valid and has_moves), has_undo),
            "S3": (False, False, False),
            "S4": (has_items, False, has_undo),
            "S5": (has_items, False, has_undo),
            "S6": (False, False, False),
        }[state]
        self.preview_btn.setEnabled(enabled[0])
        self.execute_btn.setEnabled(enabled[1])
        self.undo_btn.setEnabled(enabled[2])

        last = latest_activity(self.log_dir, root=self.dir_path) if self.dir_path else None
        last_text = "上次整理：-"
        if last is not None:
            stamp = last.get("finished_at") or last.get("started_at") or ""
            try:
                last_text = "上次整理：" + datetime.fromisoformat(stamp).strftime("%Y-%m-%d %H:%M")
            except ValueError:
                last_text = "上次整理：" + stamp[:16]

        if state == "S6":
            undo_text = "目录被拒绝，操作已禁用"
        elif batch is not None:
            scope = "（部分待恢复）" if batch.get("status") == "partial_undone" else ""
            undo_text = f"当前目录可撤销：{batch.get('batch_id')}{scope}（{len(batch.get('records', []))} 个文件）"
        elif state == "S0":
            undo_text = "选择目录后可撤销该目录最近批次"
        else:
            undo_text = "当前目录暂无可撤销批次"
        corrupt = list_corrupt_logs(self.log_dir)
        corrupt_text = f"　|　⚠ {len(corrupt)} 个损坏日志已忽略" if corrupt else ""
        self.status_label.setText(f"状态：{STATE_LABELS[state]}　|　{last_text}　|　{undo_text}{corrupt_text}")
        self.status_label.setToolTip(
            f"批次日志目录：{self.log_dir}" + (f"\n损坏文件：{', '.join(corrupt)}" if corrupt else "")
        )
        self.status_bar.setToolTip(f"批次日志目录：{self.log_dir}")

    def _refresh_recovery_banner(self) -> None:
        batches = find_interrupted_batches(self.log_dir)
        if batches:
            roots = sorted({b.get("root", "") for b in batches if b.get("root")})
            preview_roots = "、".join(roots[:2]) + (" 等" if len(roots) > 2 else "")
            self.recovery_label.setText(
                f"检测到 {len(batches)} 个未完成的整理批次（目录：{preview_roots}）。"
                "可恢复到原位，或确认保留现状。"
            )
            self.recovery_banner.setVisible(True)
        else:
            self.recovery_banner.setVisible(False)
        if hasattr(self, "status_label"):
            self._apply_state(self.state)

    def open_recovery_dialog(self) -> None:
        dialog = RecoveryDialog(log_dir=self.log_dir, project_root=self.project_root, parent=self)
        dialog.exec()
        self._refresh_recovery_banner()
        if self.dir_path is not None and self.state != "S6":
            try:
                self.items = scan_directory(self.dir_path, project_root=self.project_root)
            except (ForbiddenDirectoryError, OSError):
                self.items = []
            self._refresh_plan_view()
            self._apply_state(self.state)

    def check_startup_recovery(self) -> None:
        """程序启动时调用：若存在未完成批次则自动打开处理窗口。"""
        if find_interrupted_batches(self.log_dir):
            self.open_recovery_dialog()

    # ------------------------------------------------------------ handlers
    def _on_choose_dir(self) -> None:
        start_dir = str(self.dir_path) if self.dir_path else str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择要整理的目录", start_dir)
        if not selected:
            return
        self.select_directory(selected)

    def select_directory(self, path: str | Path) -> bool:
        """加载目录；被准入守卫拒绝时进入 S6 并提示风险。"""
        target = Path(path)
        try:
            items = scan_directory(target, project_root=self.project_root)
        except ForbiddenDirectoryError as exc:
            self._enter_rejected(target, exc)
            return False
        except OSError as exc:
            self._show_message("warning", "无法读取目录", f"无法读取所选目录：{exc}")
            return False

        self.dir_path = target.resolve()
        self.items = items
        self.preview_valid = False
        self.path_edit.setText(str(self.dir_path))
        self.path_edit.setToolTip(str(self.dir_path))
        self._set_path_error(False)
        self.dir_hint.setText("仅整理所选目录顶层的普通文件，不进入子目录；隐藏/系统文件与链接自动跳过。")
        self._refresh_plan_view()
        self._apply_state("S1")
        return True

    def _enter_rejected(self, target: Path, exc: Exception) -> None:
        self.last_error = str(exc)
        self.dir_path = None
        self.items = []
        self.plan = None
        self.preview_valid = False
        self.path_edit.setText(str(target))
        self.path_edit.setToolTip(str(target))
        self._set_path_error(True)
        self.dir_hint.setText("该目录被拒绝整理，请重新选择其他目录。")
        self._refresh_plan_view()
        self._apply_state("S6")
        self._show_message(
            "warning",
            "无法整理该目录",
            f"无法整理该目录：{exc}\n\n移动程序本体、依赖库或配置可能导致程序无法启动或撤销记录失效，请选择其他目录。",
        )

    def _on_rule_changed(self, *_args) -> None:
        if self.state == "S6":
            return
        self.preview_valid = False
        self._refresh_plan_view()
        if self.state in ("S2", "S4", "S5"):
            self._apply_state("S1")
        else:
            self._apply_state(self.state)

    def _on_preview(self) -> None:
        if self.dir_path is None or not self.items:
            self._show_message("info", "没有可整理的文件", "请先选择包含顶层文件的目录。")
            return
        try:
            plan = build_plan(
                self.dir_path,
                self._current_rule(),
                merge_existing=self._merge_existing(),
                project_root=self.project_root,
            )
        except (OSError, ForbiddenDirectoryError, ValueError) as exc:
            self._show_message("warning", "无法生成预览", f"生成整理方案失败：{exc}")
            return
        dialog = PreviewDialog(plan, self)
        dialog.exec()
        if dialog.confirmed:
            self.plan = plan
            self.preview_valid = True
            self._apply_state("S2")
        else:
            self.preview_valid = False
            if self.state == "S2":
                self._apply_state("S1")

    def _on_execute(self) -> None:
        if not self.preview_valid or self.plan is None:
            self._show_message("info", "请先预览", "请先点击「预览」确认整理方案，再执行整理。")
            return
        self._apply_state("S3")
        dialog = ProgressDialog(
            self.plan,
            log_dir=self.log_dir,
            project_root=self.project_root,
            parent=self,
        )
        dialog.exec()
        self.preview_valid = False
        if self.dir_path is not None:
            try:
                self.items = scan_directory(self.dir_path, project_root=self.project_root)
            except (ForbiddenDirectoryError, OSError):
                self.items = []
            self._refresh_plan_view()
        self._refresh_recovery_banner()
        if dialog.result is not None:
            self._apply_state("S4")
            extra = f"\n提示：{dialog.result.warning}" if dialog.result.warning else ""
            self._show_message(
                "info",
                "整理完成",
                f"已移动 {len(dialog.result.moved)} 个文件，跳过 {len(dialog.result.skipped)} 个，"
                f"新建文件夹 {len(dialog.result.created_folders)} 个。\n如需还原，可点击「撤销」。{extra}",
            )
        else:
            self._apply_state("S1")
            if dialog.error is not None:
                self._show_message("warning", "整理未完成", str(dialog.error))

    def _on_undo(self) -> None:
        batch = (
            latest_undoable(self.log_dir, root=self.dir_path)
            if self.dir_path is not None and self.state not in ("S0", "S3", "S6")
            else None
        )
        if batch is None:
            self._show_message("info", "无可撤销批次", "当前所选目录没有可撤销的整理批次。")
            self._apply_state(self.state)
            return
        dialog = UndoDialog(batch, log_dir=self.log_dir, project_root=self.project_root, parent=self)
        dialog.exec()
        if self.dir_path is not None:
            try:
                self.items = scan_directory(self.dir_path, project_root=self.project_root)
            except (ForbiddenDirectoryError, OSError):
                self.items = []
            self._refresh_plan_view()
        if dialog.result is not None:
            self.preview_valid = False
            self._apply_state("S5")
            if dialog.result.unresolved:
                summary = (
                    f"本次恢复 {len(dialog.result.restored)} 个文件，仍有 {dialog.result.unresolved} 个因同名冲突或错误未恢复。\n"
                    "处理同名文件后，可再次点击「撤销」继续恢复剩余文件。"
                )
            else:
                summary = f"已恢复 {len(dialog.result.restored)} 个文件，跳过 {len(dialog.result.skipped)} 个。"
            self._show_message("info", "撤销结果", summary)
        else:
            self._apply_state(self.state)
