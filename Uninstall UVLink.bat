@echo off
rem UVLink - double-click to remove. Copyright (C) 2026 MRVDA, GPL-3.0
set "PS1=%~dp0uninstall_windows.ps1"
if not exist "%PS1%" set "PS1=%~dp0installer\uninstall_windows.ps1"
copy /y "%PS1%" "%TEMP%\uvlink_uninstall.ps1" >nul
cd /d "%TEMP%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\uvlink_uninstall.ps1"
echo.
pause
