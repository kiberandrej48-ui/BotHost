@echo off
setlocal enableextensions

set "SCRIPT_DIR=%~dp0"
set "BASEDISK_PATH=%SCRIPT_DIR%basedisk"

where /q py
if %errorlevel%==0 (
    py "%SCRIPT_DIR%bot.py"
) else (
    python "%SCRIPT_DIR%bot.py"
)
