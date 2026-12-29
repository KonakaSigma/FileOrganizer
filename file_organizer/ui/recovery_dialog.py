"""未完成批次处理弹窗：启动检测到 running / partial_rollback 批次时由用户决策。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core.log_store import default_log_dir, find_interrupted_batches, list_corrupt_logs
from ..core.undo_manager import adopt_interrupted_batch, recover_interrupted_batch
from .formatting import format_iso_minute


class RecoveryDialog(QDialog):
    """对中断批次二选一：恢复到原位，或保留现状并转为可撤销批次。"""

    def __init__(
        self,
        log_dir: str | Path | None = None,
        project_root: str | Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.log_dir = Path(log_dir) if log_dir is not None else default_log_dir()
        self.project_root = Path(project_root) if project_root is not None else None
        self.batches: list[dict] = []
        self.last_action_result = None

        self.setWindowTitle("处理未完成的整理批次")
        self.resize(900, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel("检测到未完成的整理批次")
        title.setObjectName("appTitle")
        layout.addWidget(title)

        desc = QLabel(
            "以下批次可能因程序被强制结束、断电或回滚中断而留下。请选择一种处理方式：\n"
            "• 恢复到原位：把记录中已移动且仍在目标文件夹的文件移回原位置（不覆盖同名文件）。\n"
            "• 保留现状：认可当前文件位置，把批次转为普通可撤销批次，之后仍可撤销。"
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        self.corrupt_label = QLabel("")
        self.corrupt_label.setObjectName("statusError")
        self.corrupt_label.setWordWrap(True)
        self.corrupt_label.setVisible(False)
        layout.addWidget(self.corrupt_label)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["批次号", "原整理目录", "待处理文件记录", "开始时间"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table, 1)

        self.status_label = QLabel("请选择一行批次，然后点击「恢复到原位」或「保留现状」。")
        self.status_label.setObjectName("statusText")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.later_btn = QPushButton("稍后处理")
        self.later_btn.clicked.connect(self.reject)
        self.adopt_btn = QPushButton("保留现状")
        self.adopt_btn.clicked.connect(self.adopt_selected)
        self.restore_btn = QPushButton("恢复到原位")
        self.restore_btn.setObjectName("primaryButton")
        self.restore_btn.clicked.connect(self.restore_selected)
        buttons.addWidget(self.later_btn)
        buttons.addWidget(self.adopt_btn)
        buttons.addWidget(self.restore_btn)
        layout.addLayout(buttons)

        self.refresh_batches()

    def refresh_batches(self) -> None:
        selected = self.selected_batch_id()
        self.batches = find_interrupted_batches(self.log_dir)
        self.table.setRowCount(len(self.batches))
        for row, batch in enumerate(self.batches):
            bid_item = QTableWidgetItem(batch.get("batch_id", ""))
            bid_item.setData(Qt.ItemDataRole.UserRole, batch.get("batch_id", ""))
            root_item = QTableWidgetItem(batch.get("root", ""))
            root_item.setToolTip(batch.get("root", ""))
            count_item = QTableWidgetItem(str(len(batch.get("records", []))))
            count_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            time_item = QTableWidgetItem(format_iso_minute(batch.get("started_at")))
            for col, item in enumerate((bid_item, root_item, count_item, time_item)):
                self.table.setItem(row, col, item)
        if self.batches:
            target_row = 0
            for row, batch in enumerate(self.batches):
                if batch.get("batch_id") == selected:
                    target_row = row
                    break
            self.table.selectRow(target_row)

        corrupt = list_corrupt_logs(self.log_dir)
        if corrupt:
            self.corrupt_label.setText(
                f"另有 {len(corrupt)} 个批次日志文件已损坏或格式异常，已跳过且不会猜测性恢复。"
            )
            self.corrupt_label.setToolTip("\n".join(corrupt))
            self.corrupt_label.setVisible(True)
        else:
            self.corrupt_label.setVisible(False)
        self._update_buttons()

    def selected_batch_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.batches):
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _update_buttons(self) -> None:
        has = bool(self.batches) and self.selected_batch_id() is not None
        self.restore_btn.setEnabled(has)
        self.adopt_btn.setEnabled(has)

    def restore_selected(self) -> None:
        bid = self.selected_batch_id()
        if not bid:
            return
        try:
            result = recover_interrupted_batch(
                bid, log_dir=self.log_dir, project_root=self.project_root
            )
        except Exception as exc:
            self._show_error(f"恢复失败：{exc}")
            return
        self.last_action_result = result
        if result.unresolved:
            self.status_label.setText(
                f"批次 {bid} 已恢复 {len(result.restored)} 个文件，仍有 {result.unresolved} 个因同名冲突或错误未恢复，"
                "处理冲突后可再次点击「恢复到原位」。"
            )
        else:
            self.status_label.setText(f"批次 {bid} 已完成恢复（恢复 {len(result.restored)} 个文件）。")
        self.refresh_batches()

    def adopt_selected(self) -> None:
        bid = self.selected_batch_id()
        if not bid:
            return
        try:
            log = adopt_interrupted_batch(
                bid, log_dir=self.log_dir, project_root=self.project_root
            )
        except Exception as exc:
            self._show_error(f"保留现状失败：{exc}")
            return
        self.last_action_result = log
        if log.get("status") == "success":
            self.status_label.setText(f"批次 {bid} 已保留现状，并转为可撤销批次。")
        else:
            self.status_label.setText(f"批次 {bid} 当前没有已移动的文件需要撤销，已归档。")
        self.refresh_batches()

    def _show_error(self, text: str) -> None:
        self.status_label.setObjectName("statusError")
        self.status_label.setText(text)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
