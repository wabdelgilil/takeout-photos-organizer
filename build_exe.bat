@echo off
chcp 65001 >nul
call .venv\Scripts\activate.bat
pip install pyinstaller
pyinstaller --noconfirm --windowed --onefile --name "TakeoutPhotosOrganizer" main.py
echo.
echo تم إنشاء الملف التنفيذي داخل مجلد dist\TakeoutPhotosOrganizer.exe
pause
