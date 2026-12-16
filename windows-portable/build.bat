@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo   Build ban Portable - Tra cuu Hoa don Dien tu
echo ============================================
echo.
echo Dang chay build_portable.ps1 (can internet)...
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_portable.ps1"

echo.
echo ============================================
echo   Da xong. Xem file ZIP trong thu muc dist\
echo ============================================
pause
