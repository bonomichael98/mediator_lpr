@echo off
rem Double-click this file once on each PC that will run the program.
rem It runs setup_this_pc.ps1 (see that file for what it does).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_this_pc.ps1"
echo.
pause
