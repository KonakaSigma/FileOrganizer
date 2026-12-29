"""统一的界面样式表（浅色、克制的桌面工具风格）。"""

APP_STYLE = """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: 13px;
    color: #1F2933;
}
QMainWindow, QDialog { background-color: #F3F6FA; }
QFrame#card {
    background-color: #FFFFFF;
    border: 1px solid #DCE3EC;
    border-radius: 10px;
}
QFrame#metric {
    background-color: #F7F9FC;
    border: 1px solid #E1E8F0;
    border-radius: 8px;
}
QFrame#recoveryBanner {
    background-color: #FFF7E6;
    border: 1px solid #E8B95B;
    border-radius: 8px;
}
QLabel#recoveryText { color: #7A4D00; font-size: 12px; }
QLabel#appTitle { font-size: 20px; font-weight: 700; color: #2F4F7F; }
QLabel#appSubtitle { font-size: 12px; color: #6B7785; }
QLabel#sectionTitle { font-size: 13px; font-weight: 700; color: #2F4F7F; }
QLabel#hint { font-size: 12px; color: #6B7785; }
QLabel#metricValue { font-size: 20px; font-weight: 700; color: #2F4F7F; }
QLabel#metricCaption { font-size: 12px; color: #6B7785; }
QLabel#statusText { font-size: 13px; color: #1F2933; }
QLabel#statusError { font-size: 13px; color: #A33327; font-weight: 600; }
QLabel#statusSuccess { font-size: 13px; color: #216E4E; font-weight: 600; }
QLineEdit#pathEdit {
    background-color: #F7F9FC;
    border: 1px solid #DCE3EC;
    border-radius: 6px;
    padding: 7px 10px;
    color: #1F2933;
}
QLineEdit#pathEdit[rejected="true"] {
    border-color: #D98C84;
    background-color: #FDF3F1;
    color: #A33327;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #C7D2E0;
    border-radius: 6px;
    padding: 7px 18px;
    color: #1F2933;
}
QPushButton:hover { background-color: #EEF3F9; border-color: #9FB3CC; }
QPushButton:pressed { background-color: #E1EAF5; }
QPushButton:disabled { background-color: #F1F4F8; border-color: #DFE5EC; color: #A3AEBB; }
QPushButton#primaryButton {
    background-color: #2F4F7F;
    border-color: #2F4F7F;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton#primaryButton:hover { background-color: #3A5F96; }
QPushButton#primaryButton:pressed { background-color: #274269; }
QPushButton#primaryButton:disabled { background-color: #B8C5D8; border-color: #B8C5D8; color: #F2F5F9; }
QPushButton#dangerButton {
    background-color: #FFFFFF;
    border-color: #D98C84;
    color: #A33327;
}
QPushButton#dangerButton:hover { background-color: #FDF0EE; border-color: #C96C62; }
QPushButton#dangerButton:disabled { background-color: #F1F4F8; border-color: #DFE5EC; color: #A3AEBB; }
QRadioButton, QCheckBox { spacing: 8px; color: #1F2933; }
QTableWidget, QTreeWidget {
    background-color: #FFFFFF;
    border: 1px solid #DCE3EC;
    border-radius: 8px;
    gridline-color: #E8EDF3;
    selection-background-color: #DCE8F7;
    selection-color: #1F2933;
    alternate-background-color: #F8FAFC;
}
QHeaderView::section {
    background-color: #E9EFF6;
    color: #2F4F7F;
    font-weight: 600;
    border: none;
    border-bottom: 1px solid #DCE3EC;
    border-right: 1px solid #E3E9F0;
    padding: 6px 8px;
}
QTableWidget::item, QTreeWidget::item { padding: 5px 6px; }
QProgressBar {
    border: 1px solid #DCE3EC;
    border-radius: 6px;
    background-color: #F1F4F8;
    text-align: center;
    color: #1F2933;
    min-height: 20px;
}
QProgressBar::chunk { background-color: #2F4F7F; border-radius: 5px; }
QStatusBar { background-color: #FFFFFF; border-top: 1px solid #DCE3EC; color: #5B6572; }
QStatusBar QLabel { color: #5B6572; font-size: 12px; }
QMessageBox { background-color: #FFFFFF; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #C7D2E0; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
"""
