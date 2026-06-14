@echo off
chcp 65001 >nul
title TikTok One Auto - Build EXE
cd /d "%~dp0\.."

echo ============================================
echo  TikTok One Auto - PyInstaller build
echo ============================================
echo.

REM 1. build
uv run pyinstaller pyinstaller.spec --noconfirm
if errorlevel 1 (
    echo.
    echo BUILD FAILED.
    pause
    exit /b 1
)

set OUT=dist\TikTokOneAuto

REM 2. editable config next to the exe (first deploy only — keep user edits)
if not exist "%OUT%\config" (
    xcopy /e /i /q config "%OUT%\config" >nul
    del /q "%OUT%\config\secrets.yaml" 2>nul
    echo   config\ copied (fill in secrets.yaml on the target machine!)
)

REM 3. empty data skeleton
if not exist "%OUT%\data" mkdir "%OUT%\data"
if not exist "%OUT%\data\logs" mkdir "%OUT%\data\logs"

REM 4. end-user launcher helpers (desktop-shortcut maker + usage guide)
copy /y packaging\*.* "%OUT%\" >nul

echo.
echo ============================================
echo  DONE → %OUT%\TikTokOneAuto.exe
echo.
echo  Ship the whole TikTokOneAuto folder. On the target machine:
echo    1. edit config\secrets.yaml  (API keys)
echo    2. copy creators.xlsx / brand-grades.xlsx into data\
echo    3. double-click TikTokOneAuto.exe
echo       (first run downloads the browser component, ~150MB)
echo ============================================
echo.
pause
