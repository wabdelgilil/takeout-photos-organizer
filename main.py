from __future__ import annotations

import argparse
import sys
from pathlib import Path

from core.config import ConfigManager
from core.database import DatabaseManager
from core.models import AppConfig
from core.watcher import TakeoutOrchestrator


def run_cli(args: argparse.Namespace) -> int:
    cfg_mgr = ConfigManager(Path(args.app_data) if args.app_data else None)
    config = cfg_mgr.load()

    if args.takeout_dir or args.archive_dir:
        config = AppConfig(
            takeout_dir=args.takeout_dir or config.takeout_dir,
            archive_dir=args.archive_dir or config.archive_dir,
            metadata_folder_name=config.metadata_folder_name,
            poll_interval_seconds=config.poll_interval_seconds,
            sync_stability_seconds=args.stability if args.stability is not None else config.sync_stability_seconds,
            min_free_space_gb=config.min_free_space_gb,
            start_with_windows=config.start_with_windows,
            verify_zip_before_extract=config.verify_zip_before_extract,
            fix_exif_dates=config.fix_exif_dates,
            auto_watch=config.auto_watch,
        )

    db = DatabaseManager(cfg_mgr.db_path)
    orch = TakeoutOrchestrator(
        db=db,
        config=config,
        on_progress=lambda ev: print(f"[{ev.state.value}] {ev.message}"),
        on_alert=lambda t, m: print(f"[ALERT] {t}: {m}"),
    )
    reports = orch.run_once(dry_run=args.dry_run)
    for r in reports:
        print("\n" + r.format_arabic_summary())
        if args.dry_run and r.dry_run_actions:
            print("\nالإجراءات المتوقعة:")
            for act in r.dry_run_actions:
                print("  " + act)
    return 0


def run_gui(minimized: bool = False) -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.RightToLeft)
    app.setQuitOnLastWindowClosed(False)

    cfg_mgr = ConfigManager()
    db = DatabaseManager(cfg_mgr.db_path)
    win = MainWindow(cfg_mgr, db)
    if not minimized:
        win.show()
    return app.exec()


def main() -> int:
    parser = argparse.ArgumentParser(description="منظم نسخ Google Photos الاحتياطية (Takeout)")
    parser.add_argument("--cli", action="store_true", help="تشغيل عبر سطر الأوامر بدون واجهة")
    parser.add_argument("--dry-run", action="store_true", help="تشغيل تجريبي بدون نقل أو تعديل ملفات")
    parser.add_argument("--takeout-dir", type=str, default="", help="مسار مجلد Takeout المحلي")
    parser.add_argument("--archive-dir", type=str, default="", help="مسار مجلد الأرشيف النهائي")
    parser.add_argument("--app-data", type=str, default="", help="مسار مجلد بيانات البرنامج")
    parser.add_argument("--stability", type=int, default=None, help="مهلة استقرار المزامنة بالثواني")
    parser.add_argument("--minimized", action="store_true", help="بدء التشغيل مصغرًا في شريط المهام")

    args = parser.parse_args()
    if args.cli or args.dry_run:
        return run_cli(args)
    return run_gui(minimized=args.minimized)


if __name__ == "__main__":
    raise SystemExit(main())
