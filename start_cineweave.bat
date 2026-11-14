@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
start "" "%~dp0runtime\python\pythonw.exe" "%~dp0desktop_app.py"
