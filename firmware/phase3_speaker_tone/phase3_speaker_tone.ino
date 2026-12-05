// Phase 3 test: MAX98357A speaker tone via ESP32 core 3.x ESP_I2S.h
// Amp MAX98357A: BCLK=7, LRC=8, DIN=9 (also displays status on OLED SDA=1, SCL=2)
// Button: GPIO 10 to GND (INPUT_PULLUP) -> press to replay 440 Hz tone

#include <Arduino.h>
#include <ESP_I2S.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <math.h>

#define AMP_BCLK_PIN  7
#define AMP_LRC_PIN   8
#define AMP_DIN_PIN   9
#define BUTTON_PIN    10

#define OLED_SDA_PIN  1
#define OLED_SCL_PIN  2
#define OLED_ADDR     0x3C

#define SAMPLE_RATE   24000
#define TONE_AMP      18000
#define CHUNK_FRAMES  256

I2SClass i2sOut;
Adafruit_SSD1306 display(128, 64, &Wire, -1);
bool oledOk = false;

// Stereo interleaved buffer: [L0, R0, L1, R1, ...]
int16_t pcmBuf[CHUNK_FRAMES * 2];
bool lastBtnState = HIGH;

void showStatus(const char* line1, const char* line2 = "", const char* line3 = "") {
  if (!oledOk) return;
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println("PHASE 3: SPEAKER");
  display.drawLine(0, 10, 127, 10, SSD1306_WHITE);
  display.setCursor(0, 18);
  display.println(line1);
  display.setCursor(0, 32);
  display.println(line2);
  display.setCursor(0, 46);
  display.println(line3);
  display.display();
}

void printHardwareInfo() {
  uint32_t t0 = millis();
  bool hasPsram = psramFound();
  size_t psramSize = hasPsram ? ESP.getPsramSize() : 0;
  Serial.printf("[boot] PSRAM: %s (%u bytes), Free heap: %u bytes (%lu ms)\n",
                hasPsram ? "YES" : "NO",
                (unsigned)psramSize,
                (unsigned)ESP.getFreeHeap(),
                millis() - t0);
}

void playTone(float freqHz, uint32_t durationMs) {
  uint32_t t0 = millis();
  uint32_t totalFrames = (SAMPLE_RATE * durationMs) / 1000;
  uint32_t generated = 0;
  size_t totalWritten = 0;
  double phase = 0.0;
  const double phaseInc = (2.0 * M_PI * freqHz) / (double)SAMPLE_RATE;

  char msg[32];
  snprintf(msg, sizeof(msg), "Playing %.0f Hz...", freqHz);
  showStatus("I2S OK (STEREO)", msg, "Check SD->3.3V if mute");

  while (generated < totalFrames) {
    uint32_t count = min((uint32_t)CHUNK_FRAMES, totalFrames - generated);
    for (uint32_t i = 0; i < count; i++) {
      float env = 1.0f;
      uint32_t idx = generated + i;
      uint32_t fadeFrames = SAMPLE_RATE / 200; // 5 ms
      if (idx < fadeFrames) {
        env = (float)idx / (float)fadeFrames;
      } else if (idx > totalFrames - fadeFrames) {
        env = (float)(totalFrames - idx) / (float)fadeFrames;
      }
      int16_t sample = (int16_t)(sin(phase) * TONE_AMP * env);
      pcmBuf[i * 2]     = sample; // Left
      pcmBuf[i * 2 + 1] = sample; // Right
      phase += phaseInc;
      if (phase >= 2.0 * M_PI) phase -= 2.0 * M_PI;
    }
    totalWritten += i2sOut.write((const uint8_t*)pcmBuf, count * 2 * sizeof(int16_t));
    generated += count;
  }

  memset(pcmBuf, 0, sizeof(pcmBuf));
  i2sOut.write((const uint8_t*)pcmBuf, CHUNK_FRAMES * 2 * sizeof(int16_t));

  uint32_t elapsed = millis() - t0;
  Serial.printf("[spk] Played %.0f Hz for %lu ms (wrote %u bytes, elapsed: %lu ms)\n",
                freqHz, durationMs, (unsigned)totalWritten, elapsed);

  snprintf(msg, sizeof(msg), "Wrote %u B", (unsigned)totalWritten);
  showStatus("I2S OK (STEREO)", msg, "Press GPIO10 = tone");
}

void playStartupChime() {
  uint32_t t0 = millis();
  playTone(523.25f, 150); // C5
  playTone(659.25f, 150); // E5
  playTone(783.99f, 200); // G5
  playTone(440.00f, 500); // A4
  Serial.printf("[spk] Chime sequence finished in %lu ms\n", millis() - t0);
}

void setup() {
  Serial.begin(115200);
  delay(800);
  Serial.println("\n=== Digivoc Phase 3: Speaker Tone (ESP_I2S) ===");

  Wire.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  oledOk = display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR);
  showStatus("Booting...", "", "");

  printHardwareInfo();
  pinMode(BUTTON_PIN, INPUT_PULLUP);

  uint32_t t0 = millis();
  i2sOut.setPins(AMP_BCLK_PIN, AMP_LRC_PIN, AMP_DIN_PIN, -1, -1);
  if (!i2sOut.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO)) {
    Serial.printf("[i2s] Init FAILED after %lu ms\n", millis() - t0);
    showStatus("I2S INIT FAILED!", "Check pins 7,8,9", "");
    while (true) delay(1000);
  }
  Serial.printf("[i2s] TX ready (BCLK=%d LRC=%d DIN=%d, %d Hz 16-bit STEREO) in %lu ms\n",
                AMP_BCLK_PIN, AMP_LRC_PIN, AMP_DIN_PIN, SAMPLE_RATE, millis() - t0);

  playStartupChime();
}

void loop() {
  bool btnState = digitalRead(BUTTON_PIN);
  if (lastBtnState == HIGH && btnState == LOW) {
    delay(30);
    if (digitalRead(BUTTON_PIN) == LOW) {
      Serial.println("[btn] Button pressed -> playing 440 Hz tone");
      playTone(440.0f, 600);
    }
  }
  lastBtnState = btnState;
  delay(10);
}
