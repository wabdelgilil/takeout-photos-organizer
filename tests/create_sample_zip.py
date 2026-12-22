from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

import piexif
from PIL import Image


def _make_jpeg_bytes(color: tuple[int, int, int], exif_dt: str | None = None) -> bytes:
    img = Image.new("RGB", (64, 64), color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    raw = buf.getvalue()
    if exif_dt:
        dt_b = exif_dt.encode("ascii")
        exif_dict = {
            "0th": {piexif.ImageIFD.DateTime: dt_b},
            "Exif": {
                piexif.ExifIFD.DateTimeOriginal: dt_b,
                piexif.ExifIFD.DateTimeDigitized: dt_b,
            },
            "GPS": {},
            "1st": {},
            "thumbnail": None,
        }
        out = io.BytesIO()
        piexif.insert(piexif.dump(exif_dict), raw, out)
        return out.getvalue()
    return raw


def _make_json_bytes(title: str, dt: datetime) -> bytes:
    payload = {
        "title": title,
        "photoTakenTime": {"timestamp": str(int(dt.timestamp())), "formatted": dt.isoformat()},
        "creationTime": {"timestamp": str(int(dt.timestamp()) + 100), "formatted": dt.isoformat()},
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def create_sample_takeout_zip(zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    photo1 = _make_jpeg_bytes((200, 40, 40), exif_dt=None)
    photo2 = _make_jpeg_bytes((40, 180, 60), exif_dt="2026:01:01 00:00:00")
    video1 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom_FAKE_VIDEO_DATA"

    dt1 = datetime(2022, 5, 14, 10, 30, 0)
    dt2 = datetime(2023, 11, 20, 15, 45, 0)
    dt3 = datetime(2024, 2, 8, 18, 0, 0)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # Photo 1 without EXIF
        zf.writestr("Takeout/Google Photos/Photos from 2022/IMG_2022_no_exif.jpg", photo1)
        zf.writestr("Takeout/Google Photos/Photos from 2022/IMG_2022_no_exif.jpg.json", _make_json_bytes("IMG_2022_no_exif.jpg", dt1))

        # Photo 2 with wrong EXIF + newer supplemental-metadata.json format
        zf.writestr("Takeout/Google Photos/Photos from 2023/IMG_2023_wrong_exif.jpg", photo2)
        zf.writestr(
            "Takeout/Google Photos/Photos from 2023/IMG_2023_wrong_exif.jpg.supplemental-metadata.json",
            _make_json_bytes("IMG_2023_wrong_exif.jpg", dt2),
        )

        # Duplicate of Photo 1 in an album under a different filename
        zf.writestr("Takeout/Google Photos/Vacation Album/COPY_OF_IMG_2022.jpg", photo1)
        zf.writestr("Takeout/Google Photos/Vacation Album/COPY_OF_IMG_2022.jpg.json", _make_json_bytes("COPY_OF_IMG_2022.jpg", dt1))

        # Video 1
        zf.writestr("Takeout/Google Photos/Photos from 2024/VID_2024.mp4", video1)
        zf.writestr("Takeout/Google Photos/Photos from 2024/VID_2024.mp4.json", _make_json_bytes("VID_2024.mp4", dt3))

        # Non-media root file
        zf.writestr("Takeout/archive_browser.html", b"<html><body>Takeout</body></html>")
