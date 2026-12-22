from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from core.models import BatchReport


class DatabaseManager:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed_zips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    zip_path TEXT NOT NULL,
                    zip_name TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error_message TEXT DEFAULT ''
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_processed_zips_identity
                ON processed_zips(zip_name, file_size, mtime_ns);

                CREATE TABLE IF NOT EXISTS media_files (
                    sha256 TEXT PRIMARY KEY,
                    file_size INTEGER NOT NULL,
                    media_type TEXT NOT NULL,
                    dest_rel_path TEXT NOT NULL,
                    taken_at TEXT,
                    source_zip TEXT NOT NULL,
                    source_entry TEXT NOT NULL,
                    exif_fixed INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS batch_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    zip_name TEXT NOT NULL,
                    zip_path TEXT NOT NULL,
                    zip_size_bytes INTEGER NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    new_photos INTEGER DEFAULT 0,
                    new_videos INTEGER DEFAULT 0,
                    duplicates_skipped INTEGER DEFAULT 0,
                    exif_fixed_count INTEGER DEFAULT 0,
                    json_saved_count INTEGER DEFAULT 0,
                    corrupt_or_missing_files INTEGER DEFAULT 0,
                    processed_bytes INTEGER DEFAULT 0,
                    error_message TEXT DEFAULT '',
                    warnings_json TEXT DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS error_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    level TEXT NOT NULL,
                    zip_name TEXT DEFAULT '',
                    message TEXT NOT NULL
                );
                """
            )

    def is_zip_completed(self, zip_name: str, file_size: int, mtime_ns: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT status FROM processed_zips
                WHERE zip_name = ? AND file_size = ? AND mtime_ns = ?
                """,
                (zip_name, file_size, mtime_ns),
            ).fetchone()
            return bool(row and row["status"] == "completed")

    def mark_zip_started(self, zip_path: str, zip_name: str, file_size: int, mtime_ns: int) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO processed_zips (zip_path, zip_name, file_size, mtime_ns, status, started_at, error_message)
                VALUES (?, ?, ?, ?, 'processing', ?, '')
                ON CONFLICT(zip_name, file_size, mtime_ns)
                DO UPDATE SET status = 'processing', zip_path = excluded.zip_path, started_at = excluded.started_at, error_message = ''
                """,
                (zip_path, zip_name, file_size, mtime_ns, now),
            )

    def mark_zip_finished(
        self,
        zip_name: str,
        file_size: int,
        mtime_ns: int,
        status: str,
        error_message: str = "",
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE processed_zips
                SET status = ?, finished_at = ?, error_message = ?
                WHERE zip_name = ? AND file_size = ? AND mtime_ns = ?
                """,
                (status, now, error_message, zip_name, file_size, mtime_ns),
            )

    def has_media_hash(self, sha256: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM media_files WHERE sha256 = ?",
                (sha256,),
            ).fetchone()
            return row is not None

    def record_media_file(
        self,
        sha256: str,
        file_size: int,
        media_type: str,
        dest_rel_path: str,
        taken_at: Optional[str],
        source_zip: str,
        source_entry: str,
        exif_fixed: bool,
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO media_files
                (sha256, file_size, media_type, dest_rel_path, taken_at, source_zip, source_entry, exif_fixed, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sha256,
                    file_size,
                    media_type,
                    dest_rel_path,
                    taken_at,
                    source_zip,
                    source_entry,
                    1 if exif_fixed else 0,
                    now,
                ),
            )

    def save_batch_report(self, report: BatchReport) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO batch_reports (
                    zip_name, zip_path, zip_size_bytes, dry_run, status,
                    started_at, finished_at, new_photos, new_videos,
                    duplicates_skipped, exif_fixed_count, json_saved_count,
                    corrupt_or_missing_files, processed_bytes, error_message, warnings_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.zip_name,
                    report.zip_path,
                    report.zip_size_bytes,
                    1 if report.dry_run else 0,
                    report.status,
                    report.started_at,
                    report.finished_at,
                    report.new_photos,
                    report.new_videos,
                    report.duplicates_skipped,
                    report.exif_fixed_count,
                    report.json_saved_count,
                    report.corrupt_or_missing_files,
                    report.processed_bytes,
                    report.error_message,
                    json.dumps(report.warnings, ensure_ascii=False),
                ),
            )

    def log_event(self, level: str, message: str, zip_name: str = "") -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO error_logs (created_at, level, zip_name, message) VALUES (?, ?, ?, ?)",
                (now, level, zip_name, message),
            )

    def get_recent_reports(self, limit: int = 50) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM batch_reports ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_logs(self, limit: int = 100) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM error_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_stats(self) -> Dict[str, int]:
        with self._connect() as conn:
            media_count = conn.execute("SELECT COUNT(*) FROM media_files").fetchone()[0]
            photos_count = conn.execute("SELECT COUNT(*) FROM media_files WHERE media_type = 'photo'").fetchone()[0]
            videos_count = conn.execute("SELECT COUNT(*) FROM media_files WHERE media_type = 'video'").fetchone()[0]
            zips_count = conn.execute("SELECT COUNT(*) FROM processed_zips WHERE status = 'completed'").fetchone()[0]
            return {
                "total_media": media_count,
                "photos": photos_count,
                "videos": videos_count,
                "completed_zips": zips_count,
            }
