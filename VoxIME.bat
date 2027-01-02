@echo off
setlocal
chcp 65001 >nul
set "PC_DIR=%~dp0pc"
if exist "%PC_DIR%\.venv\Scripts\pythonw.exe" goto :launch
echo [VoxIME] First launch detected. Running pc\setup_pc.ps1 ...
powershell -NoProfile -ExecutionPolicy Bypass -File "%PC_DIR%\setup_pc.ps1"
if errorlevel 1 (
    echo.
    echo [VoxIME] Setup failed. Please make sure Python 3.12 x64 is installed.
    pause
    exit /b 1
)
:launch
powershell -NoProfile -ExecutionPolicy Bypass -File "%PC_DIR%\run_pc.ps1" %*
if errorlevel 1 (
    echo.
    echo [VoxIME] Launch failed. See %PC_DIR%\logs\voice_pc.log
    pause
    exit /b 1
)
