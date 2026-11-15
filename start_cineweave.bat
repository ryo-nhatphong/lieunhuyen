@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1

if exist "F:\Trash" (
    if not exist "F:\Trash\Temp" mkdir "F:\Trash\Temp"
    set "TEMP=F:\Trash\Temp"
    set "TMP=F:\Trash\Temp"
)

echo ======================================================================
echo          CineWeave Studio - Tu Dong Kiem Tra va Khoi Chay
echo ======================================================================

REM ----------------------------------------------------------------------
REM 1. Kiem tra tinh toan ven file host & giao dien
REM ----------------------------------------------------------------------
if not exist "%~dp0backend\main.py" (
    echo [CANH BAO NGHIEP TRONG] Khong tim thay file host: backend\main.py!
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

REM ----------------------------------------------------------------------
REM 2. Chuoi uu tien phat hien Runtime (Runtime Priority Fallback Chain)
REM ----------------------------------------------------------------------
set "PY_RUN="
set "BASE_PY="

REM Uu tien 1: Runtime di dong noi bo
if exist "%~dp0runtime\python\python.exe" (
    if exist "%~dp0runtime\python\pythonw.exe" (
        set "PY_RUN=%~dp0runtime\python\pythonw.exe"
    ) else (
        set "PY_RUN=%~dp0runtime\python\python.exe"
    )
    goto LAUNCH_APP
)

REM Uu tien 2: Moi truong ao venv da tao
if exist "%~dp0venv\Scripts\python.exe" (
    if exist "%~dp0venv\Scripts\pythonw.exe" (
        set "PY_RUN=%~dp0venv\Scripts\pythonw.exe"
    ) else (
        set "PY_RUN=%~dp0venv\Scripts\python.exe"
    )
    goto LAUNCH_APP
)

REM Uu tien 3: Runtime ban v1 dung chung
if exist "%~dp0..\CineWeaveStudio_v1\runtime\python\python.exe" (
    if exist "%~dp0..\CineWeaveStudio_v1\runtime\python\pythonw.exe" (
        set "PY_RUN=%~dp0..\CineWeaveStudio_v1\runtime\python\pythonw.exe"
    ) else (
        set "PY_RUN=%~dp0..\CineWeaveStudio_v1\runtime\python\python.exe"
    )
    goto LAUNCH_APP
)

REM Uu tien 4: Do tim Python tren he thong (PATH hoac thu muc cai dat pho bien)
where.exe python >nul 2>nul
if %errorlevel% equ 0 (
    for /f "delims=" %%I in ('where.exe python') do (
        if not defined BASE_PY set "BASE_PY=%%I"
    )
)

if not defined BASE_PY (
    where.exe py >nul 2>nul
    if %errorlevel% equ 0 set "BASE_PY=py"
)

if not defined BASE_PY (
    if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "BASE_PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "BASE_PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "BASE_PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    if exist "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" set "BASE_PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
    if exist "C:\Program Files\Python313\python.exe" set "BASE_PY=C:\Program Files\Python313\python.exe"
    if exist "C:\Program Files\Python312\python.exe" set "BASE_PY=C:\Program Files\Python312\python.exe"
    if exist "C:\Program Files\Python311\python.exe" set "BASE_PY=C:\Program Files\Python311\python.exe"
    if exist "C:\Program Files\Python310\python.exe" set "BASE_PY=C:\Program Files\Python310\python.exe"
)

REM Neu khong tim thay bat ky ban Python nao:
if not defined BASE_PY (
    echo [CANH BAO] Khong tim thay Python Runtime tren may tinh!
    echo Kho luu tru tren GitHub la Source-Only de tuan thu gioi han duoi 100MB.
    echo.
    echo Huong dan:
    echo   1. Cai dat Python 3.10 tro len tai: https://www.python.org/downloads/
    echo      (Nho tich chon: "Add Python to PATH")
    echo   HOAC
    echo   2. Copy thu muc "runtime" di dong vao thu muc nay: %~dp0runtime\python
    echo.
    mshta "javascript:alert('CANH BAO CINEWEAVE STUDIO:\n\nKhong tim thay Python tren may tinh!\n\nRepo GitHub la Source-Only de giu nhe duoi 100MB.\nVui long cai dat Python 3.10+ (nho tich Add Python to PATH) hoac copy thu muc runtime vao de tiep tuc.');close();"
    pause
    exit /b 1
)

REM ----------------------------------------------------------------------
REM 3. Tu dong tao moi truong ao & cai dat requirements neu chua co
REM ----------------------------------------------------------------------
echo [CineWeave] Da tim thay Python: "%BASE_PY%"
echo [CineWeave] Dang kiem tra cac goi thu vien can thiet...

"%BASE_PY%" -c "import fastapi, uvicorn, PyQt6, pywebview" >nul 2>nul
if %errorlevel% equ 0 (
    echo [OK] Thu vien da san sang tren Python he thong.
    set "PY_RUN=%BASE_PY%"
    goto LAUNCH_APP
)

echo [CineWeave] Phat hien thieu thu vien, dang tu dong khoi tao moi truong ao venv...
echo (Thao tac nay chi chay mot lan duy nhat khi moi clone ma nguon ve)
"%BASE_PY%" -m venv "%~dp0venv"
if %errorlevel% neq 0 (
    echo [LOI] Khong the tao moi truong ao venv bang "%BASE_PY%".
    pause
    exit /b 1
)

echo [CineWeave] Dang tu dong cai dat thu vien tu requirements.txt...
"%~dp0venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0venv\Scripts\pip.exe" install -r "%~dp0requirements.txt"
if %errorlevel% neq 0 (
    echo [CANH BAO] Qua trinh cai dat thu vien co the gap van de. Vui long kiem tra ket noi mang.
    pause
)

if exist "%~dp0venv\Scripts\pythonw.exe" (
    set "PY_RUN=%~dp0venv\Scripts\pythonw.exe"
) else (
    set "PY_RUN=%~dp0venv\Scripts\python.exe"
)

REM ----------------------------------------------------------------------
REM 4. Khoi chay ung dung
REM ----------------------------------------------------------------------
:LAUNCH_APP
echo [OK] Môi trường hoạt động: "%PY_RUN%"
echo [OK] Dang khoi chay CineWeave Studio...
start "" "%PY_RUN%" "%~dp0control_panel.py"
exit /b 0
