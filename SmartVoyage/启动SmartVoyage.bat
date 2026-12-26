@echo off
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
if errorlevel 1 (
    if not defined SMARTVOYAGE_NO_PAUSE pause
    exit /b 1
)
exit /b 0
