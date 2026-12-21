@echo off
powershell.exe -NoProfile -NonInteractive -File "%~dp0Switch-Hud.ps1" -Mode Restore
if errorlevel 1 pause
