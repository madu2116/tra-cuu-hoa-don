@echo off
echo ============================================
echo   Build and Push Docker Image to Hub
echo ============================================
echo.

:: Kiem tra Docker
docker ps >nul 2>&1
if %errorlevel% neq 0 (
    echo [LOI] Docker chua san sang. Mo Docker Desktop roi thu lai.
    pause
    exit /b 1
)

:: Build image
echo [1/3] Building image maduduma/crawl-data-etax:latest ...
docker build -t maduduma/crawl-data-etax:latest .
if %errorlevel% neq 0 (
    echo [LOI] Build that bai.
    pause
    exit /b 1
)
echo       Build thanh cong.
echo.

:: Login Docker Hub
echo [2/3] Dang nhap Docker Hub...
docker login
if %errorlevel% neq 0 (
    echo [LOI] Dang nhap that bai.
    pause
    exit /b 1
)
echo.

:: Push image
echo [3/3] Pushing image len Docker Hub...
docker push maduduma/crawl-data-etax:latest
if %errorlevel% neq 0 (
    echo [LOI] Push that bai.
    pause
    exit /b 1
)

echo.
echo ============================================
echo   Push thanh cong!
echo   Image: maduduma/crawl-data-etax:latest
echo ============================================
pause
