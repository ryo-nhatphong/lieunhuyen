@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1

if exist "F:\Trash" (
    if not exist "F:\Trash\Temp" mkdir "F:\Trash\Temp"
    set "TEMP=F:\Trash\Temp"
    set "TMP=F:\Trash\Temp"
)

REM 1. Kiem tra file host
if not exist "%~dp0backend\main.py" (
    mshta "javascript:alert('CANH BAO CINEWEAVE STUDIO:\n\nKhong tim thay file host server: backend\\main.py!\nVui long kiem tra lai ma nguon tai ve.');close();"
    exit /b 1
)

REM 2. Kiem tra file chay exe (Python Runtime)
set "PY_RUN="
if exist "%~dp0runtime\python\pythonw.exe" (
    set "PY_RUN=%~dp0runtime\python\pythonw.exe"
) else if exist "%~dp0..\CineWeaveStudio_v1\runtime\python\pythonw.exe" (
    set "PY_RUN=%~dp0..\CineWeaveStudio_v1\runtime\python\pythonw.exe"
) else (
    where pythonw >nul 2>nul
    if %errorlevel% equ 0 (
        set "PY_RUN=pythonw"
    ) else (
        where python >nul 2>nul
        if %errorlevel% equ 0 (
            set "PY_RUN=python"
        )
    )
)

if "%PY_RUN%"=="" (
    mshta "javascript:alert('CANH BAO CINEWEAVE STUDIO:\n\nChua tim thay file chay Python Runtime (python.exe / pythonw.exe)!\n\nDo repo tren GitHub chi chua ma nguon (Source-Only < 100MB), ban can:\n1. Copy thu muc runtime di dong vao runtime\\python\nHOAC\n2. Cai dat Python 3.10+ tren may va chay: pip install -r requirements.txt');close();"
    exit /b 1
)

start "" "%PY_RUN%" "%~dp0control_panel.py"
exit /b 0
