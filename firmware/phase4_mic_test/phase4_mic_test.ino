// Phase 4 test: INMP441 mic test only (no speaker output)
// - Hold GPIO 10 button (max 8 s) -> stream 16 kHz 16-bit mono PCM to server /mic-test
// - Shows live audio level meter on SSD1306 OLED (SDA=1, SCL=2)
// - Server saves mic_test_latest.wav on the laptop for listening
//
// Copy ../secrets.h.example to secrets.h inside this folder (or ../secrets.h)
// and fill in WIFI_SSID, WIFI_PASSWORD, SERVER_HOST, SERVER_PORT.

#include <Arduino.h>
#include <WiFi.h>
#include <ESP_I2S.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "secrets.h"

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

bool connectWiFi() {
  uint32_t t0 = millis();
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  drawScreen("PHASE 4: MIC TEST", "Connecting WiFi...", WIFI_SSID);

  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - start) < 15000) {
    delay(250);
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.printf("[wifi] Connect FAILED (status=%d) after %lu ms\n",
                  (int)WiFi.status(), millis() - t0);
    char errLine[32];
    snprintf(errLine, sizeof(errLine), "Status=%d (2.4GHz?)", (int)WiFi.status());
    drawScreen("PHASE 4: WIFI ERR", errLine, "Check secrets.h");
    return false;
  }
  Serial.printf("[wifi] Connected: %s in %lu ms\n",
                WiFi.localIP().toString().c_str(), millis() - t0);
  return true;
}

void sendChunk(WiFiClient& client, const uint8_t* data, size_t len) {
  char hdr[16];
  snprintf(hdr, sizeof(hdr), "%x\r\n", (unsigned)len);
  client.write((const uint8_t*)hdr, strlen(hdr));
  client.write(data, len);
  client.write((const uint8_t*)"\r\n", 2);
}

void recordAndStream() {
  uint32_t tStart = millis();
  if (WiFi.status() != WL_CONNECTED && !connectWiFi()) {
    return;
  }

  WiFiClient client;
  uint32_t tConn = millis();
  if (!client.connect(SERVER_HOST, SERVER_PORT)) {
    Serial.printf("[http] Connect to %s:%d FAILED (%lu ms)\n",
                  SERVER_HOST, SERVER_PORT, millis() - tConn);
    drawScreen("PHASE 4: ERROR", "Server unreachable", SERVER_HOST);
    delay(1500);
    return;
  }
  Serial.printf("[http] Connected to %s:%d in %lu ms\n",
                SERVER_HOST, SERVER_PORT, millis() - tConn);

  client.printf(
    "POST /mic-test HTTP/1.1\r\n"
    "Host: %s:%d\r\n"
    "Content-Type: application/octet-stream\r\n"
    "X-Sample-Rate: %d\r\n"
    "Transfer-Encoding: chunked\r\n"
    "Connection: close\r\n\r\n",
    SERVER_HOST, SERVER_PORT, SAMPLE_RATE
  );

  size_t totalBytes = 0;
  uint32_t lastOledMs = 0;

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
    sendChunk(client, (const uint8_t*)pcm16Buf, outBytes);
    totalBytes += outBytes;

    uint32_t now = millis();
    if (now - lastOledMs >= 65) {
      lastOledMs = now;
      int levelPct = (int)((peak * 100L) / 16000L);
      char timeLine[32];
      snprintf(timeLine, sizeof(timeLine), "Rec: %.1fs / 8.0s", (now - tStart) / 1000.0f);
      drawScreen("MIC RECORDING...", timeLine, "Release to save", levelPct);
    }
  }

  // End chunked HTTP body
  client.write((const uint8_t*)"0\r\n\r\n", 5);
  uint32_t recMs = millis() - tStart;

  uint32_t tResp = millis();
  String statusLine = client.readStringUntil('\n');
  statusLine.trim();
  while (client.connected() && client.available()) {
    client.read();
  }
  client.stop();

  Serial.printf("[mic] Streamed %u bytes in %lu ms | Server: %s (%lu ms)\n",
                (unsigned)totalBytes, recMs, statusLine.c_str(), millis() - tResp);

  if (statusLine.indexOf("200") >= 0) {
    char msg1[32], msg2[32];
    snprintf(msg1, sizeof(msg1), "Saved %.1fs WAV", totalBytes / (float)(SAMPLE_RATE * 2));
    snprintf(msg2, sizeof(msg2), "%u bytes OK", (unsigned)totalBytes);
    drawScreen("PHASE 4: SAVED", msg1, msg2);
    delay(2000);
  } else {
    drawScreen("PHASE 4: ERROR", "Upload failed", statusLine.c_str());
    delay(2000);
  }
}

void setup() {
  Serial.begin(115200);
  delay(800);
  Serial.println("\n=== Digivoc Phase 4: Mic Test ===");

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

  while (!connectWiFi()) {
    delay(3000);
  }
  char ipLine[32];
  snprintf(ipLine, sizeof(ipLine), "IP:%s", WiFi.localIP().toString().c_str());
  drawScreen("PHASE 4: READY", ipLine, "Hold GPIO10 to rec");
}

void loop() {
  if (digitalRead(BUTTON_PIN) == LOW) {
    delay(30);
    if (digitalRead(BUTTON_PIN) == LOW) {
      recordAndStream();
      // Wait for button release if 8s max hit
      while (digitalRead(BUTTON_PIN) == LOW) {
        delay(20);
      }
      char ipLine[32];
      snprintf(ipLine, sizeof(ipLine), "IP:%s", WiFi.localIP().toString().c_str());
      drawScreen("PHASE 4: READY", ipLine, "Hold GPIO10 to rec");
    }
  }
  delay(10);
}
