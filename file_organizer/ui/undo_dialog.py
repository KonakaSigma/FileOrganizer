"""撤销确认弹窗：展示批次信息与所属目录，确认后恢复并列出跳过项。"""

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

from ..core.guard import ForbiddenDirectoryError
from ..core.locking import DirectoryLockedError
from ..core.undo_manager import NoUndoableBatchError, UndoResult, undo_batch


class UndoDialog(QDialog):
    """撤销二次确认；恢复完成后展示成功/跳过清单，部分恢复可重试。"""

    def __init__(
        self,
        batch: dict,
        log_dir: str | Path | None = None,
        project_root: str | Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.batch = batch
        self.log_dir = log_dir
        self.project_root = Path(project_root) if project_root is not None else None
        self.result: UndoResult | None = None
        self.error: Exception | None = None

        records = batch.get("records", [])
        rule_text = "按文件类型" if batch.get("rule") == "type" else "按日期（年-月）"
        self.setWindowTitle("撤销整理")
        self.resize(760, 540)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(10)

        header = QLabel("撤销整理批次")
        header.setObjectName("appTitle")
        root_layout.addWidget(header)

        self.info_label = QLabel(
            f"原整理目录：{batch.get('root', '-')}\n"
            f"批次 {batch.get('batch_id', '-')}，时间 {batch.get('finished_at', '-')}，"
            f"规则 {rule_text}，本次待恢复 {len(records)} 个文件。"
        )
        self.info_label.setWordWrap(True)
        root_layout.addWidget(self.info_label)

        note = QLabel(
            "说明：撤销只把文件移回上述原整理目录，不会删除任何文件或文件夹；若原位置已存在同名文件，"
            "将跳过并保留在批次记录中，处理后再次点击「撤销」即可继续恢复。"
        )
        note.setObjectName("hint")
        note.setWordWrap(True)
        root_layout.addWidget(note)

        self.table = QTableWidget(len(records), 2)
        self.table.setHorizontalHeaderLabels(["文件名", "将恢复到的原位置"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 190)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for row, rec in enumerate(records):
            name_item = QTableWidgetItem(rec.get("name", ""))
            name_item.setToolTip(rec.get("name", ""))
            src_item = QTableWidgetItem(rec.get("src", ""))
            src_item.setToolTip(rec.get("src", ""))
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, src_item)
        root_layout.addWidget(self.table, 1)

        self.status_label = QLabel("确认后将开始恢复，请稍候。")
        self.status_label.setObjectName("statusText")
        self.status_label.setWordWrap(True)
        root_layout.addWidget(self.status_label)

        self.skipped_label = QLabel("")
        self.skipped_label.setObjectName("hint")
        self.skipped_label.setWordWrap(True)
        self.skipped_label.setVisible(False)
        root_layout.addWidget(self.skipped_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        self.confirm_btn = QPushButton("确认恢复")
        self.confirm_btn.setObjectName("primaryButton")
        self.confirm_btn.clicked.connect(self.confirm_undo)
        self.confirm_btn.setDefault(True)
        self.done_btn = QPushButton("完成")
        self.done_btn.setObjectName("primaryButton")
        self.done_btn.clicked.connect(self.accept)
        self.done_btn.setVisible(False)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.confirm_btn)
        buttons.addWidget(self.done_btn)
        root_layout.addLayout(buttons)

    def confirm_undo(self) -> None:
        if self.result is not None or self.error is not None:
            return
        self.confirm_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        try:
            self.result = undo_batch(
                self.batch.get("batch_id"),
                log_dir=self.log_dir,
                project_root=self.project_root,
            )
        except (NoUndoableBatchError, ForbiddenDirectoryError, DirectoryLockedError, OSError, ValueError) as exc:
            self.error = exc
            self.status_label.setObjectName("statusError")
            self.status_label.setText(f"撤销失败：{exc}")
            self.status_label.style().unpolish(self.status_label)
            self.status_label.style().polish(self.status_label)
            self.cancel_btn.setEnabled(True)
            self.cancel_btn.setText("关闭")
            self.cancel_btn.clicked.disconnect()
            self.cancel_btn.clicked.connect(self.reject)
            self.confirm_btn.setVisible(False)
            return

        result = self.result
        self.status_label.setObjectName("statusSuccess")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        if result.unresolved:
            self.status_label.setText(
                f"本次已恢复 {len(result.restored)} 个文件，仍有 {result.unresolved} 个文件因冲突或错误未恢复。"
            )
        else:
            self.status_label.setText(
                f"恢复完成：成功恢复 {len(result.restored)} 个文件，跳过 {len(result.skipped)} 个。"
            )
        if result.skipped:
            lines = "；".join(f"{item['name']}（{item['reason']}）" for item in result.skipped[:10])
            if len(result.skipped) > 10:
                lines += f"；等共 {len(result.skipped)} 项"
            self.skipped_label.setText("跳过清单：" + lines)
            self.skipped_label.setVisible(True)
        self.confirm_btn.setVisible(False)
        self.cancel_btn.setVisible(False)
        self.done_btn.setVisible(True)
        self.done_btn.setDefault(True)
