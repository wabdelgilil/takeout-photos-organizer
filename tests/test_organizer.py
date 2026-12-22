from __future__ import annotations

import threading
import zipfile
from datetime import datetime
from pathlib import Path

import piexif

from core.config import ConfigManager
from core.database import DatabaseManager
from core.metadata import read_exif_datetime_from_file
from core.models import AppConfig
from core.watcher import TakeoutOrchestrator, is_archive_drive_available, is_zip_sync_stable
from tests.create_sample_zip import _make_jpeg_bytes, _make_json_bytes, create_sample_takeout_zip


def _setup_env(tmp_path: Path):
    takeout_dir = tmp_path / "TakeoutSync"
    archive_dir = tmp_path / "ExternalDrive" / "GooglePhotosArchive"
    app_data = tmp_path / "AppData"
    takeout_dir.mkdir(parents=True, exist_ok=True)

    cfg_mgr = ConfigManager(app_data)
    cfg = AppConfig(
        takeout_dir=str(takeout_dir),
        archive_dir=str(archive_dir),
        sync_stability_seconds=0,
        verify_zip_before_extract=True,
        fix_exif_dates=True,
    )
    cfg_mgr.save(cfg)
    db = DatabaseManager(cfg_mgr.db_path)
    orch = TakeoutOrchestrator(db=db, config=cfg)
    return takeout_dir, archive_dir, db, orch


def test_dry_run_does_not_modify_filesystem_or_db(tmp_path: Path) -> None:
    takeout_dir, archive_dir, db, orch = _setup_env(tmp_path)
    zip1 = takeout_dir / "takeout-20261222-001.zip"
    create_sample_takeout_zip(zip1)

    reports = orch.run_once(dry_run=True)
    assert len(reports) == 1
    r = reports[0]
    assert r.dry_run is True
    assert r.status == "dry_run"
    assert r.new_photos == 2
    assert r.new_videos == 1
    assert r.duplicates_skipped == 1
    assert r.exif_fixed_count == 2
    assert r.json_saved_count == 3
    assert r.corrupt_or_missing_files == 0

    # Ensure nothing was written to archive_dir or SQLite
    assert not archive_dir.exists()
    assert db.get_stats()["total_media"] == 0
    assert db.get_stats()["completed_zips"] == 0
    assert zip1.exists()


def test_live_extraction_exif_fix_dedup_and_metadata_separation(tmp_path: Path) -> None:
    takeout_dir, archive_dir, db, orch = _setup_env(tmp_path)
    zip1 = takeout_dir / "takeout-20261222-001.zip"
    create_sample_takeout_zip(zip1)

    reports = orch.run_once(dry_run=False)
    assert len(reports) == 1
    r = reports[0]
    assert r.status == "completed"
    assert r.new_photos == 2
    assert r.new_videos == 1
    assert r.duplicates_skipped == 1
    assert r.exif_fixed_count == 2

    # Original ZIP must still exist (non-destructive)
    assert zip1.exists()

    # Verify YYYY/MM organization
    p1 = archive_dir / "2022" / "05" / "IMG_2022_no_exif.jpg"
    p2 = archive_dir / "2023" / "11" / "IMG_2023_wrong_exif.jpg"
    v1 = archive_dir / "2024" / "02" / "VID_2024.mp4"
    assert p1.exists()
    assert p2.exists()
    assert v1.exists()

    # Duplicate album photo must NOT exist
    assert not (archive_dir / "2022" / "05" / "COPY_OF_IMG_2022.jpg").exists()

    # Verify EXIF dates were fixed
    assert read_exif_datetime_from_file(p1) == datetime(2022, 5, 14, 10, 30, 0)
    assert read_exif_datetime_from_file(p2) == datetime(2023, 11, 20, 15, 45, 0)

    # Verify JSONs are in separate _metadata_json folder, not in media folders
    assert not list((archive_dir / "2022" / "05").glob("*.json"))
    assert (archive_dir / "_metadata_json" / "2022" / "05" / "IMG_2022_no_exif.jpg.json").exists()
    assert (archive_dir / "_metadata_json" / "2023" / "11" / "IMG_2023_wrong_exif.jpg.supplemental-metadata.json").exists()
    assert (archive_dir / "_metadata_json" / "2024" / "02" / "VID_2024.mp4.json").exists()

    # Re-running should skip already completed ZIP
    assert orch.run_once(dry_run=False) == []


def test_incremental_second_zip_deduplication(tmp_path: Path) -> None:
    takeout_dir, archive_dir, db, orch = _setup_env(tmp_path)
    zip1 = takeout_dir / "takeout-batch1.zip"
    create_sample_takeout_zip(zip1)
    orch.run_once(dry_run=False)

    # Second incremental ZIP with 1 duplicate from batch1 + 1 brand new photo
    zip2 = takeout_dir / "takeout-batch2.zip"
    dup_photo = _make_jpeg_bytes((200, 40, 40), exif_dt=None)
    new_photo = _make_jpeg_bytes((30, 90, 220), exif_dt="2025:07:04 12:00:00")
    with zipfile.ZipFile(zip2, "w") as zf:
        zf.writestr("Takeout/Google Photos/Photos from 2022/RENAMED_DUP.jpg", dup_photo)
        zf.writestr("Takeout/Google Photos/Photos from 2025/NEW_2025.jpg", new_photo)
        zf.writestr(
            "Takeout/Google Photos/Photos from 2025/NEW_2025.jpg.json",
            _make_json_bytes("NEW_2025.jpg", datetime(2025, 7, 4, 12, 0, 0)),
        )

    reports2 = orch.run_once(dry_run=False)
    assert len(reports2) == 1
    r2 = reports2[0]
    assert r2.new_photos == 1
    assert r2.duplicates_skipped == 1
    assert (archive_dir / "2025" / "07" / "NEW_2025.jpg").exists()
    assert db.get_stats()["total_media"] == 4


def test_corrupt_zip_detection(tmp_path: Path) -> None:
    takeout_dir, archive_dir, db, orch = _setup_env(tmp_path)
    bad_zip = takeout_dir / "corrupt.zip"
    bad_zip.write_bytes(b"PK\x03\x04_THIS_IS_CORRUPT_NOT_A_VALID_ZIP")

    reports = orch.run_once(dry_run=False)
    assert len(reports) == 1
    assert reports[0].status == "failed"
    assert reports[0].corrupt_or_missing_files >= 1


def test_sync_stability_and_drive_check(tmp_path: Path) -> None:
    part_file = tmp_path / "takeout.zip.part"
    part_file.write_bytes(b"123")
    assert is_zip_sync_stable(part_file, 0, threading.Event()) is False

    ok, _ = is_archive_drive_available("")
    assert ok is False
