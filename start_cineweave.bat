@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1

if exist "F:\Trash" (
    if not exist "F:\Trash\Temp" mkdir "F:\Trash\Temp"
    set "TEMP=F:\Trash\Temp"
    set "TMP=F:\Trash\Temp"
)

if exist "%~dp0runtime\python\pythonw.exe" (
    start "" "%~dp0runtime\python\pythonw.exe" "%~dp0desktop_app.py"
) else if exist "%~dp0..\CineWeaveStudio_v1\runtime\python\pythonw.exe" (
    start "" "%~dp0..\CineWeaveStudio_v1\runtime\python\pythonw.exe" "%~dp0desktop_app.py"
) else (
    start "" pythonw "%~dp0desktop_app.py"
)
