@echo off
setlocal
title TikTok One Auto - Update
cd /d "%~dp0\.."

echo ============================================
echo  TikTok One Auto - Update
echo ============================================

where git >nul 2>nul
if errorlevel 1 (
    echo [FAIL] git not found. Install Git for Windows first.
    pause
    exit /b 1
)

echo [..] Pulling latest from GitHub...
git pull
if errorlevel 1 (
    echo [FAIL] git pull failed.
    echo   - Check your internet connection.
    echo   - Make sure you have access to the private repo.
    pause
    exit /b 1
)
echo [OK] Code updated.

echo.
echo [..] Syncing dependencies (uv sync)...
uv sync
if errorlevel 1 (
    echo [FAIL] uv sync failed.
    pause
    exit /b 1
)
echo [OK] Dependencies synced.

echo.
echo ============================================
echo  Update complete. Use scripts\run.bat as usual.
echo ============================================
pause
