@echo off
chcp 65001 >nul
title 创建桌面快捷方式

REM Make a Desktop shortcut pointing at TikTokOneAuto.exe in this folder.
REM %~dp0 = this .bat's folder (with trailing backslash) = the app folder.

set "APP=%~dp0TikTokOneAuto.exe"

if not exist "%APP%" (
    echo 找不到 TikTokOneAuto.exe
    echo 请把本 .bat 放在和 TikTokOneAuto.exe 同一个文件夹里再运行。
    echo.
    pause
    exit /b 1
)

powershell -NoProfile -Command "$ws=New-Object -ComObject WScript.Shell; $lnk=$ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\TikTok One Auto.lnk'); $lnk.TargetPath='%APP%'; $lnk.WorkingDirectory='%~dp0'; $lnk.IconLocation='%APP%,0'; $lnk.Save()"

echo.
echo 完成!桌面已出现「TikTok One Auto」快捷方式,双击即可启动。
echo.
pause
