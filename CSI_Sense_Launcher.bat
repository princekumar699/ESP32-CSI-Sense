@echo off
title CSI SENSE
color 0B

cd /d C:\ESP32_CSI

echo ============================================
echo             CSI SENSE SYSTEM
echo ============================================
echo.
echo Starting CSI dashboard...
echo.

start "" http://localhost:5000

python esp32_csi_dashboard.py

echo.
echo CSI Sense has stopped.
pause