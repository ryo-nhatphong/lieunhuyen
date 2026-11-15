@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1

if exist "F:\Trash" (
    if not exist "F:\Trash\Temp" mkdir "F:\Trash\Temp"
    set "TEMP=F:\Trash\Temp"
    set "TMP=F:\Trash\Temp"
)

echo ========================================================
echo   CineWeave Studio - Kiem Tra Tinh Toan Ven Moi Truong
echo ========================================================

REM 1. Kiem tra file host may chu va frontend
if not exist "%~dp0backend\main.py" (
    echo [CANH BAO NGHIEP TRONG] Khong tim thay file host: backend\main.py!
    echo Vui long kiem tra lai ma nguon CineWeave Studio tai ve.
    mshta "javascript:alert('CANH BAO CINEWEAVE STUDIO:\n\nKhong tim thay file host server: backend\\main.py!\nVui long kiem tra lai ma nguon tai ve.');close();"
    pause
    exit /b 1
)

if not exist "%~dp0frontend\index.html" (
    echo [CANH BAO] Khong tim thay file giao dien: frontend\index.html!
    mshta "javascript:alert('CANH BAO CINEWEAVE STUDIO:\n\nKhong tim thay file giao dien: frontend\\index.html!\nVui long kiem tra lai ma nguon tai ve.');close();"
    pause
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
    echo [CANH BAO NGHIEP TRONG] Chua co file chay exe (Python Runtime)!
    echo Kho luu tru tren GitHub la Source-Only de tuan thu gioi han duoi 100MB.
    echo.
    echo De khoi chay ung dung, vui long thuc hien 1 trong 2 cach sau:
    echo   1. Copy thu muc "runtime" di dong vao thu muc nay: %~dp0runtime\python\python.exe
    echo   2. Cai dat Python 3.10+ tren may va chay lenh: pip install -r requirements.txt
    echo.
    mshta "javascript:alert('CANH BAO CINEWEAVE STUDIO:\n\nChua tim thay file chay Python Runtime (python.exe / pythonw.exe)!\n\nDo repo tren GitHub chi chua ma nguon (Source-Only < 100MB), ban can:\n1. Copy thu muc runtime di dong vao runtime\\python\nHOAC\n2. Cai dat Python 3.10+ tren may va chay: pip install -r requirements.txt');close();"
    pause
    exit /b 1
)

echo [OK] Da phat hien file chay exe: %PY_RUN%
echo [OK] File host backend va giao dien da san sang!
echo Dang khoi chay CineWeave Studio...
start "" "%PY_RUN%" "%~dp0control_panel.py"
exit /b 0
