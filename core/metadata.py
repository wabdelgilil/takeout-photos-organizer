from __future__ import annotations

import json
import os
import posixpath
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

import piexif
from PIL import Image

PHOTO_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp",
    ".gif", ".bmp", ".tiff", ".tif", ".raw", ".cr2",
    ".nef", ".arw", ".dng", ".orf", ".rw2",
}

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".avi", ".mkv", ".3gp", ".m4v",
    ".mts", ".m2ts", ".webm", ".wmv", ".mpg", ".mpeg",
}

EXIF_WRITABLE_EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff"}
EXIF_READABLE_EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".png", ".heic", ".heif"}

_DUP_NUM_RE = re.compile(r"^(.+?)(\(\d+\))(\.[^.]+)$")


def classify_media(filename: str) -> Optional[str]:
    ext = posixpath.splitext(filename)[1].lower()
    if ext in PHOTO_EXTENSIONS:
        return "photo"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None


def build_json_index(namelist: list[str]) -> Dict[str, Dict[str, str]]:
    """Index all .json files in the ZIP by parent directory -> {lowercase_basename: full_zip_path}."""
    index: Dict[str, Dict[str, str]] = {}
    for entry in namelist:
        if entry.endswith("/") or not entry.lower().endswith(".json"):
            continue
        parent = posixpath.dirname(entry)
        base = posixpath.basename(entry).lower()
        index.setdefault(parent, {})[base] = entry
    return index


def find_matching_json(media_entry_path: str, json_index: Dict[str, Dict[str, str]]) -> Optional[str]:
    parent = posixpath.dirname(media_entry_path)
    dir_jsons = json_index.get(parent)
    if not dir_jsons:
        return None

    filename = posixpath.basename(media_entry_path)
    fname_lower = filename.lower()
    stem_lower, ext_lower = posixpath.splitext(fname_lower)

    # 1. Exact standard Takeout names
    for candidate in (
        f"{fname_lower}.supplemental-metadata.json",
        f"{fname_lower}.json",
    ):
        if candidate in dir_jsons:
            return dir_jsons[candidate]

    # 2. Truncated supplemental-metadata suffix (e.g. .suppl.json, .supplemental-met.json)
    suppl_prefix = f"{fname_lower}.suppl"
    for base, full_path in dir_jsons.items():
        if base.startswith(suppl_prefix) and base.endswith(".json"):
            return full_path

    # 3. Takeout numbered duplicate pattern: IMG_1234(1).jpg -> IMG_1234.jpg(1).json
    m = _DUP_NUM_RE.match(fname_lower)
    if m:
        orig_stem, num_tag, ext = m.groups()
        swapped = f"{orig_stem}{ext}{num_tag}"
        for candidate in (
            f"{swapped}.supplemental-metadata.json",
            f"{swapped}.json",
        ):
            if candidate in dir_jsons:
                return dir_jsons[candidate]
        for base, full_path in dir_jsons.items():
            if base.startswith(f"{swapped}.suppl") and base.endswith(".json"):
                return full_path

    # 4. Stem-only match (e.g. IMG_1234.json or IMG_1234.supplemental-metadata.json)
    for candidate in (
        f"{stem_lower}.supplemental-metadata.json",
        f"{stem_lower}.json",
    ):
        if candidate in dir_jsons:
            return dir_jsons[candidate]

    # 5. Long filename truncation fallback (Takeout truncates around 46 chars)
    if len(fname_lower) >= 35:
        prefix = fname_lower[:35]
        for base, full_path in dir_jsons.items():
            if base.startswith(prefix) and base.endswith(".json"):
                return full_path

    return None


def parse_takeout_json_timestamp(json_bytes: bytes) -> Optional[datetime]:
    try:
        data = json.loads(json_bytes.decode("utf-8", errors="replace"))
    except Exception:
        return None

    if not isinstance(data, dict):
        return None

    for key in ("photoTakenTime", "creationTime"):
        block = data.get(key)
        if isinstance(block, dict):
            raw_ts = block.get("timestamp")
            if raw_ts is not None:
                try:
                    ts = int(str(raw_ts).strip())
                    if ts > 0:
                        dt = datetime.fromtimestamp(ts)
                        if 1970 <= dt.year <= 2100:
                            return dt
                except (ValueError, OSError, OverflowError):
                    continue
    return None


def _parse_exif_str(raw: object) -> Optional[datetime]:
    if isinstance(raw, bytes):
        text = raw.decode("ascii", errors="ignore").strip("\x00 ").strip()
    elif isinstance(raw, str):
        text = raw.strip("\x00 ").strip()
    else:
        return None

    if not text or text.startswith("0000:00:00"):
        return None

    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S.%f"):
        try:
            dt = datetime.strptime(text[:19], fmt)
            if 1970 <= dt.year <= 2100:
                return dt
        except ValueError:
            continue
    return None


def read_exif_datetime_from_file(file_path: Path) -> Optional[datetime]:
    ext = file_path.suffix.lower()
    if ext not in EXIF_READABLE_EXTENSIONS:
        return None

    # Try piexif first for JPEG/TIFF
    if ext in EXIF_WRITABLE_EXTENSIONS:
        try:
            exif_dict = piexif.load(str(file_path))
            for ifd_name, tag in (
                ("Exif", piexif.ExifIFD.DateTimeOriginal),
                ("Exif", piexif.ExifIFD.DateTimeDigitized),
                ("0th", piexif.ImageIFD.DateTime),
            ):
                val = exif_dict.get(ifd_name, {}).get(tag)
                dt = _parse_exif_str(val)
                if dt:
                    return dt
        except Exception:
            pass

    # Fallback to Pillow
    try:
        with Image.open(file_path) as img:
            exif = img.getexif()
            if exif:
                for tag_id in (36867, 36868, 306):
                    dt = _parse_exif_str(exif.get(tag_id))
                    if dt:
                        return dt
    except Exception:
        pass

    return None


def write_exif_datetime_to_jpeg(file_path: Path, dt: datetime) -> bool:
    """Losslessly update EXIF DateTimeOriginal, DateTimeDigitized, and DateTime on JPEG/TIFF."""
    if file_path.suffix.lower() not in EXIF_WRITABLE_EXTENSIONS:
        return False

    dt_bytes = dt.strftime("%Y:%m:%d %H:%M:%S").encode("ascii")
    try:
        try:
            exif_dict = piexif.load(str(file_path))
        except Exception:
            exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}

        exif_dict.setdefault("0th", {})[piexif.ImageIFD.DateTime] = dt_bytes
        exif_dict.setdefault("Exif", {})[piexif.ExifIFD.DateTimeOriginal] = dt_bytes
        exif_dict.setdefault("Exif", {})[piexif.ExifIFD.DateTimeDigitized] = dt_bytes

        # Remove problematic thumbnail if invalid or keep safe dump
        try:
            exif_bytes = piexif.dump(exif_dict)
        except Exception:
            exif_dict["thumbnail"] = None
            exif_dict["1st"] = {}
            exif_bytes = piexif.dump(exif_dict)

        piexif.insert(exif_bytes, str(file_path))
        return True
    except Exception:
        return False


def resolve_and_fix_metadata(
    extracted_file: Optional[Path],
    json_dt: Optional[datetime],
    exif_dt: Optional[datetime],
    zip_entry_dt: Optional[datetime],
    fix_exif: bool = True,
    dry_run: bool = False,
) -> Tuple[Optional[datetime], bool]:
    """
    Determine the authoritative datetime and fix EXIF if needed.
    Returns (resolved_dt, exif_was_fixed).
    """
    exif_fixed = False

    if json_dt is not None:
        resolved_dt = json_dt
        needs_fix = exif_dt is None or abs((exif_dt - json_dt).total_seconds()) > 60
        if fix_exif and needs_fix and extracted_file is not None:
            if extracted_file.suffix.lower() in EXIF_WRITABLE_EXTENSIONS:
                if dry_run:
                    exif_fixed = True
                else:
                    exif_fixed = write_exif_datetime_to_jpeg(extracted_file, json_dt)
        return resolved_dt, exif_fixed

    if exif_dt is not None:
        return exif_dt, False

    if zip_entry_dt is not None and 1990 <= zip_entry_dt.year <= 2100:
        return zip_entry_dt, False

    return None, False


def set_file_timestamps(file_path: Path, dt: datetime) -> None:
    """Set mtime/atime (and CreationTime on Windows) to dt."""
    try:
        ts = dt.timestamp()
        os.utime(file_path, (ts, ts))
    except Exception:
        return

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            # Convert Unix timestamp to Windows FILETIME (100-ns intervals since 1601-01-01)
            win_time = int((ts + 11644473600) * 10000000)
            ft = wintypes.FILETIME(win_time & 0xFFFFFFFF, win_time >> 32)
            handle = ctypes.windll.kernel32.CreateFileW(
                str(file_path), 256, 0, None, 3, 128, None  # FILE_WRITE_ATTRIBUTES
            )
            if handle != -1:
                try:
                    ctypes.windll.kernel32.SetFileTime(handle, ctypes.byref(ft), None, ctypes.byref(ft))
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass
