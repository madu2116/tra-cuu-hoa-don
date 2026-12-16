@echo off

echo ============================================
echo   Tra cuu Hoa don Dien tu
echo ============================================
echo.

:: Tao .env neu chua co
if not exist .env (
    echo [1/3] Tao file .env...
    copy .env.example .env >nul
) else (
    echo [1/3] File .env da ton tai.
)

:: Kiem tra Docker
echo [2/3] Kiem tra Docker...
docker ps >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo [LOI] Docker chua san sang!
    echo       Vui long mo Docker Desktop, doi bieu tuong Docker xanh roi thu lai.
    pause
    exit /b 1
)
echo       Docker OK.
echo.

:: Dung container cu neu dang chay
echo [3/4] Dung container cu...
docker compose down >nul 2>&1

:: Pull image moi nhat va chay
echo [4/4] Build image va khoi dong app (lan dau mat vai phut)...
docker compose build
docker image prune -f >nul 2>&1
docker compose up -d
start http://localhost:8087
