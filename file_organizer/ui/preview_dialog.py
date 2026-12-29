"""只读预览弹窗：按目标文件夹分组展示整理方案，支持筛选与展开/折叠。"""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from ..core.planner import plan_stats, plan_summary
from ..models import Plan
from .formatting import format_created, format_size, format_stats_line


class PreviewDialog(QDialog):
    """结构化展示「将新建哪些文件夹、各自收纳哪些文件」，全程只读。"""

    def __init__(self, plan: Plan, parent=None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.confirmed = False
        self.setWindowTitle("整理预览（只读）")
        self.resize(980, 620)

        summary = plan_summary(plan)
        stats = plan_stats(plan)
        rule_text = "按文件类型" if plan.rule == "type" else "按日期（年-月）"
        merge_text = "移入已存在的同名文件夹" if plan.merge_existing else "不并入同名文件夹，自动区分命名"

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(10)

        header = QLabel("整理预览")
        header.setObjectName("appTitle")
        root_layout.addWidget(header)

        info = QLabel(f"目录：{plan.root}　|　规则：{rule_text}　|　同名目录：{merge_text}")
        info.setObjectName("hint")
        info.setWordWrap(True)
        root_layout.addWidget(info)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        cards.addWidget(self._metric("总文件数", summary["total_files"]))
        cards.addWidget(self._metric("拟移动", summary["move_count"]))
        cards.addWidget(self._metric("跳过（冲突）", summary["skip_count"]))
        cards.addWidget(self._metric("新建文件夹", summary["new_folder_count"]))
        root_layout.addLayout(cards)

        stats_label = QLabel(
            "按类型分布：" + format_stats_line(stats["by_type"])
            + "\n按年月分布：" + format_stats_line(stats["by_date"])
        )
        stats_label.setObjectName("hint")
        stats_label.setWordWrap(True)
        root_layout.addWidget(stats_label)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_label = QLabel("筛选文件夹：")
        self.filter_edit = QLineEdit()
        self.filter_edit.setObjectName("filterEdit")
        self.filter_edit.setPlaceholderText("按目标文件夹名筛选，例如 jpg、2025-06（仅筛选显示，不改变方案）")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.expand_btn = QPushButton("展开全部")
        self.expand_btn.clicked.connect(self.tree_expand_all)
        self.collapse_btn = QPushButton("收起全部")
        self.collapse_btn.clicked.connect(self.tree_collapse_all)
        filter_row.addWidget(filter_label)
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.expand_btn)
        filter_row.addWidget(self.collapse_btn)
        root_layout.addLayout(filter_row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["目标文件夹 / 文件名", "类型", "大小", "创建时间", "说明"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 260)
        self.tree.setColumnWidth(1, 70)
        self.tree.setColumnWidth(2, 80)
        self.tree.setColumnWidth(3, 135)
        root_layout.addWidget(self.tree, 1)

        self.hint_label = QLabel("预览不会创建文件夹或移动任何文件。筛选仅影响显示；点击「确认并返回」后，再回主界面点击「执行」。")
        self.hint_label.setObjectName("hint")
        self.hint_label.setWordWrap(True)
        root_layout.addWidget(self.hint_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        self.confirm_btn = QPushButton("确认并返回")
        self.confirm_btn.setObjectName("primaryButton")
        self.confirm_btn.clicked.connect(self.confirm)
        self.confirm_btn.setDefault(True)
        self.confirm_btn.setEnabled(summary["move_count"] > 0)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.confirm_btn)
        root_layout.addLayout(buttons)

        self._populate()

    def _metric(self, caption: str, value: int) -> QFrame:
        frame = QFrame()
        frame.setObjectName("metric")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(2)
        value_label = QLabel(str(value))
        value_label.setObjectName("metricValue")
        caption_label = QLabel(caption)
        caption_label.setObjectName("metricCaption")
        layout.addWidget(value_label)
        layout.addWidget(caption_label)
        return frame

    def _populate(self) -> None:
        self.tree.clear()
        groups: "OrderedDict[str, list]" = OrderedDict()
        for entry in self.plan.entries:
            groups.setdefault(entry.target_dir, []).append(entry)

        existing_dirs = {name.casefold() for name, kind in self.plan.existing_kinds.items() if kind == "dir"}
        muted = QBrush(QColor("#8A94A3"))
        danger = QBrush(QColor("#A33327"))
        folder_font = QFont()
        folder_font.setBold(True)

        for folder in sorted(groups):
            entries = groups[folder]
            note = self.plan.folder_notes.get(folder, "")
            if folder.casefold() in existing_dirs and not note:
                note = "复用已存在的同名文件夹"
            folder_item = QTreeWidgetItem(
                [f"{folder}/", "", "", "", f"{note} · {len(entries)} 个文件"]
            )
            folder_item.setFont(0, folder_font)
            folder_item.setForeground(4, QBrush(QColor("#2F4F7F")))
            folder_item.setToolTip(4, f"{folder}/：{note}")
            for entry in entries:
                skip = entry.status == "skip"
                name_text = f"{entry.item.name}（跳过）" if skip else entry.item.name
                child = QTreeWidgetItem(
                    [
                        name_text,
                        entry.item.suffix or "无扩展名",
                        format_size(entry.item.size),
                        format_created(entry.item.created_at),
                        f"跳过：{entry.reason}" if skip else "",
                    ]
                )
                if skip:
                    for column in range(5):
                        child.setForeground(column, danger)
                    child.setToolTip(0, entry.reason)
                elif entry.note and entry.note != "新建文件夹":
                    child.setForeground(4, muted)
                folder_item.addChild(child)
            self.tree.addTopLevelItem(folder_item)
        self.tree.expandAll()

    def _apply_filter(self, text: str | None = None) -> None:
        query = (self.filter_edit.text() if text is None else text).strip().casefold()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            folder_name = item.text(0).rstrip("/").casefold()
            visible = not query or query in folder_name
            item.setHidden(not visible)
            if query and visible:
                item.setExpanded(True)

    def tree_expand_all(self) -> None:
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if not item.isHidden():
                item.setExpanded(True)

    def tree_collapse_all(self) -> None:
        self.tree.collapseAll()

    def confirm(self) -> None:
        """确认当前方案（仅表示认可，不触发整理）。"""
        self.confirmed = True
        self.accept()
