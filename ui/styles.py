APP_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #F5F7FA;
    font-family: "Segoe UI", "Tahoma", "Arial", sans-serif;
    font-size: 13px;
    color: #1E293B;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    margin-top: 12px;
    padding: 14px 12px 12px 12px;
    font-weight: bold;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top right;
    padding: 0 8px;
    color: #0F172A;
}

QPushButton {
    background-color: #2563EB;
    color: #FFFFFF;
    border: none;
    border-radius: 7px;
    padding: 8px 16px;
    font-weight: bold;
}

QPushButton:hover {
    background-color: #1D4ED8;
}

QPushButton:disabled {
    background-color: #94A3B8;
}

QPushButton#secondaryBtn {
    background-color: #0EA5E9;
}

QPushButton#secondaryBtn:hover {
    background-color: #0284C7;
}

QPushButton#dangerBtn {
    background-color: #DC2626;
}

QPushButton#dangerBtn:hover {
    background-color: #B91C1C;
}

QPushButton#neutralBtn {
    background-color: #E2E8F0;
    color: #1E293B;
}

QPushButton#neutralBtn:hover {
    background-color: #CBD5E1;
}

QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 10px;
    color: #0F172A;
}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid #2563EB;
}

QTabWidget::pane {
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    background-color: #FFFFFF;
    padding: 8px;
}

QTabBar::tab {
    background-color: #E2E8F0;
    color: #334155;
    padding: 8px 18px;
    margin-left: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: bold;
}

QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #2563EB;
    border: 1px solid #E2E8F0;
    border-bottom: none;
}

QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    background-color: #E2E8F0;
    text-align: center;
    height: 20px;
    font-weight: bold;
    color: #0F172A;
}

QProgressBar::chunk {
    background-color: #16A34A;
    border-radius: 5px;
}

QTableWidget {
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    gridline-color: #F1F5F9;
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
}

QHeaderView::section {
    background-color: #F1F5F9;
    color: #0F172A;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #CBD5E1;
    font-weight: bold;
}

QTextEdit {
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "Consolas", "Courier New", monospace;
    font-size: 12px;
    padding: 8px;
}

QLabel#statCard {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    padding: 10px 14px;
}
"""
