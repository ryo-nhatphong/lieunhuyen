@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo Dang tao loi tat CineWeave Studio ra Desktop...
powershell -NoProfile -File "%~dp0tao_shortcut.ps1"
if errorlevel 1 echo Khong tao duoc shortcut. Xem loi PowerShell o tren.

echo.
pause
