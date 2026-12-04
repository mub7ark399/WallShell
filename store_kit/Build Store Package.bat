@echo off
title WallShell - build Store package
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_store.ps1"
echo.
pause
