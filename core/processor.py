from __future__ import annotations

import hashlib
import io
import os
import posixpath
import threading
import uuid
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, Set

import piexif
from PIL import Image

from core.database import DatabaseManager
from core.metadata import (
    EXIF_READABLE_EXTENSIONS,
    EXIF_WRITABLE_EXTENSIONS,
    _parse_exif_str,
    build_json_index,
    classify_media,
    find_matching_json,
    parse_takeout_json_timestamp,
    read_exif_datetime_from_file,
    resolve_and_fix_metadata,
    set_file_timestamps,
)
from core.models import AppConfig, AppState, BatchReport, ProgressEvent

CHUNK_SIZE = 2 * 1024 * 1024  # 2 MB streaming buffer


def _safe_filename(name: str) -> str:
    """Sanitize a filename for Windows/Linux filesystems."""
    invalid = '<>:"/\\|?*'
    cleaned = "".join("_" if c in invalid or ord(c) < 32 else c for c in name).strip()
    return cleaned or "unnamed_file"


def _unique_dest_path(target_dir: Path, filename: str, sha256_prefix: str) -> Path:
    candidate = target_dir / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    ext = Path(filename).suffix
    hashed = target_dir / f"{stem}_{sha256_prefix}{ext}"
    if not hashed.exists():
        return hashed
    counter = 1
    while True:
        numbered = target_dir / f"{stem}_{sha256_prefix}_{counter}{ext}"
        if not numbered.exists():
            return numbered
        counter += 1


def _read_exif_from_bytes(data: bytes, ext: str) -> Optional[datetime]:
    if ext not in EXIF_READABLE_EXTENSIONS:
        return None
    if ext in EXIF_WRITABLE_EXTENSIONS:
        try:
            exif_dict = piexif.load(data)
            for ifd_name, tag in (
                ("Exif", piexif.ExifIFD.DateTimeOriginal),
                ("Exif", piexif.ExifIFD.DateTimeDigitized),
                ("0th", piexif.ImageIFD.DateTime),
            ):
                dt = _parse_exif_str(exif_dict.get(ifd_name, {}).get(tag))
                if dt:
                    return dt
        except Exception:
            pass
    try:
        with Image.open(io.BytesIO(data)) as img:
            exif = img.getexif()
            if exif:
                for tag_id in (36867, 36868, 306):
                    dt = _parse_exif_str(exif.get(tag_id))
                    if dt:
                        return dt
    except Exception:
        pass
    return None


class ZipArchiveProcessor:
    def __init__(
        self,
        db: DatabaseManager,
        config: AppConfig,
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        self.db = db
        self.config = config
        self.on_progress = on_progress
        self.stop_event = stop_event or threading.Event()

    def _emit(
        self,
        state: AppState,
        message: str,
        zip_name: str = "",
        current_file: str = "",
        percent: float = 0.0,
        processed_files: int = 0,
        total_files: int = 0,
    ) -> None:
        if self.on_progress:
            self.on_progress(
                ProgressEvent(
                    state=state,
                    message=message,
                    zip_name=zip_name,
                    current_file=current_file,
                    percent=percent,
                    processed_files=processed_files,
                    total_files=total_files,
                )
            )

    def verify_zip_integrity(self, zip_path: Path) -> tuple[bool, str]:
        """Stream-verify every entry CRC in the ZIP without extracting to Temp."""
        zip_name = zip_path.name
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                total_bytes = sum(max(i.file_size, 1) for i in infos) or 1
                checked_bytes = 0

                for idx, info in enumerate(infos, start=1):
                    if self.stop_event.is_set():
                        return False, "تم إيقاف التحقق بناءً على طلب المستخدم."
                    try:
                        with zf.open(info, "r") as f:
                            while True:
                                chunk = f.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                checked_bytes += len(chunk)
                        pct = min(100.0, (checked_bytes / total_bytes) * 100.0)
                        if idx % 20 == 0 or idx == len(infos):
                            self._emit(
                                AppState.VERIFYING,
                                f"التحقق من سلامة {zip_name} ({pct:.1f}%)",
                                zip_name=zip_name,
                                current_file=info.filename,
                                percent=pct,
                                processed_files=idx,
                                total_files=len(infos),
                            )
                    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
                        return False, f"ملف تالف داخل الأرشيف ({info.filename}): {exc}"
            return True, ""
        except (zipfile.BadZipFile, OSError, EOFError) as exc:
            return False, f"ملف ZIP غير صالح أو تالف ({zip_name}): {exc}"

    def process_zip(
        self,
        zip_path: Path,
        dry_run: bool = False,
        dry_run_seen_hashes: Optional[Set[str]] = None,
    ) -> BatchReport:
        stat = zip_path.stat()
        report = BatchReport(
            zip_name=zip_path.name,
            zip_path=str(zip_path),
            zip_size_bytes=stat.st_size,
            dry_run=dry_run,
            status="dry_run" if dry_run else "completed",
        )

        if not dry_run:
            self.db.mark_zip_started(str(zip_path), zip_path.name, stat.st_size, stat.st_mtime_ns)

        try:
            # 1. Integrity verification
            if self.config.verify_zip_before_extract:
                self._emit(
                    AppState.VERIFYING,
                    f"جاري فحص سلامة الأرشيف: {zip_path.name}",
                    zip_name=zip_path.name,
                )
                ok, err = self.verify_zip_integrity(zip_path)
                if not ok:
                    report.status = "failed"
                    report.error_message = err
                    report.corrupt_or_missing_files += 1
                    report.finished_at = datetime.now().isoformat(timespec="seconds")
                    if not dry_run:
                        self.db.mark_zip_finished(zip_path.name, stat.st_size, stat.st_mtime_ns, "failed", err)
                        self.db.log_event("ERROR", err, zip_path.name)
                        self.db.save_batch_report(report)
                    return report

            archive_root = Path(self.config.archive_dir)
            staging_dir = archive_root / ".staging"
            metadata_root = archive_root / self.config.metadata_folder_name
            if not dry_run:
                archive_root.mkdir(parents=True, exist_ok=True)
                staging_dir.mkdir(parents=True, exist_ok=True)
                metadata_root.mkdir(parents=True, exist_ok=True)

            seen_dry = dry_run_seen_hashes if dry_run_seen_hashes is not None else set()

            with zipfile.ZipFile(zip_path, "r") as zf:
                namelist = zf.namelist()
                json_index = build_json_index(namelist)
                media_infos = [
                    info for info in zf.infolist()
                    if not info.is_dir() and classify_media(info.filename) is not None
                ]
                total_media = len(media_infos)

                for idx, info in enumerate(media_infos, start=1):
                    if self.stop_event.is_set():
                        report.status = "failed"
                        report.error_message = "تم إيقاف المعالجة مؤقتًا."
                        break

                    media_type = classify_media(info.filename) or "photo"
                    raw_basename = posixpath.basename(info.filename)
                    safe_name = _safe_filename(raw_basename)
                    pct = (idx / total_media * 100.0) if total_media else 100.0

                    self._emit(
                        AppState.PROCESSING,
                        f"معالجة {raw_basename} ({idx}/{total_media})",
                        zip_name=zip_path.name,
                        current_file=raw_basename,
                        percent=pct,
                        processed_files=idx,
                        total_files=total_media,
                    )

                    # Stream-hash directly from ZIP without writing to disk
                    hasher = hashlib.sha256()
                    entry_bytes = 0
                    try:
                        with zf.open(info, "r") as src:
                            while True:
                                chunk = src.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                hasher.update(chunk)
                                entry_bytes += len(chunk)
                    except Exception as exc:
                        report.corrupt_or_missing_files += 1
                        msg = f"تعذر قراءة الملف {info.filename}: {exc}"
                        report.warnings.append(msg)
                        if not dry_run:
                            self.db.log_event("WARNING", msg, zip_path.name)
                        continue

                    sha256 = hasher.hexdigest()
                    report.processed_bytes += entry_bytes

                    # Deduplication check
                    is_dup = self.db.has_media_hash(sha256) or (dry_run and sha256 in seen_dry)
                    if is_dup:
                        report.duplicates_skipped += 1
                        if dry_run and len(report.dry_run_actions) < 200:
                            report.dry_run_actions.append(f"[تخطي مكرر] {info.filename}")
                        continue

                    if dry_run:
                        seen_dry.add(sha256)

                    # Match Takeout JSON sidecar
                    json_entry = find_matching_json(info.filename, json_index)
                    json_bytes: Optional[bytes] = None
                    json_dt: Optional[datetime] = None
                    if json_entry:
                        try:
                            json_bytes = zf.read(json_entry)
                            json_dt = parse_takeout_json_timestamp(json_bytes)
                        except Exception as exc:
                            msg = f"تعذر قراءة ملف JSON المرافق ({json_entry}): {exc}"
                            report.warnings.append(msg)

                    try:
                        zip_dt = datetime(*info.date_time)
                    except Exception:
                        zip_dt = None

                    if dry_run:
                        exif_dt: Optional[datetime] = None
                        ext = Path(safe_name).suffix.lower()
                        if ext in EXIF_READABLE_EXTENSIONS and entry_bytes <= 50 * 1024 * 1024:
                            try:
                                exif_dt = _read_exif_from_bytes(zf.read(info), ext)
                            except Exception:
                                exif_dt = None

                        resolved_dt, exif_would_fix = resolve_and_fix_metadata(
                            extracted_file=Path(safe_name),
                            json_dt=json_dt,
                            exif_dt=exif_dt,
                            zip_entry_dt=zip_dt,
                            fix_exif=self.config.fix_exif_dates,
                            dry_run=True,
                        )
                        ym = resolved_dt.strftime("%Y/%m") if resolved_dt else "0000/00"
                        if media_type == "photo":
                            report.new_photos += 1
                        else:
                            report.new_videos += 1
                        if exif_would_fix:
                            report.exif_fixed_count += 1
                        if json_entry:
                            report.json_saved_count += 1
                        if len(report.dry_run_actions) < 200:
                            fix_note = " + إصلاح EXIF" if exif_would_fix else ""
                            json_note = " + حفظ JSON" if json_entry else ""
                            report.dry_run_actions.append(
                                f"[استخراج] {info.filename} -> {ym}/{safe_name}{fix_note}{json_note}"
                            )
                        continue

                    # Live extraction: stream directly to staging inside destination drive (NOT system Temp)
                    staged_path = staging_dir / f".tmp_{uuid.uuid4().hex}_{safe_name}"
                    try:
                        with zf.open(info, "r") as src, open(staged_path, "wb") as dst:
                            while True:
                                chunk = src.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                dst.write(chunk)

                        exif_dt = read_exif_datetime_from_file(staged_path)
                        resolved_dt, exif_fixed = resolve_and_fix_metadata(
                            extracted_file=staged_path,
                            json_dt=json_dt,
                            exif_dt=exif_dt,
                            zip_entry_dt=zip_dt,
                            fix_exif=self.config.fix_exif_dates,
                            dry_run=False,
                        )

                        if resolved_dt is not None:
                            set_file_timestamps(staged_path, resolved_dt)
                            year_str = f"{resolved_dt.year:04d}"
                            month_str = f"{resolved_dt.month:02d}"
                        else:
                            year_str, month_str = "0000", "00"

                        target_dir = archive_root / year_str / month_str
                        target_dir.mkdir(parents=True, exist_ok=True)
                        final_path = _unique_dest_path(target_dir, safe_name, sha256[:8])
                        os.replace(staged_path, final_path)

                        # Save JSON sidecar to separate metadata folder
                        if json_entry and json_bytes is not None:
                            meta_dir = metadata_root / year_str / month_str
                            meta_dir.mkdir(parents=True, exist_ok=True)
                            json_safe_name = _safe_filename(posixpath.basename(json_entry))
                            meta_target = meta_dir / json_safe_name
                            if not meta_target.exists():
                                meta_tmp = meta_dir / f".tmp_{uuid.uuid4().hex}.json"
                                meta_tmp.write_bytes(json_bytes)
                                os.replace(meta_tmp, meta_target)
                            report.json_saved_count += 1

                        rel_path = f"{year_str}/{month_str}/{final_path.name}"
                        taken_iso = resolved_dt.isoformat(timespec="seconds") if resolved_dt else None
                        self.db.record_media_file(
                            sha256=sha256,
                            file_size=entry_bytes,
                            media_type=media_type,
                            dest_rel_path=rel_path,
                            taken_at=taken_iso,
                            source_zip=zip_path.name,
                            source_entry=info.filename,
                            exif_fixed=exif_fixed,
                        )

                        if media_type == "photo":
                            report.new_photos += 1
                        else:
                            report.new_videos += 1
                        if exif_fixed:
                            report.exif_fixed_count += 1

                    except Exception as exc:
                        if staged_path.exists():
                            try:
                                staged_path.unlink()
                            except OSError:
                                pass
                        report.corrupt_or_missing_files += 1
                        msg = f"فشل استخراج {info.filename}: {exc}"
                        report.warnings.append(msg)
                        self.db.log_event("ERROR", msg, zip_path.name)

            # Clean empty staging dir
            if not dry_run and staging_dir.exists():
                try:
                    if not any(staging_dir.iterdir()):
                        staging_dir.rmdir()
                except OSError:
                    pass

            report.finished_at = datetime.now().isoformat(timespec="seconds")
            if not dry_run:
                final_status = "completed" if report.status == "completed" else "failed"
                self.db.mark_zip_finished(
                    zip_path.name, stat.st_size, stat.st_mtime_ns, final_status, report.error_message
                )
                self.db.save_batch_report(report)
                self.db.log_event("INFO", report.format_arabic_summary(), zip_path.name)
            return report

        except Exception as exc:
            report.status = "failed"
            report.error_message = str(exc)
            report.finished_at = datetime.now().isoformat(timespec="seconds")
            if not dry_run:
                self.db.mark_zip_finished(zip_path.name, stat.st_size, stat.st_mtime_ns, "failed", str(exc))
                self.db.log_event("ERROR", f"خطأ عام أثناء معالجة {zip_path.name}: {exc}", zip_path.name)
                self.db.save_batch_report(report)
            return report
