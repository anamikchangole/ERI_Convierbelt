/**
 * ConveyorGuard AI - Intelligent Cyber-Physical Conveyor Belt Protection System
 * ESP32 Firmware (ESP32 DevKit V1 / ESP32-WROOM-32)
 *
 * Modular Architecture:
 *  - config.h           : GPIO mapping, thresholds, INA226 calibration defaults
 *  - sensors.h          : DS18B20 (async), INA226, MPU6050 (gravity-removed RMS), A3144 Hall ISR
 *  - motor_protection.h : BTS7960 PWM control, LED/Buzzer state table, autonomous latched safety
 *  - comms_protocol.h   : Newline-delimited JSON telemetry & authenticated command ACK/NACK handler
 *
 * Safety Note:
 *  - Motor remains disabled during startup, initialization failures, communication timeout,
 *    and latched fault states.
 *  - Hardware protection remains active even if host Python backend or UI disconnects.
 */

#include <Arduino.h>
#include <esp_task_wdt.h>
#include "config.h"
#include "sensors.h"
#include "motor_protection.h"
#include "comms_protocol.h"

SensorManager sensorManager;
MotorProtectionController motorController;
CommsProtocol commsProtocol;

unsigned long lastTelemetryMs = 0;

void setup() {
  Serial.begin(SERIAL_BAUD_RATE);
  delay(200);

  // Initialize hardware motor protection FIRST so motor stays safely OFF at boot
  motorController.begin();

  // Initialize sensors with configurable INA226 shunt parameters
  sensorManager.begin(
    DEFAULT_INA226_SHUNT_OHMS,
    DEFAULT_INA226_MAX_CURRENT_A,
    DEFAULT_PULSES_PER_REV
  );

  // Configure ESP32 Hardware Task Watchdog (WDT)
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  esp_task_wdt_config_t wdtConfig = {
    .timeout_ms = WDT_TIMEOUT_SECONDS * 1000,
    .idle_core_mask = 0,
    .trigger_panic = true
  };
  esp_task_wdt_init(&wdtConfig);
  esp_task_wdt_add(NULL);
#else
  esp_task_wdt_init(WDT_TIMEOUT_SECONDS, true);
  esp_task_wdt_add(NULL);
#endif

  // Emit boot readiness banner as JSON event
  Serial.print("{\"type\":\"boot\",\"device_id\":\"");
  Serial.print(DEVICE_ID);
  Serial.print("\",\"firmware\":\"");
  Serial.print(FIRMWARE_VERSION);
  Serial.println("\",\"motor_status\":\"STOPPED\"}");
}

void loop() {
  // Feed ESP32 hardware watchdog
  esp_task_wdt_reset();

  // 1. Poll and validate incoming serial commands
  commsProtocol.pollSerialCommands(sensorManager, motorController);

  // 2. Non-blocking sensor acquisition
  sensorManager.update(motorController.getCommandedRpm());

  // 3. Autonomous local hardware fault evaluation
  motorController.evaluateProtection(sensorManager.getData());

  // 4. Emit periodic structured JSON telemetry at 5 Hz
  unsigned long now = millis();
  if (now - lastTelemetryMs >= TELEMETRY_INTERVAL_MS) {
    lastTelemetryMs = now;
    commsProtocol.sendTelemetry(sensorManager, motorController);
  }
}
