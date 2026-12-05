// Phase 3 test: MAX98357A speaker tone via ESP32 core 3.x ESP_I2S.h
// Amp MAX98357A: BCLK=7, LRC=8, DIN=9
// Button: GPIO 10 to GND (INPUT_PULLUP) -> press to replay 440 Hz tone

#include <Arduino.h>
#include <ESP_I2S.h>
#include <math.h>

#define AMP_BCLK_PIN 7
#define AMP_LRC_PIN  8
#define AMP_DIN_PIN  9
#define BUTTON_PIN   10

#define SAMPLE_RATE  24000
#define TONE_AMP     16000  // Clear desk volume (max 32767)
#define CHUNK_SAMPLES 512

I2SClass i2sOut;
int16_t pcmBuf[CHUNK_SAMPLES];
bool lastBtnState = HIGH;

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
  uint32_t totalSamples = (SAMPLE_RATE * durationMs) / 1000;
  uint32_t generated = 0;
  size_t totalWritten = 0;
  double phase = 0.0;
  const double phaseInc = (2.0 * M_PI * freqHz) / (double)SAMPLE_RATE;

  while (generated < totalSamples) {
    uint32_t count = min((uint32_t)CHUNK_SAMPLES, totalSamples - generated);
    for (uint32_t i = 0; i < count; i++) {
      float env = 1.0f;
      uint32_t idx = generated + i;
      uint32_t fadeSamples = SAMPLE_RATE / 200; // 5 ms
      if (idx < fadeSamples) {
        env = (float)idx / (float)fadeSamples;
      } else if (idx > totalSamples - fadeSamples) {
        env = (float)(totalSamples - idx) / (float)fadeSamples;
      }
      pcmBuf[i] = (int16_t)(sin(phase) * TONE_AMP * env);
      phase += phaseInc;
      if (phase >= 2.0 * M_PI) phase -= 2.0 * M_PI;
    }
    totalWritten += i2sOut.write((const uint8_t*)pcmBuf, count * sizeof(int16_t));
    generated += count;
  }

  // Write a tiny silence tail so the DMA buffer flushes cleanly
  memset(pcmBuf, 0, sizeof(pcmBuf));
  i2sOut.write((const uint8_t*)pcmBuf, 256 * sizeof(int16_t));

  Serial.printf("[spk] Played %.0f Hz for %lu ms (wrote %u bytes, elapsed: %lu ms)\n",
                freqHz, durationMs, (unsigned)totalWritten, millis() - t0);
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

  printHardwareInfo();
  pinMode(BUTTON_PIN, INPUT_PULLUP);

  uint32_t t0 = millis();
  i2sOut.setPins(AMP_BCLK_PIN, AMP_LRC_PIN, AMP_DIN_PIN, -1, -1);
  if (!i2sOut.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_BOTH)) {
    Serial.printf("[i2s] Init FAILED after %lu ms\n", millis() - t0);
    while (true) delay(1000);
  }
  Serial.printf("[i2s] TX ready (BCLK=%d LRC=%d DIN=%d, %d Hz 16-bit MONO BOTH) in %lu ms\n",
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
