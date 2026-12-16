@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo   Tra cuu Hoa don Dien tu  (CHE DO DEBUG)
echo ============================================
echo Cach chay thong thuong (khong hien cua so nay): double-click TraCuuHoaDon.vbs
echo.

:: Chay cung launcher voi ban an console, nhung bang python.exe de thay log truc tiep
"runtime\python.exe" launcher.py

pause
