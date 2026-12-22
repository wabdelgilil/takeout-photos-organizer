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
echo === تثبيت متطلبات منظم نسخ Google Photos الاحتياطية ===
python -m venv .venv
if errorlevel 1 (
    echo فشل إنشاء البيئة الافتراضية. تأكد من تثبيت Python 3.10 أو أحدث.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo فشل تثبيت بعض المكتبات. راجع رسالة الخطأ أعلاه.
    pause
    exit /b 1
)
echo.
echo تم التثبيت بنجاح! يمكنك الآن تشغيل البرنامج عبر run_windows.bat
pause
