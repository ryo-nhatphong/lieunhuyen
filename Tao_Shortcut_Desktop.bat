@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo Dang tao loi tat CineWeave Studio ra Desktop...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tao_shortcut.ps1"

echo.
pause
