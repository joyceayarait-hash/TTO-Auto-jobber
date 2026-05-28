@echo off
setlocal EnableDelayedExpansion
title TikTok One Auto - Installer
cd /d "%~dp0\.."

echo ============================================
echo  TikTok One Auto - One-shot installer
echo ============================================
echo  Project root: %CD%
echo.

REM ---- Step 1: winget present? ----
where winget >nul 2>nul
if errorlevel 1 (
    echo [FAIL] 'winget' not found.
    echo Update to Windows 10 1809+ or Windows 11, then re-run.
    pause
    exit /b 1
)

REM ---- Step 2: Python ----
where python >nul 2>nul
if errorlevel 1 (
    echo [..] Installing Python 3.12 via winget...
    winget install --id Python.Python.3.12 -e --silent --accept-source-agreements --accept-package-agreements
    if errorlevel 1 (
        echo [FAIL] Python install failed.
        pause
        exit /b 1
    )
    echo [OK] Python installed.
) else (
    echo [OK] Python already present.
)

REM ---- Step 3: uv ----
where uv >nul 2>nul
if errorlevel 1 (
    echo [..] Installing uv...
    powershell -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    if errorlevel 1 (
        echo [FAIL] uv install failed.
        pause
        exit /b 1
    )
    echo [OK] uv installed.
) else (
    echo [OK] uv already present.
)

REM ---- Refresh PATH from registry so new installs are visible to this cmd ----
for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v PATH 2^>nul ^| findstr /i path') do set USER_PATH=%%B
for /f "tokens=2*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v PATH 2^>nul ^| findstr /i path') do set SYS_PATH=%%B
set PATH=%SYS_PATH%;%USER_PATH%

REM ---- Step 4: uv sync ----
echo.
echo [..] Syncing project dependencies (uv sync)...
uv sync
if errorlevel 1 (
    echo [FAIL] uv sync failed.
    pause
    exit /b 1
)
echo [OK] Dependencies synced.

REM ---- Step 5: Playwright Chromium (~200MB) ----
echo.
echo [..] Downloading Chromium for Playwright (~200 MB, can take a few minutes)...
uv run playwright install chromium
if errorlevel 1 (
    echo [FAIL] Chromium download failed.
    pause
    exit /b 1
)
echo [OK] Chromium ready.

echo.
echo ============================================
echo  DONE.
echo.
echo  Next steps:
echo   1. Edit config\secrets.yaml with your DeepSeek API key
echo      (create the file if it doesn't exist; see README).
echo   2. Double-click scripts\run.bat to launch the tool.
echo ============================================
pause
