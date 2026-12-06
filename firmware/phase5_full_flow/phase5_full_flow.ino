// Phase 5: Full push-to-talk voice assistant flow over USB Serial
// - Mic INMP441: SCK=4, WS=5, SD=6, left channel, 32-bit slots (ESP_I2S.h)
// - OLED SSD1306 128x64 I2C: SDA=1, SCL=2
// - Button: GPIO 10 to GND (INPUT_PULLUP)
// - Audio playback runs on laptop via server/voice_bridge.py (0.5s leading silence for Bluetooth)
// - Button presses are ignored while THINKING or SPEAKING
//
// Arduino IDE: Tools -> USB CDC On Boot -> Enabled

#include <Arduino.h>
#include <ESP_I2S.h>
#include "robot_oled.h"

#define MIC_SCK_PIN   4
#define MIC_WS_PIN    5
#define MIC_SD_PIN    6
#define BUTTON_PIN    10

#define SAMPLE_RATE       16000
#define MAX_RECORD_MS     8000
#define CHUNK_SAMPLES     512     // 32 ms per chunk
#define SERVER_TIMEOUT_MS 35000
#define ERROR_DISPLAY_MS  3000

I2SClass i2sIn;
RobotOled oled;

int32_t raw32Buf[CHUNK_SAMPLES];
int16_t pcm16Buf[CHUNK_SAMPLES];

uint32_t stateEnteredAt = 0;
bool waitingForServer = false;

void recordAndStream() {
  uint32_t tStart = millis();
  oled.setState(STATE_LISTENING);
  Serial.print("START\n");

  while (digitalRead(BUTTON_PIN) == LOW && (millis() - tStart) < MAX_RECORD_MS) {
    size_t bytesRead = i2sIn.readBytes((char*)raw32Buf, sizeof(raw32Buf));
    size_t samplesRead = bytesRead / sizeof(int32_t);
    if (samplesRead == 0) continue;

    for (size_t i = 0; i < samplesRead; i++) {
      int32_t s = raw32Buf[i] >> 14;
      if (s > 32767) s = 32767;
      if (s < -32768) s = -32768;
      pcm16Buf[i] = (int16_t)s;
    }

    size_t outBytes = samplesRead * sizeof(int16_t);
    Serial.printf("DATA:%u\n", (unsigned)outBytes);
    Serial.write((const uint8_t*)pcm16Buf, outBytes);

    oled.update();
  }

  Serial.print("END\n");
  Serial.flush();

  stateEnteredAt = millis();
  waitingForServer = true;
  oled.setState(STATE_THINKING);
}

void handleSerialCommands() {
  while (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd.length() == 0) continue;

    if (cmd == "STARTING") {
      waitingForServer = false;
      stateEnteredAt = millis();
      oled.setState(STATE_THINKING, "STARTING UP...");
    } else if (cmd == "SPEAKING") {
      waitingForServer = false;
      stateEnteredAt = millis();
      oled.setState(STATE_SPEAKING);
    } else if (cmd == "IDLE") {
      waitingForServer = false;
      stateEnteredAt = millis();
      oled.setState(STATE_IDLE);
    } else if (cmd.startsWith("ERROR:")) {
      waitingForServer = false;
      stateEnteredAt = millis();
      String msg = cmd.substring(6);
      oled.setState(STATE_ERROR, msg.c_str());
    }
  }
}

void setup() {
  Serial.begin(921600);
  delay(800);
  Serial.println("[boot] Digivoc Phase 5: Full Flow");

  bool hasPsram = psramFound();
  Serial.printf("[boot] PSRAM: %s (%u bytes), Free heap: %u bytes\n",
                hasPsram ? "YES" : "NO",
                hasPsram ? (unsigned)ESP.getPsramSize() : 0U,
                (unsigned)ESP.getFreeHeap());

  pinMode(BUTTON_PIN, INPUT_PULLUP);
  oled.begin();

  uint32_t tI2s = millis();
  i2sIn.setPins(MIC_SCK_PIN, MIC_WS_PIN, -1, MIC_SD_PIN, -1);
  if (!i2sIn.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT)) {
    Serial.printf("[i2s] Mic init FAILED (%lu ms)\n", millis() - tI2s);
    oled.setState(STATE_ERROR, "MIC INIT FAIL");
    while (true) {
      oled.update();
      delay(50);
    }
  }
  Serial.printf("[i2s] INMP441 ready (SCK=%d WS=%d SD=%d, 16kHz 32b LEFT) in %lu ms\n",
                MIC_SCK_PIN, MIC_WS_PIN, MIC_SD_PIN, millis() - tI2s);

  stateEnteredAt = millis();
  waitingForServer = false;
  oled.setState(STATE_THINKING, "STARTING UP...");
}

void loop() {
  handleSerialCommands();

  uint32_t now = millis();
  RobotState st = oled.state();

  // Auto-recover from ERROR after 3s
  if (st == STATE_ERROR && (now - stateEnteredAt) >= ERROR_DISPLAY_MS) {
    oled.setState(STATE_IDLE);
    stateEnteredAt = now;
  }

  // Timeout only while waiting for an active request response
  if (waitingForServer && (now - stateEnteredAt) >= SERVER_TIMEOUT_MS) {
    waitingForServer = false;
    oled.setState(STATE_ERROR, "NO SERVER");
    stateEnteredAt = now;
  }

  // Only accept button presses in IDLE (ignore during STARTING UP / THINKING / SPEAKING)
  if (!waitingForServer && oled.state() == STATE_IDLE && digitalRead(BUTTON_PIN) == LOW) {
    delay(30);
    if (digitalRead(BUTTON_PIN) == LOW) {
      recordAndStream();
      // Wait for release if 8s max hit
      while (digitalRead(BUTTON_PIN) == LOW) {
        oled.update();
        delay(20);
      }
    }
  }

  oled.update();
  delay(10);
}
