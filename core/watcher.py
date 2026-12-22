from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Set

from core.database import DatabaseManager
from core.models import AppConfig, AppState, BatchReport, ProgressEvent
from core.processor import ZipArchiveProcessor

TEMP_SUFFIXES = (".tmp", ".part", ".crdownload", ".gdownload", ".partial")


def is_archive_drive_available(archive_dir: str) -> tuple[bool, str]:
    if not archive_dir.strip():
        return False, "لم يتم تحديد مجلد الأرشيف النهائي."

    path = Path(archive_dir)
    # On Windows, if a drive letter like E:\ is specified, verify the drive root exists
    if path.drive:
        drive_root = Path(path.drive + "\\")
        if not drive_root.exists():
            return False, f"قرص الأرشيف ({path.drive}) غير متصل حاليًا."

    # Check if path or an existing ancestor is accessible
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent

    if not probe.exists():
        return False, f"مسار الأرشيف غير متاح حاليًا: {archive_dir}"

    try:
        shutil.disk_usage(probe)
    except OSError:
        return False, f"تعذر الوصول إلى قرص الأرشيف: {archive_dir}"

    return True, ""


def get_free_space_gb(archive_dir: str) -> Optional[float]:
    path = Path(archive_dir)
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    if not probe.exists():
        return None
    try:
        usage = shutil.disk_usage(probe)
        return usage.free / (1024 ** 3)
    except OSError:
        return None


def is_zip_sync_stable(
    zip_path: Path,
    stability_seconds: int,
    stop_event: threading.Event,
) -> bool:
    """Verify file size & mtime are stable and the file is not locked by Google Drive sync."""
    if not zip_path.exists() or not zip_path.is_file():
        return False
    name_lower = zip_path.name.lower()
    if name_lower.endswith(TEMP_SUFFIXES) or name_lower.startswith("~$"):
        return False

    try:
        st1 = zip_path.stat()
    except OSError:
        return False

    if st1.st_size <= 0:
        return False

    if stability_seconds > 0:
        deadline = time.monotonic() + stability_seconds
        while time.monotonic() < deadline:
            if stop_event.is_set():
                return False
            time.sleep(min(0.5, max(0.05, deadline - time.monotonic())))

        try:
            st2 = zip_path.stat()
        except OSError:
            return False

        if st1.st_size != st2.st_size or st1.st_mtime_ns != st2.st_mtime_ns:
            return False

    # Check read lock (especially important on Windows while Drive is writing)
    try:
        with open(zip_path, "rb") as f:
            f.read(1)
    except OSError:
        return False

    return True


class TakeoutOrchestrator:
    def __init__(
        self,
        db: DatabaseManager,
        config: AppConfig,
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
        on_report: Optional[Callable[[BatchReport], None]] = None,
        on_alert: Optional[Callable[[str, str], None]] = None,  # (title, message)
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        self.db = db
        self.config = config
        self.on_progress = on_progress
        self.on_report = on_report
        self.on_alert = on_alert
        self.stop_event = stop_event or threading.Event()

    def update_config(self, config: AppConfig) -> None:
        self.config = config

    def _emit(self, state: AppState, message: str, zip_name: str = "") -> None:
        if self.on_progress:
            self.on_progress(ProgressEvent(state=state, message=message, zip_name=zip_name))

    def _alert(self, title: str, message: str) -> None:
        if self.on_alert:
            self.on_alert(title, message)

    def discover_pending_zips(self) -> List[Path]:
        takeout_dir = Path(self.config.takeout_dir)
        if not takeout_dir.exists() or not takeout_dir.is_dir():
            return []

        candidates = sorted(
            (p for p in takeout_dir.iterdir() if p.is_file() and p.suffix.lower() == ".zip"),
            key=lambda p: p.name.lower(),
        )
        pending: List[Path] = []
        for p in candidates:
            try:
                st = p.stat()
            except OSError:
                continue
            if not self.db.is_zip_completed(p.name, st.st_size, st.st_mtime_ns):
                pending.append(p)
        return pending

    def run_once(self, dry_run: bool = False) -> List[BatchReport]:
        reports: List[BatchReport] = []
        if not self.config.is_configured():
            self._emit(AppState.ERROR, "يرجى تحديد مجلد Takeout ومجلد الأرشيف النهائي في الإعدادات.")
            return reports

        takeout_dir = Path(self.config.takeout_dir)
        if not takeout_dir.exists():
            self._emit(AppState.ERROR, f"مجلد Takeout غير موجود: {takeout_dir}")
            return reports

        if not dry_run:
            drive_ok, drive_msg = is_archive_drive_available(self.config.archive_dir)
            if not drive_ok:
                self._emit(AppState.WAITING_DRIVE, drive_msg)
                return reports

        pending_zips = self.discover_pending_zips()
        if not pending_zips:
            self._emit(AppState.IDLE, "لا توجد ملفات ZIP جديدة للمعالجة.")
            return reports

        processor = ZipArchiveProcessor(
            db=self.db,
            config=self.config,
            on_progress=self.on_progress,
            stop_event=self.stop_event,
        )
        dry_seen_hashes: Set[str] = set()

        for zip_path in pending_zips:
            if self.stop_event.is_set():
                break

            if not dry_run:
                drive_ok, drive_msg = is_archive_drive_available(self.config.archive_dir)
                if not drive_ok:
                    self._emit(AppState.WAITING_DRIVE, drive_msg)
                    break

                free_gb = get_free_space_gb(self.config.archive_dir)
                if free_gb is not None:
                    zip_gb = zip_path.stat().st_size / (1024 ** 3)
                    if free_gb < self.config.min_free_space_gb:
                        warn_msg = (
                            f"تنبيه: المساحة الحرة على قرص الأرشيف منخفضة ({free_gb:.1f} GB متبقية، "
                            f"الحد الأدنى المحدد {self.config.min_free_space_gb:.1f} GB)."
                        )
                        self.db.log_event("WARNING", warn_msg, zip_path.name)
                        self._alert("تنبيه امتلاء القرص", warn_msg)
                    if free_gb < max(1.0, zip_gb * 0.25):
                        err_msg = f"توقف مؤقت: المساحة الحرة ({free_gb:.1f} GB) غير كافية لاستخراج {zip_path.name}."
                        self._emit(AppState.PAUSED_LOW_SPACE, err_msg, zip_name=zip_path.name)
                        self.db.log_event("ERROR", err_msg, zip_path.name)
                        self._alert("توقف بسبب امتلاء القرص", err_msg)
                        break

            self._emit(
                AppState.WAITING_SYNC,
                f"التأكد من اكتمال مزامنة الملف: {zip_path.name}",
                zip_name=zip_path.name,
            )
            if not is_zip_sync_stable(zip_path, self.config.sync_stability_seconds, self.stop_event):
                if not self.stop_event.is_set():
                    self._emit(
                        AppState.WAITING_SYNC,
                        f"الملف {zip_path.name} لا يزال قيد المزامنة، سيتم المحاولة لاحقًا.",
                        zip_name=zip_path.name,
                    )
                continue

            report = processor.process_zip(
                zip_path,
                dry_run=dry_run,
                dry_run_seen_hashes=dry_seen_hashes if dry_run else None,
            )
            reports.append(report)
            if self.on_report:
                self.on_report(report)

            if report.status == "failed":
                self._alert("فشل معالجة أرشيف", f"{zip_path.name}: {report.error_message}")

        if not self.stop_event.is_set():
            self._emit(AppState.IDLE, "اكتملت دورة الفحص والمعالجة.")
        return reports

    def watch_loop(self) -> None:
        """Continuously watch Takeout folder and handle external drive absence calmly."""
        was_waiting_drive = False
        while not self.stop_event.is_set():
            if not self.config.is_configured():
                self._emit(AppState.IDLE, "بانتظار ضبط مجلد Takeout ومجلد الأرشيف في الإعدادات.")
            elif self.config.auto_watch:
                drive_ok, drive_msg = is_archive_drive_available(self.config.archive_dir)
                if not drive_ok:
                    if not was_waiting_drive:
                        self._emit(AppState.WAITING_DRIVE, drive_msg)
                        was_waiting_drive = True
                else:
                    if was_waiting_drive:
                        was_waiting_drive = False
                    self._emit(AppState.WATCHING, "يراقب مجلد Takeout بحثًا عن أرشيفات جديدة...")
                    self.run_once(dry_run=False)
            else:
                self._emit(AppState.IDLE, "المراقبة التلقائية متوقفة (التشغيل اليدوي متاح).")

            interval = max(5, int(self.config.poll_interval_seconds))
            for _ in range(interval * 2):
                if self.stop_event.is_set():
                    break
                time.sleep(0.5)
