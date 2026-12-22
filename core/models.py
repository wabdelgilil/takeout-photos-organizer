from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import List, Optional


class AppState(str, Enum):
    IDLE = "idle"
    WATCHING = "watching"
    WAITING_SYNC = "waiting_sync"
    WAITING_DRIVE = "waiting_drive"
    VERIFYING = "verifying"
    PROCESSING = "processing"
    PAUSED_LOW_SPACE = "paused_low_space"
    ERROR = "error"


STATE_LABELS_AR = {
    AppState.IDLE: "جاهز (في وضع الاستعداد)",
    AppState.WATCHING: "يراقب مجلد Takeout...",
    AppState.WAITING_SYNC: "بانتظار اكتمال مزامنة الملف...",
    AppState.WAITING_DRIVE: "بانتظار توصيل قرص الأرشيف الخارجي...",
    AppState.VERIFYING: "جاري التحقق من سلامة ملف ZIP...",
    AppState.PROCESSING: "جاري فك الضغط وتنظيم الصور والفيديوهات...",
    AppState.PAUSED_LOW_SPACE: "متوقف مؤقتًا: مساحة قرص الأرشيف منخفضة",
    AppState.ERROR: "حدث خطأ أثناء المعالجة",
}


@dataclass
class AppConfig:
    takeout_dir: str = ""
    archive_dir: str = ""
    metadata_folder_name: str = "_metadata_json"
    poll_interval_seconds: int = 30
    sync_stability_seconds: int = 15
    min_free_space_gb: float = 20.0
    start_with_windows: bool = False
    verify_zip_before_extract: bool = True
    fix_exif_dates: bool = True
    auto_watch: bool = True

    def is_configured(self) -> bool:
        return bool(self.takeout_dir.strip() and self.archive_dir.strip())


@dataclass
class BatchReport:
    zip_name: str
    zip_path: str
    zip_size_bytes: int
    dry_run: bool = False
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: Optional[str] = None
    status: str = "completed"  # completed | failed | dry_run
    new_photos: int = 0
    new_videos: int = 0
    duplicates_skipped: int = 0
    exif_fixed_count: int = 0
    json_saved_count: int = 0
    corrupt_or_missing_files: int = 0
    processed_bytes: int = 0
    error_message: str = ""
    warnings: List[str] = field(default_factory=list)
    dry_run_actions: List[str] = field(default_factory=list)

    @property
    def total_new_media(self) -> int:
        return self.new_photos + self.new_videos

    def format_arabic_summary(self) -> str:
        mode = " [وضع تجريبي Dry Run]" if self.dry_run else ""
        size_mb = self.processed_bytes / (1024 * 1024)
        lines = [
            f"تقرير معالجة الأرشيف{mode}: {self.zip_name}",
            f"الحالة: {'مكتمل بنجاح' if self.status in ('completed', 'dry_run') else 'فشل'}",
            f"- صور جديدة: {self.new_photos}",
            f"- فيديوهات جديدة: {self.new_videos}",
            f"- مكررات تم تخطيها: {self.duplicates_skipped}",
            f"- تواريخ EXIF تم إصلاحها: {self.exif_fixed_count}",
            f"- ملفات JSON محفوظة: {self.json_saved_count}",
            f"- ملفات ناقصة أو تالفة: {self.corrupt_or_missing_files}",
            f"- الحجم المعالج: {size_mb:.2f} ميجابايت",
        ]
        if self.error_message:
            lines.append(f"- الخطأ: {self.error_message}")
        return "\n".join(lines)


@dataclass
class ProgressEvent:
    state: AppState
    message: str
    zip_name: str = ""
    current_file: str = ""
    percent: float = 0.0
    processed_files: int = 0
    total_files: int = 0
