@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
title CineWeave Studio - Bo Cai Dat Tu Dong

echo ======================================================================
echo           CINEWEAVE STUDIO - BO CAI DAT TU DONG TAT CA
echo ======================================================================
echo.

REM ----------------------------------------------------------------------
REM 1. Kiem tra file ma nguon cot loi
REM ----------------------------------------------------------------------
echo [1/5] Kiem tra tinh toan ven ma nguon du an...
if not exist "%~dp0backend\main.py" (
    echo [LOI NGHIEP TRONG] Khong tim thay file backend\main.py!
    echo Vui long kiem tra lai ma nguon CineWeave Studio tai ve.
    pause
    exit /b 1
)
if not exist "%~dp0requirements.txt" (
    echo [LOI NGHIEP TRONG] Khong tim thay file requirements.txt!
    pause
    exit /b 1
)
echo       -> [OK] Ma nguon backend, frontend va thu vien da san sang!
echo.

REM ----------------------------------------------------------------------
REM 2. Do tim Python tren may tinh
REM ----------------------------------------------------------------------
echo [2/5] Do tim Python 3.10+ tren he thong...
set "BASE_PY="

REM Uu tien 1: Runtime di dong noi bo neu co
if exist "%~dp0runtime\python\python.exe" (
    set "BASE_PY=%~dp0runtime\python\python.exe"
    goto PYTHON_FOUND
)

REM Uu tien 2: Runtime ban v1 dung chung
if exist "%~dp0..\CineWeaveStudio_v1\runtime\python\python.exe" (
    set "BASE_PY=%~dp0..\CineWeaveStudio_v1\runtime\python\python.exe"
    goto PYTHON_FOUND
)

REM Uu tien 3: Do tim tren PATH (bo qua stub gia WindowsApps cua Microsoft Store)
for /f "delims=" %%I in ('where.exe python 2^>nul') do call :TRY_PY "%%I"

if not defined BASE_PY (
    where.exe py >nul 2>nul
    if not errorlevel 1 (
        py -3 --version >nul 2>nul
        if not errorlevel 1 set "BASE_PY=py"
    )
)

REM Uu tien 4: Quet cac thu muc cai dat tieu chuan tren Windows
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

if not defined BASE_PY (
    echo [CANH BAO] Khong tim thay Python tren may tinh!
    echo.
    echo Huong dan cai dat Python:
    echo   1. Truy cap: https://www.python.org/downloads/
    echo   2. Tai va cai dat Python 3.10 hoac 3.11 hoac 3.12
    echo   3. QUAN TRONG: Nho tich chon vao muc "Add Python to PATH" luc cai dat!
    echo.
    mshta "javascript:alert('CHUA CO PYTHON:\n\nMay tinh chua co Python 3.10+.\nVui long vao https://www.python.org/downloads/ tai va cai dat (nho tich Add Python to PATH) roi chay lai file nay.');close();"
    pause
    exit /b 1
)

:PYTHON_FOUND
echo       -> [OK] Da phat hien Python: "%BASE_PY%"
echo.

REM ----------------------------------------------------------------------
REM 3. Khoi tao Moi truong ao (Virtual Environment - venv)
REM ----------------------------------------------------------------------
echo [3/5] Thiet lap moi truong chay cho du an...
if not exist "%~dp0venv\Scripts\python.exe" (
    echo       -> Dang khoi tao moi truong ao venv...
    "%BASE_PY%" -m venv "%~dp0venv" 2>nul
    if not exist "%~dp0venv\Scripts\python.exe" (
        echo       -> [Thong bao] Dung truc tiep runtime Python san co.
        set "TARGET_PY=%BASE_PY%"
        set "TARGET_PIP=%BASE_PY% -m pip"
    ) else (
        echo       -> [OK] Da tao thanh cong moi truong ao "venv".
        set "TARGET_PY=%~dp0venv\Scripts\python.exe"
        set "TARGET_PIP=%~dp0venv\Scripts\pip.exe"
    )
) else (
    echo       -> [OK] Da co san thu muc moi truong ao "venv".
    set "TARGET_PY=%~dp0venv\Scripts\python.exe"
    set "TARGET_PIP=%~dp0venv\Scripts\pip.exe"
)
echo.

REM ----------------------------------------------------------------------
REM 4. Cai dat toan bo thu vien tu requirements.txt (uu tien wheel bien dich san)
REM ----------------------------------------------------------------------
echo [4/5] Dang cai dat toan bo thu vien tu requirements.txt...
echo       (Bao gom: FastAPI, Uvicorn, PyQt6, EdgeTTS, FFmpeg, yt-dlp...)
echo.
"%TARGET_PY%" -m pip install --upgrade pip --quiet
"%TARGET_PY%" -m pip install --prefer-binary -r "%~dp0requirements.txt"
if %errorlevel% neq 0 (
    echo.
    echo [CANH BAO] Qua trinh tai thu vien bi loi hoac ket noi mang khong on dinh.
    echo Vui long kiem tra ket noi internet va thu lai.
    pause
    exit /b 1
)
echo.
echo       -> [OK] Da cai dat xong 100%% cac goi thu vien!
echo.

REM ----------------------------------------------------------------------
REM 5. Kiem tra toan ven cac Engine cot loi bang check_env.py
REM ----------------------------------------------------------------------
echo [5/6] Kiem tra ket noi va kiem thu cac Module cot loi...
"%TARGET_PY%" "%~dp0check_env.py" --allow-empty-tm
if %errorlevel% neq 0 (
    echo.
    echo [CANH BAO] Mot so module chua duoc nap day du. Vui long kiem tra lai.
    pause
    exit /b 1
)

REM ----------------------------------------------------------------------
REM 6. Bat buoc kiem tra & tai gap Kho Tri Thuc (translation_memory.db)
REM ----------------------------------------------------------------------
echo.
echo [6/6] Kiem tra & tai Kho Tri Thuc (translation_memory.db)...
"%TARGET_PY%" -m backend.knowledge_sync ensure
if %errorlevel% neq 0 (
    echo.
    echo [LOI NGHIEM TRONG] Khong co Kho Tri Thuc translation_memory.db va khong the tai ve!
    echo Ung dung se CHAN HOAN TOAN tu Buoc 1 cho den khi tai xong knowledge_pack.zip.
    mshta "javascript:alert('LOI CAI DAT CINEWEAVE STUDIO:\n\nChua tai duoc Kho Tri Thuc (translation_memory.db)!\nVui long kiem tra mang Internet roi chay lai Cai_Dat_Tat_Ca.bat hoac start_cineweave.bat.');close();"
    pause
    exit /b 1
)

REM ----------------------------------------------------------------------
REM 6. Kiem tra Local AI (Ollama) & Tao Shortcut Desktop
REM ----------------------------------------------------------------------
echo.
where.exe ollama >nul 2>nul
if errorlevel 1 goto NO_OLLAMA
echo [Local AI] Da phat hien Ollama tren may!
echo            De dich offline 0d: chay "ollama pull qwen2.5:14b" hoac "ollama pull qwen2.5:7b".
goto AFTER_OLLAMA
:NO_OLLAMA
echo [Local AI] Chua cai Ollama. App van dich ngay duoc bang Gemini API Key, hoac tai Ollama tai https://ollama.com
:AFTER_OLLAMA
echo.
echo [Bonus] Tu dong tao phim tat ra man hinh Desktop...
if exist "%~dp0Tao_Shortcut_Desktop.vbs" (
    cscript //nologo "%~dp0Tao_Shortcut_Desktop.vbs" >nul 2>nul
    echo       -> [OK] Da tao Shortcut "CineWeave Studio.lnk" tren man hinh Desktop!
)

echo.
echo ======================================================================
echo             CHUC MUNG! BAN DA CAI DAT HOAN TAT 100%%!
echo.
echo  Cach su dung:
echo    1. Nhan dup file "start_cineweave.bat" de bat dau lam viec.
echo    2. Hoac mo bieu tuong "CineWeave Studio" tren man hinh Desktop.
echo ======================================================================
echo.
pause
exit /b 0

:TRY_PY
if defined BASE_PY exit /b 0
set "CAND=%~1"
if not exist "%CAND%" exit /b 0
echo "%CAND%" | findstr /I "WindowsApps" >nul && exit /b 0
"%CAND%" --version >nul 2>nul && set "BASE_PY=%CAND%"
exit /b 0
