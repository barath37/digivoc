// Phase 2 test: OLED robot mascot (SDA=1, SCL=2) + Push-to-talk button (GPIO 10)
// Hold button -> LISTENING
// Release     -> steps through THINKING -> SPEAKING -> ERROR -> IDLE (1.5 s each)

#include <Arduino.h>
#include "robot_oled.h"

#define BUTTON_PIN 10
#define DEBOUNCE_MS 40
#define DEMO_STEP_MS 1500

RobotOled oled;

bool btnStable = false;
bool btnLastRaw = false;
uint32_t btnLastEdgeMs = 0;
uint32_t pressStartedMs = 0;

bool cyclingStates = false;
uint32_t cycleStepStartMs = 0;

void printHardwareInfo() {
  uint32_t t0 = millis();
  bool hasPsram = psramFound();
  size_t psramSize = hasPsram ? ESP.getPsramSize() : 0;
  size_t freeHeap = ESP.getFreeHeap();
  Serial.printf("[boot] PSRAM detected: %s (%u bytes), Free heap: %u bytes (checked in %lu ms)\n",
                hasPsram ? "YES" : "NO",
                (unsigned)psramSize,
                (unsigned)freeHeap,
                millis() - t0);
}

void setup() {
  Serial.begin(115200);
  delay(800);
  Serial.println("\n=== Digivoc Phase 2: OLED Robot + Button ===");

  printHardwareInfo();

  pinMode(BUTTON_PIN, INPUT_PULLUP);
  Serial.printf("[gpio] Button configured on GPIO %d (INPUT_PULLUP)\n", BUTTON_PIN);

  if (!oled.begin()) {
    Serial.println("[error] OLED init failed! Check SDA=1, SCL=2, VCC=3.3V, GND.");
  }
}

void loop() {
  uint32_t now = millis();
  bool rawPressed = (digitalRead(BUTTON_PIN) == LOW);

  if (rawPressed != btnLastRaw) {
    btnLastRaw = rawPressed;
    btnLastEdgeMs = now;
  }

  if ((now - btnLastEdgeMs) >= DEBOUNCE_MS && rawPressed != btnStable) {
    btnStable = rawPressed;
    if (btnStable) {
      pressStartedMs = now;
      cyclingStates = false;
      Serial.printf("[btn] PRESSED at %lu ms -> STATE_LISTENING\n", now);
      oled.setState(STATE_LISTENING);
    } else {
      uint32_t heldMs = now - pressStartedMs;
      Serial.printf("[btn] RELEASED after %lu ms -> STATE_THINKING\n", heldMs);
      oled.setState(STATE_THINKING);
      cyclingStates = true;
      cycleStepStartMs = now;
    }
  }

  if (cyclingStates && (now - cycleStepStartMs) >= DEMO_STEP_MS) {
    cycleStepStartMs = now;
    switch (oled.state()) {
      case STATE_THINKING:
        Serial.printf("[demo] %lu ms -> STATE_SPEAKING\n", now);
        oled.setState(STATE_SPEAKING);
        break;
      case STATE_SPEAKING:
        Serial.printf("[demo] %lu ms -> STATE_ERROR\n", now);
        oled.setState(STATE_ERROR);
        break;
      case STATE_ERROR:
        Serial.printf("[demo] %lu ms -> STATE_IDLE\n", now);
        oled.setState(STATE_IDLE);
        cyclingStates = false;
        break;
      default:
        cyclingStates = false;
        break;
    }
  }

  oled.update();
}
