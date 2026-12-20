@echo off
rem Double-click this file to open the administration screen.
rem Uses the project's Python 3.12 environment, kept outside the project in
rem %USERPROFILE%\.venvs\license-plate ("pythonw" = no black console window).
cd /d "%~dp0"
start "" "%USERPROFILE%\.venvs\license-plate\Scripts\pythonw.exe" admin_ui.py
