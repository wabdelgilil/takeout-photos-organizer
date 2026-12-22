@echo off
chcp 65001 >nul
if not defined WT_SESSION (
    where wt >nul 2>&1
    if not errorlevel 1 (
        wt -d "%~dp0" cmd /c ""%~f0" %*"
        exit /b
    )
)
cd /d "%~dp0"
call .venv\Scripts\activate.bat
pip install pyinstaller
pyinstaller --noconfirm --windowed --onefile --name "TakeoutPhotosOrganizer" main.py
echo.
echo تم إنشاء الملف التنفيذي داخل مجلد dist\TakeoutPhotosOrganizer.exe
pause
