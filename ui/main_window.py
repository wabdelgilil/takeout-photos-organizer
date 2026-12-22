from __future__ import annotations

import threading
from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.config import ConfigManager, set_windows_autostart
from core.database import DatabaseManager
from core.models import AppConfig, AppState, BatchReport, ProgressEvent, STATE_LABELS_AR
from core.watcher import TakeoutOrchestrator, get_free_space_gb, is_archive_drive_available
from ui.styles import APP_STYLESHEET
from ui.tray import OrganizerTray, create_app_icon


class BridgeSignals(QObject):
    progress = Signal(object)  # ProgressEvent
    report = Signal(object)    # BatchReport
    alert = Signal(str, str)   # title, message
    manual_finished = Signal(list, bool)  # list[BatchReport], dry_run


class DryRunDialog(QDialog):
    def __init__(self, reports: List[BatchReport], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("نتائج التشغيل التجريبي (Dry Run)")
        self.resize(760, 520)
        self.setLayoutDirection(Qt.RightToLeft)

        layout = QVBoxLayout(self)
        info = QLabel("هذا عرض تجريبي لما سيفعله البرنامج دون نقل أو تعديل أو حذف أي ملف:")
        info.setWordWrap(True)
        layout.addWidget(info)

        text_box = QTextEdit()
        text_box.setReadOnly(True)
        if not reports:
            text_box.setPlainText("لا توجد ملفات ZIP جديدة غير معالجة في مجلد Takeout المحدد.")
        else:
            chunks = []
            for r in reports:
                chunks.append(r.format_arabic_summary())
                if r.dry_run_actions:
                    chunks.append("\nعينة من الإجراءات المتوقعة:")
                    chunks.extend(r.dry_run_actions)
                chunks.append("-" * 60)
            text_box.setPlainText("\n".join(chunks))
        layout.addWidget(text_box)

        close_btn = QPushButton("إغلاق")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignLeft)


class MainWindow(QMainWindow):
    def __init__(self, config_mgr: ConfigManager, db: DatabaseManager) -> None:
        super().__init__()
        self.config_mgr = config_mgr
        self.db = db
        self.config = self.config_mgr.load()
        self._quitting = False
        self._tray_notified_minimize = False
        self._manual_lock = threading.Lock()
        self._manual_running = False

        self.signals = BridgeSignals()
        self.signals.progress.connect(self._on_progress_ui)
        self.signals.report.connect(self._on_report_ui)
        self.signals.alert.connect(self._on_alert_ui)
        self.signals.manual_finished.connect(self._on_manual_finished)

        self.stop_event = threading.Event()
        self.orchestrator = TakeoutOrchestrator(
            db=self.db,
            config=self.config,
            on_progress=lambda ev: self.signals.progress.emit(ev),
            on_report=lambda rep: self.signals.report.emit(rep),
            on_alert=lambda t, m: self.signals.alert.emit(t, m),
            stop_event=self.stop_event,
        )

        self.setWindowTitle("منظم نسخ Google Photos الاحتياطية (Takeout)")
        self.setWindowIcon(create_app_icon())
        self.resize(980, 680)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet(APP_STYLESHEET)

        self._build_ui()
        self.tray = OrganizerTray(self)
        self.tray.show()

        self._load_settings_to_ui()
        self._refresh_stats_and_tables()

        # Start background watcher thread
        self.watch_thread = threading.Thread(target=self.orchestrator.watch_loop, daemon=True)
        self.watch_thread.start()

        # Periodic UI stats refresh
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self._refresh_drive_space_label)
        self.refresh_timer.start(10000)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(12)
        root.setContentsMargins(16, 16, 16, 16)

        # Header & Status
        header_box = QGroupBox("الحالة الحالية والتحكم")
        header_layout = QVBoxLayout(header_box)

        status_row = QHBoxLayout()
        self.status_badge = QLabel("الحالة: جاهز")
        self.status_badge.setStyleSheet(
            "background-color: #DBEAFE; color: #1E40AF; padding: 6px 14px; "
            "border-radius: 8px; font-weight: bold;"
        )
        self.status_detail = QLabel("جاهز للمراقبة والتشغيل.")
        self.status_detail.setWordWrap(True)
        status_row.addWidget(self.status_badge)
        status_row.addWidget(self.status_detail, stretch=1)
        header_layout.addLayout(status_row)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("0%")
        header_layout.addWidget(self.progress_bar)

        # Action buttons
        btn_row = QHBoxLayout()
        self.run_manual_btn = QPushButton("تشغيل يدوي الآن")
        self.run_manual_btn.clicked.connect(self.trigger_manual_run)

        self.dry_run_btn = QPushButton("تشغيل تجريبي (Dry Run)")
        self.dry_run_btn.setObjectName("secondaryBtn")
        self.dry_run_btn.clicked.connect(self.trigger_dry_run)

        self.stop_btn = QPushButton("إيقاف مؤقت")
        self.stop_btn.setObjectName("dangerBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.trigger_stop)

        btn_row.addWidget(self.run_manual_btn)
        btn_row.addWidget(self.dry_run_btn)
        btn_row.addWidget(self.stop_btn)
        btn_row.addStretch()
        header_layout.addLayout(btn_row)
        root.addWidget(header_box)

        # Stats Cards
        stats_row = QHBoxLayout()
        self.photos_card = self._make_stat_card("الصور المؤرشفة", "0")
        self.videos_card = self._make_stat_card("الفيديوهات المؤرشفة", "0")
        self.zips_card = self._make_stat_card("أرشيفات ZIP المكتملة", "0")
        self.space_card = self._make_stat_card("المساحة الحرة بقرص الأرشيف", "—")
        stats_row.addWidget(self.photos_card)
        stats_row.addWidget(self.videos_card)
        stats_row.addWidget(self.zips_card)
        stats_row.addWidget(self.space_card)
        root.addLayout(stats_row)

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_reports_tab(), "تقارير الدفعات")
        self.tabs.addTab(self._build_logs_tab(), "سجل الأخطاء والتنبيهات")
        self.tabs.addTab(self._build_settings_tab(), "الإعدادات")
        root.addWidget(self.tabs, stretch=1)

    def _make_stat_card(self, title: str, initial_val: str) -> QLabel:
        lbl = QLabel(f"<div style='color:#64748B;font-size:12px;'>{title}</div>"
                     f"<div style='color:#0F172A;font-size:18px;font-weight:bold;'>{initial_val}</div>")
        lbl.setObjectName("statCard")
        lbl.setProperty("cardTitle", title)
        lbl.setAlignment(Qt.AlignCenter)
        return lbl

    def _set_stat_card(self, card: QLabel, value: str) -> None:
        title = card.property("cardTitle")
        card.setText(
            f"<div style='color:#64748B;font-size:12px;'>{title}</div>"
            f"<div style='color:#0F172A;font-size:18px;font-weight:bold;'>{value}</div>"
        )

    def _build_reports_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        self.reports_table = QTableWidget(0, 8)
        self.reports_table.setHorizontalHeaderLabels([
            "ملف ZIP", "الحالة", "صور جديدة", "فيديوهات جديدة",
            "مكررات متخطاة", "إصلاح EXIF", "ملفات تالفة", "التاريخ"
        ])
        self.reports_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.reports_table.setAlternatingRowColors(True)
        self.reports_table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.reports_table)
        return w

    def _build_logs_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        self.logs_view = QTextEdit()
        self.logs_view.setReadOnly(True)
        layout.addWidget(self.logs_view)

        refresh_btn = QPushButton("تحديث السجل")
        refresh_btn.setObjectName("neutralBtn")
        refresh_btn.clicked.connect(self._refresh_stats_and_tables)
        layout.addWidget(refresh_btn, alignment=Qt.AlignLeft)
        return w

    def _build_settings_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        # Takeout folder
        self.takeout_edit = QLineEdit()
        takeout_browse = QPushButton("استعراض...")
        takeout_browse.setObjectName("neutralBtn")
        takeout_browse.clicked.connect(lambda: self._browse_folder(self.takeout_edit, "اختر مجلد Google Takeout المحلي"))
        t_row = QHBoxLayout()
        t_row.addWidget(self.takeout_edit)
        t_row.addWidget(takeout_browse)
        form.addRow("مجلد Takeout المحلي (المتزامن من Drive):", t_row)

        # Archive folder
        self.archive_edit = QLineEdit()
        archive_browse = QPushButton("استعراض...")
        archive_browse.setObjectName("neutralBtn")
        archive_browse.clicked.connect(lambda: self._browse_folder(self.archive_edit, "اختر مجلد الأرشيف النهائي على القرص الخارجي"))
        a_row = QHBoxLayout()
        a_row.addWidget(self.archive_edit)
        a_row.addWidget(archive_browse)
        form.addRow("قرص ومجلد الأرشيف النهائي:", a_row)

        self.meta_folder_edit = QLineEdit()
        form.addRow("اسم مجلد ملفات JSON المنفصل:", self.meta_folder_edit)

        self.poll_spin = QSpinBox()
        self.poll_spin.setRange(5, 3600)
        form.addRow("فترة فحص المجلد (ثانية):", self.poll_spin)

        self.stability_spin = QSpinBox()
        self.stability_spin.setRange(0, 600)
        form.addRow("مهلة استقرار المزامنة قبل المعالجة (ثانية):", self.stability_spin)

        self.min_space_spin = QDoubleSpinBox()
        self.min_space_spin.setRange(1.0, 2000.0)
        self.min_space_spin.setDecimals(1)
        form.addRow("تنبيه انخفاض المساحة الحرة عند أقل من (GB):", self.min_space_spin)

        self.verify_chk = QCheckBox("التحقق من سلامة كل ملف ZIP قبل فك الضغط")
        self.fix_exif_chk = QCheckBox("إصلاح تاريخ EXIF من ملفات JSON المرافقة")
        self.autowatch_chk = QCheckBox("مراقبة مجلد Takeout تلقائيًا في الخلفية")
        self.autostart_chk = QCheckBox("بدء التشغيل تلقائيًا مع Windows")

        layout.addLayout(form)
        layout.addWidget(self.verify_chk)
        layout.addWidget(self.fix_exif_chk)
        layout.addWidget(self.autowatch_chk)
        layout.addWidget(self.autostart_chk)

        save_btn = QPushButton("حفظ الإعدادات")
        save_btn.clicked.connect(self._save_settings_from_ui)
        layout.addWidget(save_btn, alignment=Qt.AlignLeft)
        layout.addStretch()
        return w

    def _browse_folder(self, target_edit: QLineEdit, title: str) -> None:
        folder = QFileDialog.getExistingDirectory(self, title, target_edit.text() or str(Path.home()))
        if folder:
            target_edit.setText(folder)

    def _load_settings_to_ui(self) -> None:
        self.takeout_edit.setText(self.config.takeout_dir)
        self.archive_edit.setText(self.config.archive_dir)
        self.meta_folder_edit.setText(self.config.metadata_folder_name)
        self.poll_spin.setValue(self.config.poll_interval_seconds)
        self.stability_spin.setValue(self.config.sync_stability_seconds)
        self.min_space_spin.setValue(self.config.min_free_space_gb)
        self.verify_chk.setChecked(self.config.verify_zip_before_extract)
        self.fix_exif_chk.setChecked(self.config.fix_exif_dates)
        self.autowatch_chk.setChecked(self.config.auto_watch)
        self.autostart_chk.setChecked(self.config.start_with_windows)

    def _save_settings_from_ui(self) -> None:
        new_cfg = AppConfig(
            takeout_dir=self.takeout_edit.text().strip(),
            archive_dir=self.archive_edit.text().strip(),
            metadata_folder_name=self.meta_folder_edit.text().strip() or "_metadata_json",
            poll_interval_seconds=self.poll_spin.value(),
            sync_stability_seconds=self.stability_spin.value(),
            min_free_space_gb=self.min_space_spin.value(),
            verify_zip_before_extract=self.verify_chk.isChecked(),
            fix_exif_dates=self.fix_exif_chk.isChecked(),
            auto_watch=self.autowatch_chk.isChecked(),
            start_with_windows=self.autostart_chk.isChecked(),
        )
        self.config = new_cfg
        self.config_mgr.save(new_cfg)
        self.orchestrator.update_config(new_cfg)

        ok, msg = set_windows_autostart(new_cfg.start_with_windows)
        self._refresh_drive_space_label()
        if ok:
            QMessageBox.information(self, "تم الحفظ", f"تم حفظ الإعدادات بنجاح.\n{msg}")
        else:
            QMessageBox.warning(self, "تنبيه", f"تم حفظ الإعدادات ولكن:\n{msg}")

    def trigger_manual_run(self) -> None:
        self._start_run(dry_run=False)

    def trigger_dry_run(self) -> None:
        self._start_run(dry_run=True)

    def _start_run(self, dry_run: bool) -> None:
        with self._manual_lock:
            if self._manual_running:
                QMessageBox.information(self, "قيد التشغيل", "توجد عملية قيد التنفيذ حاليًا.")
                return
            self._manual_running = True

        self.stop_event.clear()
        self.run_manual_btn.setEnabled(False)
        self.dry_run_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

        def worker() -> None:
            try:
                reports = self.orchestrator.run_once(dry_run=dry_run)
            finally:
                self.signals.manual_finished.emit(reports, dry_run)

        threading.Thread(target=worker, daemon=True).start()

    def trigger_stop(self) -> None:
        self.stop_event.set()
        self.stop_btn.setEnabled(False)
        self.status_detail.setText("جاري إيقاف العملية الحالية بأمان...")

    def _on_manual_finished(self, reports: list, dry_run: bool) -> None:
        with self._manual_lock:
            self._manual_running = False
        self.run_manual_btn.setEnabled(True)
        self.dry_run_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self._refresh_stats_and_tables()
        if dry_run:
            dlg = DryRunDialog(reports, self)
            dlg.exec()

    def _on_progress_ui(self, ev: ProgressEvent) -> None:
        label = STATE_LABELS_AR.get(ev.state, ev.state.value)
        self.status_badge.setText(f"الحالة: {label}")

        color_map = {
            AppState.IDLE: ("#DCFCE7", "#166534"),
            AppState.WATCHING: ("#DBEAFE", "#1E40AF"),
            AppState.WAITING_SYNC: ("#FEF9C3", "#854D0E"),
            AppState.WAITING_DRIVE: ("#FFEDD5", "#9A3412"),
            AppState.VERIFYING: ("#E0E7FF", "#3730A3"),
            AppState.PROCESSING: ("#DBEAFE", "#1D4ED8"),
            AppState.PAUSED_LOW_SPACE: ("#FEE2E2", "#991B1B"),
            AppState.ERROR: ("#FEE2E2", "#991B1B"),
        }
        bg, fg = color_map.get(ev.state, ("#E2E8F0", "#1E293B"))
        self.status_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; padding: 6px 14px; "
            "border-radius: 8px; font-weight: bold;"
        )
        self.status_detail.setText(ev.message)
        if ev.percent > 0:
            self.progress_bar.setValue(int(ev.percent))
            self.progress_bar.setFormat(f"{ev.percent:.1f}%")
        elif ev.state == AppState.IDLE:
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("0%")

    def _on_report_ui(self, report: BatchReport) -> None:
        self._refresh_stats_and_tables()
        if not report.dry_run and report.status == "completed":
            self.tray.notify(
                "اكتملت معالجة الأرشيف",
                f"{report.zip_name}: {report.new_photos} صورة، {report.new_videos} فيديو، {report.duplicates_skipped} مكرر.",
            )

    def _on_alert_ui(self, title: str, message: str) -> None:
        self.tray.notify(title, message, is_error=True)

    def _refresh_drive_space_label(self) -> None:
        if not self.config.archive_dir.strip():
            self._set_stat_card(self.space_card, "غير محدد")
            return
        ok, _ = is_archive_drive_available(self.config.archive_dir)
        if not ok:
            self._set_stat_card(self.space_card, "القرص غير متصل")
            return
        free_gb = get_free_space_gb(self.config.archive_dir)
        if free_gb is not None:
            self._set_stat_card(self.space_card, f"{free_gb:.1f} GB")

    def _refresh_stats_and_tables(self) -> None:
        stats = self.db.get_stats()
        self._set_stat_card(self.photos_card, str(stats["photos"]))
        self._set_stat_card(self.videos_card, str(stats["videos"]))
        self._set_stat_card(self.zips_card, str(stats["completed_zips"]))
        self._refresh_drive_space_label()

        reports = self.db.get_recent_reports(50)
        self.reports_table.setRowCount(len(reports))
        for row_idx, r in enumerate(reports):
            status_ar = "مكتمل" if r["status"] == "completed" else "فشل"
            vals = [
                r["zip_name"],
                status_ar,
                str(r["new_photos"]),
                str(r["new_videos"]),
                str(r["duplicates_skipped"]),
                str(r["exif_fixed_count"]),
                str(r["corrupt_or_missing_files"]),
                r["finished_at"] or r["started_at"],
            ]
            for col_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignCenter)
                self.reports_table.setItem(row_idx, col_idx, item)

        logs = self.db.get_recent_logs(100)
        log_lines = [
            f"[{l['created_at']}] [{l['level']}] {('(' + l['zip_name'] + ') ') if l['zip_name'] else ''}{l['message']}"
            for l in logs
        ]
        self.logs_view.setPlainText("\n".join(log_lines))

    def show_and_raise(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def force_quit(self) -> None:
        self._quitting = True
        self.stop_event.set()
        self.tray.hide()
        self.close()

    def closeEvent(self, event) -> None:
        if not self._quitting and self.tray.isVisible():
            event.ignore()
            self.hide()
            if not self._tray_notified_minimize:
                self.tray.notify(
                    "البرنامج يعمل في الخلفية",
                    "تم تصغير البرنامج إلى شريط المهام وسيواصل مراقبة مجلد Takeout.",
                )
                self._tray_notified_minimize = True
            return
        self.stop_event.set()
        super().closeEvent(event)
