@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Run setup.bat first.
    exit /b 1
)

.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000
