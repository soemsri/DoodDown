@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting DoodDown Studio (FastAPI Control Plane + Crawler Worker Pool)...
python run_dooddown.py
pause
