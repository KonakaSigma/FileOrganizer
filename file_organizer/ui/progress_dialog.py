"""执行弹窗：统计概览 + 实时进度 + 完成确认；支持中止并回滚。"""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core.executor import ExecutionResult, execute_plan
from ..core.planner import plan_stats, plan_summary
from ..models import Plan


class ProgressDialog(QDialog):
    """显示数量统计并执行 Plan；执行中可中止并触发回滚。"""

    def __init__(
        self,
        plan: Plan,
        log_dir: str | Path | None = None,
        project_root: str | Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.plan = plan
        self.log_dir = log_dir
        self.project_root = Path(project_root) if project_root is not None else None
        self.result: ExecutionResult | None = None
        self.error: Exception | None = None
        self._started = False
        self._cancel_event = threading.Event()

        self.setWindowTitle("执行整理")
        self.resize(780, 660)

        summary = plan_summary(plan)
        stats = plan_stats(plan)
        rule_text = "按文件类型" if plan.rule == "type" else "按日期（年-月）"
        merge_text = "移入已存在的同名文件夹" if plan.merge_existing else "不并入同名文件夹，自动区分命名"

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(10)

        header = QLabel("执行整理")
        header.setObjectName("appTitle")
        root_layout.addWidget(header)

        info = QLabel(f"目录：{plan.root}　|　规则：{rule_text}　|　同名目录：{merge_text}")
        info.setObjectName("hint")
        info.setWordWrap(True)
        root_layout.addWidget(info)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        cards.addWidget(self._metric("文件夹总文件数", summary["total_files"]))
        cards.addWidget(self._metric("拟移动", summary["move_count"]))
        cards.addWidget(self._metric("预计跳过", summary["skip_count"]))
        cards.addWidget(self._metric("拟新建文件夹", summary["new_folder_count"]))
        root_layout.addLayout(cards)

        tables = QHBoxLayout()
        tables.setSpacing(10)
        type_frame, self.type_table = self._stats_table("按类型分布", "类型", stats["by_type"])
        date_frame, self.date_table = self._stats_table("按年月分布", "年-月", stats["by_date"])
        tables.addWidget(type_frame, 1)
        tables.addWidget(date_frame, 1)
        root_layout.addLayout(tables)

        progress_card = QFrame()
        progress_card.setObjectName("card")
        progress_layout = QVBoxLayout(progress_card)
        progress_layout.setContentsMargins(12, 10, 12, 10)
        progress_layout.setSpacing(8)
        self.status_label = QLabel("准备就绪，点击「开始整理」后将按预览方案移动文件。")
        self.status_label.setObjectName("statusText")
        self.status_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, max(1, summary["total_files"]))
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%v / %m")
        self.detail_label = QLabel("尚未开始")
        self.detail_label.setObjectName("hint")
        self.detail_label.setWordWrap(True)
        progress_layout.addWidget(self.status_label)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.detail_label)
        root_layout.addWidget(progress_card)
        root_layout.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.start_btn = QPushButton("开始整理")
        self.start_btn.setObjectName("primaryButton")
        self.start_btn.clicked.connect(self.start_execution)
        self.start_btn.setDefault(True)
        self.done_btn = QPushButton("完成")
        self.done_btn.setObjectName("primaryButton")
        self.done_btn.clicked.connect(self.accept)
        self.done_btn.setVisible(False)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.start_btn)
        buttons.addWidget(self.done_btn)
        root_layout.addLayout(buttons)

    @property
    def is_running(self) -> bool:
        return self._started and self.result is None and self.error is None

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

    def _stats_table(self, caption: str, header: str, data: dict[str, int]):
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        title = QLabel(caption)
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        table = QTableWidget(len(data), 2)
        table.setHorizontalHeaderLabels([header, "数量"])
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(29)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        header_view = table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.Fixed)
        header_view.resizeSection(1, 78)
        for row, (name, count) in enumerate(data.items()):
            name_item = QTableWidgetItem(str(name))
            count_item = QTableWidgetItem(str(count))
            count_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, 0, name_item)
            table.setItem(row, 1, count_item)
        rows = max(1, min(len(data), 8))
        table.setFixedHeight(rows * 29 + 40)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        layout.addWidget(table)
        layout.addStretch(1)
        return frame, table

    def _process_pending_events(self) -> None:
        # 禁止处理鼠标键盘等用户输入，避免执行中重入按钮或提前关闭窗口。
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    def start_execution(self) -> None:
        """开始执行；单线程 + 受限 processEvents 保证进度刷新与取消可用且不重入。"""
        if self._started:
            return
        self._started = True
        self.start_btn.setVisible(False)
        self.cancel_btn.setText("中止并回滚")
        self.cancel_btn.setEnabled(True)
        self._cancel_event.clear()
        total = max(1, len([e for e in self.plan.entries if e.status == "move"]))
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(0)
        self.status_label.setText("正在整理，请稍候…")
        self.detail_label.setText("准备移动文件")
        self._process_pending_events()

        try:
            self.result = execute_plan(
                self.plan,
                log_dir=self.log_dir,
                progress=self._on_progress,
                cancel_event=self._cancel_event,
                project_root=self.project_root,
            )
        except Exception as exc:
            self.error = exc
            self._show_error(exc)
            return
        self._show_done(self.result)

    def _on_progress(self, done: int, total: int, name: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(done)
        self.status_label.setText(f"正在整理：已处理 {done} / {total}")
        self.detail_label.setText(f"刚刚处理：{name}")
        self._process_pending_events()

    def _on_cancel(self) -> None:
        if not self._started:
            self.reject()
            return
        if self.is_running:
            self._cancel_event.set()
            self.cancel_btn.setText("正在中止…")
            self.cancel_btn.setEnabled(False)

    def reject(self) -> None:
        # 执行中按 Esc 或点击右上角关闭等同于请求“中止并回滚”，不提前退出对话框。
        if self.is_running:
            self._on_cancel()
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.is_running:
            self._on_cancel()
            event.ignore()
            return
        super().closeEvent(event)

    def _show_done(self, result: ExecutionResult) -> None:
        moved = len(result.moved)
        skipped = len(result.skipped)
        created = len(result.created_folders)
        self.progress_bar.setRange(0, max(1, moved))
        self.progress_bar.setValue(moved)
        self.status_label.setObjectName("statusSuccess")
        self.status_label.setText(
            f"整理完成：已移动 {moved} 个文件，跳过 {skipped} 个，新建文件夹 {created} 个。请确认结果。"
        )
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        if result.warning:
            self.detail_label.setText(result.warning)
        else:
            self.detail_label.setText(f"批次号：{result.batch_id}　|　批次日志已保存，可在原目录点击「撤销」。")
        self.cancel_btn.setVisible(False)
        self.done_btn.setVisible(True)
        self.done_btn.setDefault(True)
        self.start_btn.setVisible(False)

    def _show_error(self, exc: Exception) -> None:
        rolled = bool(getattr(exc, "rolled_back", False))
        failures = getattr(exc, "rollback_failures", []) or []
        message = f"执行失败：{exc}"
        if rolled and "回滚到原位置" not in message:
            message += " 本次已移动的文件已全部回滚。"
        self.status_label.setObjectName("statusError")
        self.status_label.setText(message)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

        if failures:
            detail = "；".join(f"{item.get('name', '')}（{item.get('reason', '')}）" for item in failures[:10])
            self.detail_label.setText("回滚未全部完成：" + detail)
        elif rolled:
            self.detail_label.setText("本次未生成可撤销批次，已移动文件已回到原位；新建的空文件夹按安全策略保留。")
        elif getattr(exc, "batch_id", None) is None:
            self.detail_label.setText("本次未开始移动文件（在目录校验、并发锁或日志前置检查阶段已停止）。")
        else:
            self.detail_label.setText("部分文件位置可能需要人工核对；如检测到未完成批次，可在主界面顶部继续恢复。")

        self.cancel_btn.setVisible(False)
        self.done_btn.setText("关闭")
        self.done_btn.setVisible(True)
