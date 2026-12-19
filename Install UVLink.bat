@echo off
rem UVLink - double-click to install. Copyright (C) 2026 MRVDA, GPL-3.0
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install_windows.ps1"
echo.
pause
