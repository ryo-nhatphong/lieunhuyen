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
echo       -^> [OK] Ma nguon backend, frontend va thu vien da san sang!
echo.

REM ----------------------------------------------------------------------
REM 2. Do tim Python tren may tinh
REM ----------------------------------------------------------------------
echo [2/5] Do tim Python 3.13 x64 tren he thong...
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
        for /f "delims=" %%I in ('py -3.13 -c "import sys; print(sys.executable)" 2^>nul') do call :TRY_PY "%%I"
    )
)

REM Uu tien 4: Quet cac thu muc cai dat Python 3.13 tieu chuan tren Windows
if not defined BASE_PY call :TRY_PY "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined BASE_PY call :TRY_PY "C:\Program Files\Python313\python.exe"
if not defined BASE_PY call :TRY_PY "C:\Python313\python.exe"

REM Uu tien 5: Tu dong tai va cai dat Python 3.13 x64 im lang (khong can quyen Admin)
if not defined BASE_PY call :AUTO_INSTALL_PYTHON

if not defined BASE_PY (
    echo [CANH BAO] Khong the tu dong cai Python 3.13 x64 ^(co the do mat mang^)!
    echo.
    echo Huong dan cai dat Python thu cong:
    echo   1. Truy cap: https://www.python.org/downloads/
    echo   2. Tai va cai dat Python 3.13 x64
    echo   3. QUAN TRONG: Nho tich chon vao muc "Add Python to PATH" luc cai dat!
    echo.
    pause
    exit /b 1
)

:PYTHON_FOUND
"%BASE_PY%" -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)"
if errorlevel 1 (
    echo [LOI] Bo thu vien nay can Python 3.13 x64. Hay cai dung phien ban roi thu lai.
    pause
    exit /b 1
)
echo       -^> [OK] Da phat hien Python: "%BASE_PY%"
echo.

REM ----------------------------------------------------------------------
REM 3. Khoi tao Moi truong ao (Virtual Environment - venv)
REM ----------------------------------------------------------------------
echo [3/5] Thiet lap moi truong chay cho du an...
if not exist "%~dp0venv\Scripts\python.exe" (
    echo       -^> Dang khoi tao moi truong ao venv...
    "%BASE_PY%" -m venv "%~dp0venv" 2>nul
    if not exist "%~dp0venv\Scripts\python.exe" (
        echo       -^> [Thong bao] Dung truc tiep runtime Python san co.
        set "TARGET_PY=%BASE_PY%"
        set "TARGET_PIP=%BASE_PY% -m pip"
    ) else (
        echo       -^> [OK] Da tao thanh cong moi truong ao "venv".
        set "TARGET_PY=%~dp0venv\Scripts\python.exe"
        set "TARGET_PIP=%~dp0venv\Scripts\pip.exe"
    )
) else (
    echo       -^> [OK] Da co san thu muc moi truong ao "venv".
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
%TARGET_PIP% install --prefer-binary -r "%~dp0requirements.txt"
if %errorlevel% neq 0 (
    echo.
    echo [CANH BAO] Qua trinh tai thu vien bi loi hoac ket noi mang khong on dinh.
    echo Vui long kiem tra ket noi internet va thu lai.
    pause
    exit /b 1
)
echo.
echo       -^> [OK] Da cai dat xong 100%% cac goi thu vien!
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
    echo       -^> [OK] Da tao Shortcut "CineWeave Studio.lnk" tren man hinh Desktop!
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
"%CAND%" -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)" >nul 2>nul && set "BASE_PY=%CAND%"
exit /b 0

:AUTO_INSTALL_PYTHON
echo       -^> Chua co Python 3.13 x64 tren may. Dang tu dong tai ^& cai dat...
set "PY_URL=https://www.python.org/ftp/python/3.13.3/python-3.13.3-amd64.exe"
set "PY_INSTALLER=%TEMP%\cineweave_python_3.13.3_amd64.exe"
if exist "%PY_INSTALLER%" del /f /q "%PY_INSTALLER%" >nul 2>nul

where.exe curl.exe >nul 2>nul
if not errorlevel 1 (
    curl.exe -L -f --retry 2 --progress-bar -o "%PY_INSTALLER%" "%PY_URL%"
)
if not exist "%PY_INSTALLER%" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%PY_URL%' -OutFile '%PY_INSTALLER%'"
)
if not exist "%PY_INSTALLER%" exit /b 1

echo       -^> Dang cai dat Python 3.13.3 x64 im lang cho nguoi dung hien tai...
"%PY_INSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_doc=0 Include_launcher=1
del /f /q "%PY_INSTALLER%" >nul 2>nul

call :TRY_PY "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined BASE_PY call :TRY_PY "C:\Program Files\Python313\python.exe"
if not defined BASE_PY (
    for /f "delims=" %%I in ('py -3.13 -c "import sys; print(sys.executable)" 2^>nul') do call :TRY_PY "%%I"
)
exit /b 0
