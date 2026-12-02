@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ====================================================
echo   Drosophila 783 - FlyWire Brain Server (138k neurons)
echo ====================================================
".venv\Scripts\python.exe" "fly_server.py"
pause
