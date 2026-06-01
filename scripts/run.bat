@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title TikTok One Auto
cd /d "%~dp0\.."

:menu
cls
echo ============================================
echo  TikTok One Auto
echo ============================================
echo   1. Scrape pending orders    (抓取待回复 + AI 分类)
echo   2. Make review sheet        (生成审核 Excel)
echo   3. Process decisions        (执行 Y 接受 + N 拒绝)
echo   4. Show today's LLM cost    (查今日 AI 花费)
echo   5. Clean stuck browser      (清理残留进程)
echo   6. Fill tracking sheet      (同步进你的跟踪表)
echo   7. Invite creators          (今日接的项目自动邀请达人)
echo   8. Recover URLs (rescue)    (仅 process 后部分 unmatched 时用,正常不需要)
echo   0. Exit
echo ============================================
set "choice="
set /p choice="Select [0-8]: "

if "%choice%"=="1" goto scrape
if "%choice%"=="2" goto review
if "%choice%"=="3" goto process
if "%choice%"=="4" goto cost
if "%choice%"=="5" goto clean
if "%choice%"=="6" goto fill
if "%choice%"=="7" goto invite
if "%choice%"=="8" goto recover
if "%choice%"=="0" exit /b 0
goto menu

:scrape
echo.
set "limit="
set /p limit="Number of orders to scrape (Enter = all): "
echo.
if "%limit%"=="" (
    uv run tiktok scrape
) else (
    uv run tiktok scrape --limit %limit%
)
echo.
pause
goto menu

:review
echo.
uv run tiktok make-review
echo.
echo Review xlsx files:
dir /b data\reviews\*.xlsx 2>nul
echo.
pause
goto menu

:process
echo.
echo Review files in data\reviews\:
dir /b data\reviews\*.xlsx 2>nul
echo.
set "xlsx="
set /p xlsx="Enter review xlsx filename (e.g. 2026-05-28-114737-review.xlsx): "
if "%xlsx%"=="" goto menu
REM Auto-append .xlsx if user forgot it.
if /i not "%xlsx:~-5%"==".xlsx" set "xlsx=%xlsx%.xlsx"
echo.
echo === DRY RUN ===
uv run tiktok process "data\reviews\%xlsx%"
echo.
set "confirm="
set /p confirm="Confirm execute? (y/N): "
if /i "%confirm%"=="y" (
    echo.
    uv run tiktok process "data\reviews\%xlsx%" --confirm
)
echo.
pause
goto menu

:cost
echo.
uv run tiktok cost
echo.
pause
goto menu

:fill
echo.
set "tracking="
set /p tracking="Enter full path of your tracking xlsx (e.g. C:\Users\me\Desktop\tracking.xlsx): "
if "%tracking%"=="" goto menu
echo.
echo === DRY RUN ===
uv run tiktok fill --tracking "%tracking%"
echo.
set "confirm="
set /p confirm="Confirm write? (y/N): "
if /i "%confirm%"=="y" (
    echo.
    uv run tiktok fill --tracking "%tracking%" --confirm
)
echo.
pause
goto menu

:invite
echo.
echo === DRY RUN: planning today's invites ===
uv run tiktok invite
echo.
set "confirm="
set /p confirm="Open the report under data\invite-reports\ to review. Confirm and execute invites? (y/N): "
if /i "%confirm%"=="y" (
    echo.
    uv run tiktok invite --confirm
)
echo.
pause
goto menu

:recover
echo.
echo Review files in data\reviews\:
dir /b data\reviews\*.xlsx 2>nul
echo.
set "xlsx="
set /p xlsx="Enter review xlsx filename: "
if "%xlsx%"=="" goto menu
if /i not "%xlsx:~-5%"==".xlsx" set "xlsx=%xlsx%.xlsx"
echo.
echo === Recover-cooperation: re-pairs accept=Y rows in 合作 tab, no re-accept ===
uv run tiktok recover-cooperation "data\reviews\%xlsx%"
echo.
pause
goto menu

:clean
echo.
echo Killing stuck tiktok / python / Chrome-for-Testing processes...
powershell -Command "Get-Process tiktok,python -ErrorAction SilentlyContinue | Stop-Process -Force"
powershell -Command "Get-Process chrome -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -like '*Chrome for Testing*' } | Stop-Process -Force"
echo Done.
echo.
pause
goto menu
