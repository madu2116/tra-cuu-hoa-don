@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   SETUP - Tra cuu Hoa don Dien tu
echo ============================================================
echo.

:: ── 1. Kiểm tra Python ────────────────────────────────────────
echo [1/5] Kiem tra Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [!] Python chua duoc cai dat.
    echo     Dang cai Python 3.11 qua winget...
    echo.
    winget install --id Python.Python.3.11 --source winget --accept-package-agreements --accept-source-agreements
    if %errorlevel% neq 0 (
        echo [LOI] Cai Python that bai.
        echo       Vui long tai va cai thu cong tai: https://www.python.org/downloads/
        echo       Luu y: tick chon "Add Python to PATH" khi cai.
        pause
        exit /b 1
    )
    echo [OK] Da cai Python. Khoi dong lai script...
    echo.
    :: Reload PATH sau khi cài Python
    call refreshenv >nul 2>&1
    python --version >nul 2>&1
    if %errorlevel% neq 0 (
        echo [!] Can mo lai terminal de PATH duoc cap nhat, roi chay lai setup.bat
        pause
        exit /b 1
    )
)
for /f "tokens=*" %%i in ('python --version 2^>^&1') do echo [OK] %%i

:: ── 2. Tạo virtual environment ────────────────────────────────
echo.
echo [2/5] Tao virtual environment (.venv)...
if exist ".venv\Scripts\python.exe" (
    echo [OK] .venv da ton tai, bo qua.
) else (
    python -m venv .venv
    if %errorlevel% neq 0 (
        echo [LOI] Khong tao duoc .venv
        pause
        exit /b 1
    )
    echo [OK] Da tao .venv
)

:: ── 3. Cài packages ────────────────────────────────────────────
echo.
echo [3/5] Cai dat packages (requirements.txt)...
.venv\Scripts\pip install --upgrade pip --quiet
.venv\Scripts\pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [LOI] Cai packages that bai.
    pause
    exit /b 1
)
echo [OK] Da cai xong packages.

:: ── 4. Cài Playwright browsers ────────────────────────────────
echo.
echo [4/5] Cai Playwright browser (Chromium)...
.venv\Scripts\playwright install chromium
if %errorlevel% neq 0 (
    echo [LOI] Cai Playwright browser that bai.
    pause
    exit /b 1
)
echo [OK] Da cai Chromium.

:: ── 5. Tạo file .env nếu chưa có ─────────────────────────────
echo.
echo [5/5] Kiem tra file .env...
if not exist ".env" (
    echo # Website - URL trang dang nhap> .env
    echo LOGIN_URL=https://hoadondientu.gdt.gov.vn>> .env
    echo.>> .env
    echo # Paths>> .env
    echo OUTPUT_DIR=output>> .env
    echo.>> .env
    echo # Playwright settings>> .env
    echo HEADLESS=true         # false de debug, true de an Chrome>> .env
    echo SLOW_MO=100>> .env
    echo [OK] Da tao file .env
) else (
    echo [OK] File .env da ton tai.
)

:: ── Hoàn thành ─────────────────────────────────────────────────
echo.
echo ============================================================
echo   SETUP HOAN TAT!
echo   Chay start.bat de khoi dong ung dung.
echo ============================================================
echo.
pause
