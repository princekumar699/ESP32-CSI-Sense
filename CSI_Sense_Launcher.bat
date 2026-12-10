@echo off
title CSI SENSE
color 0B

cd /d "%~dp0"

set "PY_EXE=python"
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
)

echo ============================================
echo             CSI SENSE SYSTEM
echo ============================================
echo.
echo Working directory: %CD%
echo Python: %PY_EXE%
echo.
echo [1/3] Starting Multi-Node Web Server on http://127.0.0.1:5000 ...
start "CSI Sense Web Server" cmd /k ""%PY_EXE%" collect_data.py"

timeout /t 2 /nobreak >nul

echo [2/3] Opening Web Dashboard in browser...
start "" http://127.0.0.1:5000

echo [3/3] Starting 3D Serial Sensing Dashboard...
"%PY_EXE%" esp32_csi_dashboard.py %*

echo.
echo CSI Sense 3D Dashboard has stopped.
pause
