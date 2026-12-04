@echo off
title WallShell - test on this PC
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0test_on_pc.ps1"
echo.
pause
