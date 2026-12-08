# Digivoc — Multilingual Push-to-Talk AI Voice Robot

![Digivoc Hardware Setup](assets/digivoc.jpg)

**Digivoc** is a real-time, push-to-talk **English, Tamil, and Hindi** voice assistant built on an **ESP32-S3 Super Mini** and a **Windows 11 CUDA-accelerated Python AI pipeline** for a 7th-grade science demo.

Hold the button, ask a question in any of the three languages, watch the **OLED robot mascot** react in real time (`STARTING UP` → `IDLE` → `LISTENING` → `THINKING` → `SPEAKING` → `ERROR`), and hear a child-safe, two-sentence spoken answer in a consistent female voice over your laptop or Bluetooth speaker.

---

## Highlights & Architecture

- **Zero-Wi-Fi USB Serial Audio Link (921,600 baud)**: Streams 16 kHz 16-bit mono PCM audio from the ESP32-S3 microphone to the laptop over the USB cable—immune to classroom Wi-Fi, 5 GHz/2.4 GHz mismatches, and Windows Firewall.
- **Auto-Reconnecting Bridge**: If the USB COM port drops or is unplugged, the Python bridge closes it, retries every `1 s`, reconnects automatically, and re-syncs the OLED state.
- **Animated SSD1306 Robot Mascot**: Custom 128×64 OLED expressions for `STARTING UP`, `IDLE` (blinking), `LISTENING` (wide eyes + animated sound waves), `THINKING` (scanning eyes + bouncing dots), `SPEAKING` (animated mouth), and `ERROR` (`X` eyes). Button presses are ignored during `STARTING UP`, `THINKING`, and `SPEAKING`.
- **Hybrid Cloud + Local GPU AI Pipeline**:
  1. **Multilingual Speech Understanding & Answering**: `gemini-3.5-flash-lite` transcribes speech, detects `English`, `Tamil` (Tamil script), or `Hindi` (Devanagari), and answers with the direct fact first in at most 2 short, child-safe sentences (~25 words each). Includes multi-key fallback (`GEMINI_API_KEY` / `GEMINI_API_KEYS`) and automatic session fallback to local **`faster-whisper-small`** (`float16` on CUDA) + local **Ollama** if Gemini hits quota/auth limits (`429`/`403`).
  2. **Instant "Let Me Think" Filler Clips**: Pre-generated language-matched clips (`Mary` for English, `Jaya` for Tamil, `Divya` for Hindi) play immediately while sentence 1 of the answer is synthesized.
  3. **Gapless Sentence-by-Sentence TTS Streaming**: Splits the answer into sentences, synthesizes sentence 1 while the filler plays, starts speaking immediately via a continuous `sounddevice.OutputStream`, and synthesizes sentence 2 in parallel in a background thread so both sentences play back-to-back with **zero gap**.
  4. **Consistent Female Voice (Cloud + Offline CUDA)**: Uses `gemini-3.8-flash-lite-tts` (`v1beta`) with automatic session fallback to local **`ai4bharat/indic-parler-tts`** (`fp16` on CUDA, speakers **Mary** / **Divya** / **Jaya**, loudness-normalized to `0.85` peak) and `facebook/mms-tts-{eng,hin,tam}` as backup.
  5. **Bluetooth-Safe Playback**: Prepends `0.5 s` of silence before audio playback so Bluetooth speakers never clip the first word.

---

## Every Part in the Build

### Hardware
| Component | Details | ESP32-S3 Pins |
| :--- | :--- | :--- |
| **MCU** | ESP32-S3 Super Mini (Arduino ESP32 core 3.x, `ESP_I2S.h`, PSRAM-independent) | Native USB CDC (`Serial`) |
| **Microphone** | INMP441 I2S MEMS (16 kHz, 32-bit slots, left channel) | `SCK=4`, `WS=5`, `SD=6`, `L/R=GND`, `VDD=3.3V` |
| **Display** | SSD1306 128×64 I2C OLED (`0x3C`) | `SDA=1`, `SCL=2`, `VCC=3.3V` |
| **Button** | Tactile push-to-talk switch (`INPUT_PULLUP`) | `GPIO 10` to `GND` |
| **Audio Output** | Laptop built-in speakers or paired Bluetooth speaker | Windows default output |

### Software & Project Files
- **[phase5_full_flow.ino](firmware/phase5_full_flow/phase5_full_flow.ino)** & **[robot_oled.h](firmware/phase5_full_flow/robot_oled.h)** — ESP32-S3 firmware: I2S mic capture, framed USB Serial streaming (`START` / `DATA:<len>` / `END`), OLED mascot state machine, and button lockout during playback.
- **[voice_bridge.py](server/voice_bridge.py)** — Main laptop runner: warms up local models before printing `READY`, manages auto-reconnecting USB Serial, orchestrates LLM + filler + gapless sentence-streaming playback, and logs per-step timings.
- **[gemini_service.py](server/gemini_service.py)** — `gemini-3.5-flash-lite` structured audio/text client, `gemini-3.8-flash-lite-tts` client, comma-separated API key rotation with log redaction, and `STT_MODE` / `TTS_MODE` (`auto`, `gemini`, `local`) fallback logic.
- **[local_stt.py](server/local_stt.py)** — Local `faster-whisper-small` (`float16` CUDA) transcription and language detection.
- **[local_tts.py](server/local_tts.py)** — Local `ai4bharat/indic-parler-tts` (`fp16` CUDA, female speakers Mary/Divya/Jaya) with peak loudness normalization and `facebook/mms-tts-*` backup.
- **[generate_fillers.py](server/generate_fillers.py)** — Pre-generates normalized `"let me think"` raw PCM clips (`server/fillers/`).
- **[main.py](server/main.py)** — Optional FastAPI HTTP server (`GET /health`, `POST /ask`, `GET /filler/{language}`, `GET /audio/{request_id}`).
- **[setup.bat](server/setup.bat)** & **[start_demo.bat](server/start_demo.bat)** — Relative-path Windows scripts to create `server\.venv`, install dependencies, and launch the demo.

---

## Models & Download Links

All local models download automatically on first run (or when running `generate_fillers.py`), or you can inspect/accept terms directly at the links below:

| Role | Model | Source / Link |
| :--- | :--- | :--- |
| **Cloud STT + LLM** | `gemini-3.5-flash-lite` | [Google AI Studio](https://aistudio.google.com/) |
| **Cloud TTS** | `gemini-3.8-flash-lite-tts` | [Google AI Studio](https://aistudio.google.com/) |
| **Local TTS (Primary, Female)** | `ai4bharat/indic-parler-tts` *(gated — accept terms & set `HF_TOKEN`)* | [Hugging Face](https://huggingface.co/ai4bharat/indic-parler-tts) |
| **Local TTS Text Encoder** | `google/flan-t5-large` *(auto-fetched by Indic Parler-TTS)* | [Hugging Face](https://huggingface.co/google/flan-t5-large) |
| **Local STT (Fallback)** | `Systran/faster-whisper-small` | [Hugging Face](https://huggingface.co/Systran/faster-whisper-small) |
| **Local TTS (Backup — English)** | `facebook/mms-tts-eng` | [Hugging Face](https://huggingface.co/facebook/mms-tts-eng) |
| **Local TTS (Backup — Hindi)** | `facebook/mms-tts-hin` | [Hugging Face](https://huggingface.co/facebook/mms-tts-hin) |
| **Local TTS (Backup — Tamil)** | `facebook/mms-tts-tam` | [Hugging Face](https://huggingface.co/facebook/mms-tts-tam) |
| **Local LLM (Offline Fallback)** | Any installed Ollama model *(optional)* | [Ollama Download](https://ollama.com/download) |

---

## Setup & Run

### 1. Firmware (ESP32-S3 Super Mini)
1. In **Arduino IDE**, install the **esp32** board package (version **3.x**) and libraries **Adafruit SSD1306** + **Adafruit GFX Library**.
2. Select board **`ESP32S3 Dev Module`** with:
   - **USB CDC On Boot**: `Enabled`
   - **Flash Size**: `4MB (32Mb)`
   - **Partition Scheme**: `Huge APP (3MB No OTA/1MB SPIFFS)`
3. Open `firmware/phase5_full_flow/phase5_full_flow.ino`, upload it, and **close Arduino Serial Monitor**.

### 2. Laptop Server (Windows 11)
1. Install Python 3.11+ (and CUDA drivers if using an NVIDIA GPU).
2. Create the virtual environment and install dependencies:
   ```bat
   cd server
   setup.bat
   ```
3. Copy `.env.example` to `.env` and fill in your keys:
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   # Optional backup keys (comma-separated):
   # GEMINI_API_KEYS=key1,key2
   # Optional Hugging Face token for gated ai4bharat/indic-parler-tts:
   HF_TOKEN=hf_your_token_here
   STT_MODE=auto
   TTS_MODE=auto
   ```
   *(Local models — `ai4bharat/indic-parler-tts`, `faster-whisper-small`, and `facebook/mms-tts-*` — are downloaded automatically from Hugging Face on first run; set `LOCAL_MODEL_DIR` in `.env` if you want a custom cache folder.)*
4. Pre-generate the three `"let me think"` filler clips:
   ```bat
   server\.venv\Scripts\python.exe server\generate_fillers.py --mode local
   ```

### 3. Running the Demo
1. Plug the ESP32-S3 into the laptop via USB — the OLED turns on and displays **`STARTING UP...`**.
2. Run **`server\start_demo.bat`** (or double-click your Desktop shortcut).
3. Wait until the terminal prints **`READY`** and the OLED switches to **`READY - HOLD BTN`**.
4. Hold the button (up to 8 s), ask a question in **English, Tamil, or Hindi**, and release!
