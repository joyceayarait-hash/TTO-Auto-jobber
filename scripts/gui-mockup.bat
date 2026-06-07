@echo off
chcp 65001 >nul
title TikTok One Auto - GUI Mockup Preview
cd /d "%~dp0\.."

set WEB_DIR=%cd%\gui\web
set PORT=8765
set URL=http://localhost:%PORT%/index.html

echo ============================================
echo  TikTok One Auto - GUI Mockup
echo ============================================
echo.
echo Serving:  %WEB_DIR%
echo URL:      %URL%
echo.
echo (Chrome will open automatically. Ctrl+C to stop.)
echo.

REM Open the URL after a brief delay so server has time to bind
start "" /b cmd /c "timeout /t 2 /nobreak >nul && start %URL%"

REM Prefer uv (project default). Fall back to system python / py launcher.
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
echo        Run install.bat first to set things up.
echo.
pause
exit /b 1

:done
echo.
echo Server stopped.
pause
