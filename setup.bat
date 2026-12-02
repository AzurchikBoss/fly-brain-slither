@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ====================================================
echo   Drosophila 783 - Slither.io Setup
echo ====================================================

if not exist "fly-brain\data\2025_Connectivity_783.parquet" (
    echo [1/3] Cloning FlyWire v783 connectome from eonsystemspbc/fly-brain...
    git clone --depth 1 https://github.com/eonsystemspbc/fly-brain.git fly-brain
    if errorlevel 1 (
        echo Failed to clone fly-brain. Make sure Git is installed.
        pause
        exit /b 1
    )
) else (
    echo [1/3] FlyWire v783 connectome already present.
)

if not exist ".venv\Scripts\python.exe" (
    echo [2/3] Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        py -m venv .venv
    )
) else (
    echo [2/3] Virtual environment already present.
)

echo [3/3] Installing Python dependencies...
".venv\Scripts\pip.exe" install -r requirements.txt

echo.
echo Setup complete! Run start_fly.bat and load the extension/ folder in Chrome/Edge.
pause
