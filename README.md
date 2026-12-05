# Digivoc — Push-to-Talk Voice Assistant (7th Grade School Demo)

ESP32-S3 Super Mini + FastAPI server using Gemini (`gemini-3.5-flash-lite` and `gemini-3.8-flash-lite-tts`).

## Second Windows 11 Laptop Server Setup

1. **Install Python 3.11+** (ensure `python` is on `PATH`).
2. **Copy the project** (or `server\` folder + `.env.example`) to the second laptop.
3. **Run setup** (creates `server\.venv` and installs `server\requirements.txt`):
   ```bat
   cd server
   setup.bat
   ```
4. **Add your Gemini API key**:
   Copy `.env.example` to `.env` (in the project root or inside `server\`) and set `GEMINI_API_KEY=...`.
5. **Pre-generate the "let me think" clips** (English, Tamil, Hindi):
   ```bat
   cd server
   .venv\Scripts\python.exe generate_fillers.py
   ```
6. **Start the server** (listens on `0.0.0.0:8000`):
   ```bat
   cd server
   start.bat
   ```
7. **Windows Firewall**: When prompted on first run, allow Python/Uvicorn on **Private** networks (or allow inbound TCP port `8000`) so the ESP32-S3 can reach the laptop.
8. **Firmware config**: Copy `firmware\secrets.h.example` to `firmware\secrets.h` and set `WIFI_SSID`, `WIFI_PASSWORD`, `SERVER_HOST` (the laptop's local IP from `ipconfig`), and `SERVER_PORT` (`8000`).
