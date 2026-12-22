from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from core.models import AppConfig

APP_NAME = "TakeoutPhotosOrganizer"


def get_default_app_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


class ConfigManager:
    def __init__(self, app_data_dir: Optional[Path] = None) -> None:
        self.app_data_dir = Path(app_data_dir) if app_data_dir else get_default_app_data_dir()
        self.app_data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.app_data_dir / "config.json"
        self.db_path = self.app_data_dir / "takeout_organizer.db"
        self.log_path = self.app_data_dir / "organizer.log"

    def load(self) -> AppConfig:
        if not self.config_path.exists():
            return AppConfig()
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            valid_fields = AppConfig.__dataclass_fields__.keys()
            filtered = {k: v for k, v in data.items() if k in valid_fields}
            return AppConfig(**filtered)
        except Exception:
            return AppConfig()

    def save(self, config: AppConfig) -> None:
        self.app_data_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(asdict(config), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.config_path)


def set_windows_autostart(enabled: bool, script_or_exe_path: Optional[str] = None) -> tuple[bool, str]:
    """Configure Windows Registry HKCU Run entry for autostart with Windows."""
    if sys.platform != "win32":
        return True, "تم حفظ الإعداد (التشغيل التلقائي يُفعّل على نظام Windows فقط)."

    try:
        import winreg

        run_key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if script_or_exe_path:
                    cmd = script_or_exe_path
                elif getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}" --minimized'
                else:
                    pythonw = Path(sys.executable).with_name("pythonw.exe")
                    py_exe = str(pythonw if pythonw.exists() else sys.executable)
                    main_py = str(Path(__file__).resolve().parent.parent / "main.py")
                    cmd = f'"{py_exe}" "{main_py}" --minimized'
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
                return True, "تم تفعيل التشغيل التلقائي مع Windows."
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
                return True, "تم إيقاف التشغيل التلقائي مع Windows."
    except Exception as exc:
        return False, f"تعذر تعديل إعداد التشغيل التلقائي: {exc}"
