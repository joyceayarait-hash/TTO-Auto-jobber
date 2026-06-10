@echo off
chcp 65001 >nul
title TikTok One Auto
cd /d "%~dp0\.."

REM Launch the PyWebView desktop GUI.
REM First run after pulling new code may need: uv sync (auto-handled by uv run).

uv run tiktok-gui

if errorlevel 1 (
    echo.
    echo GUI exited with error. Press any key to close.
    pause >nul
)
