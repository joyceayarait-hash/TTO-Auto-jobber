@echo off
chcp 65001 >nul
title TikTok One Auto - GUI Mockup (Fresh, no cache)
cd /d "%~dp0\.."

set PORT=8765
set WEB_DIR=%cd%\gui\web
set URL=http://localhost:%PORT%/index.html

echo ============================================
echo  TikTok One Auto - GUI Mockup (FRESH)
echo ============================================
echo.

REM ---- 1. Kill any old server bound to PORT ----
echo Killing any previous server on port %PORT%...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr "LISTENING"') do (
    echo   killing PID %%a
    taskkill /F /PID %%a >nul 2>&1
)

echo.
echo Serving:  %WEB_DIR%
echo URL:      %URL%
echo.
echo Chrome will open in InPrivate (Incognito) mode to bypass all cache.
echo Ctrl+C in this window to stop the server.
echo.

REM ---- 2. Open Chrome InPrivate after 2s ----
start "" /b cmd /c "timeout /t 2 /nobreak >nul && start chrome --incognito --new-window %URL%"

REM ---- 3. Start fresh http server ----
where uv >nul 2>&1
if %errorlevel%==0 (
    uv run python -m http.server %PORT% --directory "%WEB_DIR%"
    goto done
)
where python >nul 2>&1
if %errorlevel%==0 (
    python -m http.server %PORT% --directory "%WEB_DIR%"
    goto done
)
where py >nul 2>&1
if %errorlevel%==0 (
    py -m http.server %PORT% --directory "%WEB_DIR%"
    goto done
)

echo.
echo ERROR: Could not find 'uv', 'python', or 'py' on PATH.
echo.
pause
exit /b 1

:done
echo.
echo Server stopped.
pause
