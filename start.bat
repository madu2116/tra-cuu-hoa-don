@echo off
cd /d "%~dp0"
echo ============================================
echo  Khoi dong Web Tra cuu Hoa don Dien tu
echo ============================================
echo.

:: Kiem tra .venv
if not exist ".venv\Scripts\uvicorn.exe" (
    echo [LOI] Khong tim thay .venv\Scripts\uvicorn.exe
    echo Hay chay: python -m venv .venv  va  pip install "uvicorn[standard]" fastapi playwright ddddocr
    pause
    exit /b 1
)
if not exist ".venv\Lib\site-packages\pypdf" (
    echo [CAI DAT] Dang cai dependencies...
    .venv\Scripts\pip install -r requirements.txt >nul 2>&1
)

:: Kill uvicorn cu neu dang chay
taskkill /F /IM uvicorn.exe >nul 2>&1

:: Xoa Python cache de tranh loi bytecode cu
for /d /r . %%d in (__pycache__) do @if exist "%%d" rd /s /q "%%d" >nul 2>&1
del /s /q *.pyc >nul 2>&1

:: Mo trinh duyet sau 2 giay
start "" cmd /c "timeout /t 2 >nul && start http://localhost:8000"

:: Chay server
echo [OK] Server dang chay tai http://localhost:8000
echo      Nhan Ctrl+C de dung.
echo.
.venv\Scripts\uvicorn.exe server:app --host 127.0.0.1 --port 8000

pause
