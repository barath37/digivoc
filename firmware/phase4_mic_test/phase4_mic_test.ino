// Phase 4 test: INMP441 mic test over USB Serial cable (no Wi-Fi needed)
// - Hold GPIO 10 button (max 8 s) -> stream 16 kHz 16-bit mono PCM over USB Serial
// - Shows live audio level meter on SSD1306 OLED (SDA=1, SCL=2)
// - Laptop script server/mic_test_serial.py saves mic_test_latest.wav for listening
//
// Arduino IDE: Tools -> USB CDC On Boot -> Enabled

#include <Arduino.h>
#include <ESP_I2S.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#define MIC_SCK_PIN   4
#define MIC_WS_PIN    5
#define MIC_SD_PIN    6
#define BUTTON_PIN    10

#define OLED_SDA_PIN  1
#define OLED_SCL_PIN  2
#define OLED_ADDR     0x3C

#define SAMPLE_RATE   16000
#define MAX_RECORD_MS 8000
#define CHUNK_SAMPLES 512   // 32 ms per chunk at 16 kHz

I2SClass i2sIn;
Adafruit_SSD1306 display(128, 64, &Wire, -1);
bool oledOk = false;

int32_t raw32Buf[CHUNK_SAMPLES];
int16_t pcm16Buf[CHUNK_SAMPLES];

void drawScreen(const char* title, const char* line1, const char* line2, int levelPct = -1) {
  if (!oledOk) return;
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println(title);
  display.drawLine(0, 10, 127, 10, SSD1306_WHITE);

  display.setCursor(0, 16);
  display.println(line1);
  display.setCursor(0, 28);
  display.println(line2);

  if (levelPct >= 0) {
    if (levelPct > 100) levelPct = 100;
    display.drawRect(0, 44, 128, 14, SSD1306_WHITE);
    int fillW = (levelPct * 124) / 100;
    if (fillW > 0) {
      display.fillRect(2, 46, fillW, 10, SSD1306_WHITE);
    }
  }
  display.display();
}

void recordAndStreamUSB() {
  uint32_t tStart = millis();
  size_t totalBytes = 0;
  uint32_t lastOledMs = 0;

  Serial.print("START\n");

  while (digitalRead(BUTTON_PIN) == LOW && (millis() - tStart) < MAX_RECORD_MS) {
    size_t bytesRead = i2sIn.readBytes((char*)raw32Buf, sizeof(raw32Buf));
    size_t samplesRead = bytesRead / sizeof(int32_t);
    if (samplesRead == 0) continue;

    int32_t peak = 0;
    for (size_t i = 0; i < samplesRead; i++) {
      // INMP441 outputs 24-bit signed audio in upper bits of 32-bit slot
      int32_t s = raw32Buf[i] >> 14;
      if (s > 32767) s = 32767;
      if (s < -32768) s = -32768;
      pcm16Buf[i] = (int16_t)s;
      int32_t absS = (s < 0) ? -s : s;
      if (absS > peak) peak = absS;
    }

    size_t outBytes = samplesRead * sizeof(int16_t);
    Serial.printf("DATA:%u\n", (unsigned)outBytes);
    Serial.write((const uint8_t*)pcm16Buf, outBytes);
    totalBytes += outBytes;

    uint32_t now = millis();
    if (now - lastOledMs >= 65) {
      lastOledMs = now;
      int levelPct = (int)((peak * 100L) / 16000L);
      char timeLine[32];
      snprintf(timeLine, sizeof(timeLine), "Rec: %.1fs / 8.0s", (now - tStart) / 1000.0f);
      drawScreen("MIC RECORDING (USB)", timeLine, "Release to save", levelPct);
    }
  }

  Serial.print("END\n");
  Serial.flush();

  uint32_t recMs = millis() - tStart;
  drawScreen("WAITING LAPTOP...", "Saving WAV...", "");

  // Wait up to 3s for laptop confirmation
  uint32_t tWait = millis();
  String ack = "";
  while ((millis() - tWait) < 3000) {
    if (Serial.available()) {
      ack = Serial.readStringUntil('\n');
      ack.trim();
      if (ack.startsWith("SAVED:")) break;
    }
    delay(10);
  }

  if (ack.startsWith("SAVED:")) {
    char msg1[32], msg2[32];
    snprintf(msg1, sizeof(msg1), "Saved %ss WAV", ack.substring(6).c_str());
    snprintf(msg2, sizeof(msg2), "%u B in %lu ms", (unsigned)totalBytes, recMs);
    drawScreen("PHASE 4: SAVED", msg1, msg2);
    delay(2000);
  } else {
    drawScreen("PHASE 4: NO ACK", "Run mic_test_serial", "on laptop first");
    delay(2000);
  }
}

void setup() {
  Serial.begin(921600);
  delay(800);
  Serial.println("[boot] Digivoc Phase 4: USB Serial Mic Test");

  bool hasPsram = psramFound();
  Serial.printf("[boot] PSRAM: %s (%u bytes), Free heap: %u bytes\n",
                hasPsram ? "YES" : "NO",
                hasPsram ? (unsigned)ESP.getPsramSize() : 0U,
                (unsigned)ESP.getFreeHeap());

  Wire.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  oledOk = display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR);
  pinMode(BUTTON_PIN, INPUT_PULLUP);

  uint32_t tI2s = millis();
  i2sIn.setPins(MIC_SCK_PIN, MIC_WS_PIN, -1, MIC_SD_PIN, -1);
  if (!i2sIn.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT)) {
    Serial.printf("[i2s] Mic init FAILED (%lu ms)\n", millis() - tI2s);
    drawScreen("PHASE 4: ERROR", "I2S mic init fail", "Check pins 4,5,6");
    while (true) delay(1000);
  }
  Serial.printf("[i2s] INMP441 ready (SCK=%d WS=%d SD=%d, 16kHz 32b LEFT) in %lu ms\n",
                MIC_SCK_PIN, MIC_WS_PIN, MIC_SD_PIN, millis() - tI2s);

  drawScreen("PHASE 4: USB READY", "Run mic_test_serial", "Hold GPIO10 to rec");
}

void loop() {
  if (digitalRead(BUTTON_PIN) == LOW) {
    delay(30);
    if (digitalRead(BUTTON_PIN) == LOW) {
      recordAndStreamUSB();
      while (digitalRead(BUTTON_PIN) == LOW) {
        delay(20);
      }
      drawScreen("PHASE 4: USB READY", "Run mic_test_serial", "Hold GPIO10 to rec");
    }
  }
  delay(10);
}
