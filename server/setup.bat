@echo off
cd /d "%~dp0"

python -m venv .venv
if errorlevel 1 (
    echo Failed to create virtual environment. Ensure Python 3.11+ is installed and on PATH.
    exit /b 1
)

.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 exit /b 1

.venv\Scripts\pip.exe install -r requirements.txt
if errorlevel 1 exit /b 1

echo.
echo Setup complete. Next:
echo   1. Copy ..\.env.example to ..\.env (or .env here) and set GEMINI_API_KEY.
echo   2. Run: .venv\Scripts\python.exe generate_fillers.py
echo   3. Run: start.bat
