#pragma once

#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#define OLED_WIDTH    128
#define OLED_HEIGHT   64
#define OLED_SDA_PIN  1
#define OLED_SCL_PIN  2
#define OLED_I2C_ADDR 0x3C

enum RobotState {
  STATE_IDLE,
  STATE_LISTENING,
  STATE_THINKING,
  STATE_SPEAKING,
  STATE_ERROR
};

inline const char* robotStateName(RobotState s) {
  switch (s) {
    case STATE_IDLE:      return "IDLE";
    case STATE_LISTENING: return "LISTENING";
    case STATE_THINKING:  return "THINKING";
    case STATE_SPEAKING:  return "SPEAKING";
    case STATE_ERROR:     return "ERROR";
    default:              return "UNKNOWN";
  }
}

class RobotOled {
 public:
  RobotOled() : display_(OLED_WIDTH, OLED_HEIGHT, &Wire, -1) {}

  bool begin() {
    uint32_t t0 = millis();
    Wire.begin(OLED_SDA_PIN, OLED_SCL_PIN);
    Wire.setClock(400000);
    if (!display_.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR)) {
      Serial.printf("[oled] SSD1306 init FAILED after %lu ms\n", millis() - t0);
      return false;
    }
    initialized_ = true;
    Serial.printf("[oled] SSD1306 ready on SDA=%d SCL=%d in %lu ms\n",
                  OLED_SDA_PIN, OLED_SCL_PIN, millis() - t0);
    render();
    return true;
  }

  void setState(RobotState state, const char* customLabel = nullptr) {
    if (state_ != state || customLabel != nullptr) {
      state_ = state;
      customLabel_ = customLabel;
      render();
    }
  }

  RobotState state() const { return state_; }

  void update() {
    if (!initialized_) return;
    uint32_t now = millis();
    if (now - lastFrameAt_ >= 80) {
      render();
    }
  }

 private:
  Adafruit_SSD1306 display_;
  bool initialized_ = false;
  RobotState state_ = STATE_IDLE;
  const char* customLabel_ = nullptr;
  uint32_t lastFrameAt_ = 0;

  void drawAntenna(uint32_t now) {
    display_.drawLine(64, 2, 64, 8, SSD1306_WHITE);
    bool blink = (state_ == STATE_LISTENING || state_ == STATE_THINKING) && ((now / 250) % 2 == 0);
    if (blink) {
      display_.fillCircle(64, 2, 2, SSD1306_WHITE);
    } else {
      display_.drawCircle(64, 2, 2, SSD1306_WHITE);
    }
  }

  void drawHeadFrame() {
    display_.drawRoundRect(24, 8, 80, 44, 8, SSD1306_WHITE);
    display_.fillRect(20, 22, 4, 14, SSD1306_WHITE);
    display_.fillRect(104, 22, 4, 14, SSD1306_WHITE);
  }

  void drawEyes(uint32_t now) {
    const int lx = 46;
    const int rx = 82;
    const int ey = 24;

    if (state_ == STATE_ERROR) {
      display_.drawLine(lx - 5, ey - 5, lx + 5, ey + 5, SSD1306_WHITE);
      display_.drawLine(lx + 5, ey - 5, lx - 5, ey + 5, SSD1306_WHITE);
      display_.drawLine(rx - 5, ey - 5, rx + 5, ey + 5, SSD1306_WHITE);
      display_.drawLine(rx + 5, ey - 5, rx - 5, ey + 5, SSD1306_WHITE);
      return;
    }

    if (state_ == STATE_IDLE) {
      bool blinking = (now % 3500) < 160;
      if (blinking) {
        display_.drawLine(lx - 6, ey, lx + 6, ey, SSD1306_WHITE);
        display_.drawLine(rx - 6, ey, rx + 6, ey, SSD1306_WHITE);
      } else {
        display_.fillCircle(lx, ey, 6, SSD1306_WHITE);
        display_.fillCircle(rx, ey, 6, SSD1306_WHITE);
        display_.fillCircle(lx + 1, ey - 1, 2, SSD1306_BLACK);
        display_.fillCircle(rx + 1, ey - 1, 2, SSD1306_BLACK);
      }
      return;
    }

    if (state_ == STATE_LISTENING) {
      display_.drawCircle(lx, ey, 7, SSD1306_WHITE);
      display_.drawCircle(rx, ey, 7, SSD1306_WHITE);
      display_.fillCircle(lx, ey, 3, SSD1306_WHITE);
      display_.fillCircle(rx, ey, 3, SSD1306_WHITE);

      uint8_t wave = (now / 160) % 3;
      if (wave >= 1) {
        display_.drawLine(14, 24, 14, 34, SSD1306_WHITE);
        display_.drawLine(113, 24, 113, 34, SSD1306_WHITE);
      }
      if (wave >= 2) {
        display_.drawLine(9, 20, 9, 38, SSD1306_WHITE);
        display_.drawLine(118, 20, 118, 38, SSD1306_WHITE);
      }
      return;
    }

    if (state_ == STATE_THINKING) {
      int dx = ((now / 400) % 2 == 0) ? -2 : 2;
      display_.drawRoundRect(lx - 6, ey - 5, 12, 10, 3, SSD1306_WHITE);
      display_.drawRoundRect(rx - 6, ey - 5, 12, 10, 3, SSD1306_WHITE);
      display_.fillCircle(lx + dx, ey, 2, SSD1306_WHITE);
      display_.fillCircle(rx + dx, ey, 2, SSD1306_WHITE);
      return;
    }

    if (state_ == STATE_SPEAKING) {
      display_.fillCircle(lx, ey, 6, SSD1306_WHITE);
      display_.fillCircle(rx, ey, 6, SSD1306_WHITE);
      display_.fillRect(lx - 6, ey + 1, 13, 6, SSD1306_BLACK);
      display_.fillRect(rx - 6, ey + 1, 13, 6, SSD1306_BLACK);
    }
  }

  void drawMouth(uint32_t now) {
    const int mx = 64;
    const int my = 40;

    switch (state_) {
      case STATE_IDLE:
        display_.drawLine(mx - 8, my, mx + 8, my, SSD1306_WHITE);
        display_.drawPixel(mx - 9, my - 1, SSD1306_WHITE);
        display_.drawPixel(mx + 9, my - 1, SSD1306_WHITE);
        break;

      case STATE_LISTENING: {
        int r = 3 + ((now / 150) % 2);
        display_.drawCircle(mx, my, r, SSD1306_WHITE);
        break;
      }

      case STATE_THINKING: {
        uint8_t active = (now / 250) % 3;
        for (uint8_t i = 0; i < 3; i++) {
          int x = mx - 10 + i * 10;
          if (i == active) {
            display_.fillCircle(x, my - 2, 2, SSD1306_WHITE);
          } else {
            display_.drawCircle(x, my, 2, SSD1306_WHITE);
          }
        }
        break;
      }

      case STATE_SPEAKING: {
        int h = 2 + ((now / 110) % 4) * 2;
        display_.drawRoundRect(mx - 10, my - h / 2, 20, h + 2, 2, SSD1306_WHITE);
        break;
      }

      case STATE_ERROR:
        display_.drawLine(mx - 10, my + 2, mx - 4, my - 2, SSD1306_WHITE);
        display_.drawLine(mx - 4, my - 2, mx + 4, my + 2, SSD1306_WHITE);
        display_.drawLine(mx + 4, my + 2, mx + 10, my - 2, SSD1306_WHITE);
        break;
    }
  }

  void drawStatusLabel() {
    const char* label = customLabel_;
    if (label == nullptr) {
      switch (state_) {
        case STATE_IDLE:      label = "READY - HOLD BTN"; break;
        case STATE_LISTENING: label = "LISTENING...";     break;
        case STATE_THINKING:  label = "THINKING...";      break;
        case STATE_SPEAKING:  label = "SPEAKING...";      break;
        case STATE_ERROR:     label = "ERROR - RETRY";    break;
      }
    }
    display_.setTextSize(1);
    display_.setTextColor(SSD1306_WHITE);
    int16_t x1, y1;
    uint16_t w, h;
    display_.getTextBounds(label, 0, 56, &x1, &y1, &w, &h);
    int x = (OLED_WIDTH - (int)w) / 2;
    if (x < 0) x = 0;
    display_.setCursor(x, 56);
    display_.print(label);
  }

  void render() {
    if (!initialized_) return;
    uint32_t now = millis();
    lastFrameAt_ = now;

    display_.clearDisplay();
    drawAntenna(now);
    drawHeadFrame();
    drawEyes(now);
    drawMouth(now);
    drawStatusLabel();
    display_.display();
  }
};
