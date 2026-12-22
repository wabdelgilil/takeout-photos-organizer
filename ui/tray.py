from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


def create_app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    # Blue rounded background
    painter.setBrush(QColor("#2563EB"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)

    # Simple camera/photo frame glyph
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(14, 18, 36, 28, 5, 5)
    painter.setBrush(QColor("#2563EB"))
    painter.drawEllipse(25, 25, 14, 14)
    painter.setBrush(QColor("#FACC15"))
    painter.drawEllipse(28, 28, 8, 8)

    painter.end()
    return QIcon(pixmap)


class OrganizerTray(QSystemTrayIcon):
    def __init__(self, parent_window) -> None:
        super().__init__(create_app_icon(), parent_window)
        self.parent_window = parent_window
        self.setToolTip("منظم نسخ Google Photos الاحتياطية")

        menu = QMenu()
        menu.setLayoutDirection(Qt.RightToLeft)

        self.open_action = QAction("فتح الواجهة", menu)
        self.open_action.triggered.connect(self.parent_window.show_and_raise)

        self.run_now_action = QAction("تشغيل يدوي الآن", menu)
        self.run_now_action.triggered.connect(self.parent_window.trigger_manual_run)

        self.quit_action = QAction("خروج نهائي", menu)
        self.quit_action.triggered.connect(self.parent_window.force_quit)

        menu.addAction(self.open_action)
        menu.addAction(self.run_now_action)
        menu.addSeparator()
        menu.addAction(self.quit_action)

        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.parent_window.show_and_raise()

    def notify(self, title: str, message: str, is_error: bool = False) -> None:
        icon = QSystemTrayIcon.Critical if is_error else QSystemTrayIcon.Information
        self.showMessage(title, message, icon, 7000)
