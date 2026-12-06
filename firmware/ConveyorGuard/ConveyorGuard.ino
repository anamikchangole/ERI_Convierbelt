/**
 * ConveyorGuard AI - Intelligent Cyber-Physical Conveyor Belt Protection System
 * ESP32 Firmware (ESP32 Dev Module / ESP32-WROOM-32)
 *
 * Modular Architecture:
 *  - config.h           : Confirmed GPIO mapping, thresholds, 4s demo timer
 *  - secrets.h          : Local credentials (gitignored, see secrets.example.h)
 *  - sensors.h          : Dual DS18B20 (ROM-addressed async), MPU6500 (WHO_AM_I 0x70),
 *                         A3144 Hall ISR (GPIO32, 1 magnet/rev)
 *  - motor_protection.h : BTS7960 PWM, active-HIGH/LOW buzzer (GPIO13), 4s demo state machine
 *  - comms_protocol.h   : Structured JSON telemetry & authenticated command ACK/NACK handler
 *
 * Safety Note:
 *  - Motor remains disabled during startup, initialization failures, communication timeout,
 *    and latched fault states.
 *  - Genuine hardware faults always take immediate priority over any demonstration timer.
 */

#include <Arduino.h>
#include <esp_task_wdt.h>
#include "config.h"
#include "sensors.h"
#include "motor_protection.h"
#include "comms_protocol.h"
#include "incident_recorder.h"
#include "wifi_telemetry.h"

SensorManager sensorManager;
MotorProtectionController motorController;
CommsProtocol commsProtocol;
OfflineIncidentRecorder incidentRecorder;
WifiTelemetryClient wifiTelemetry;

unsigned long lastTelemetryMs = 0;

void IRAM_ATTR SensorManager::onHallPulseIsr() {
  uint32_t nowUs = (uint32_t)esp_timer_get_time();
  if (_isrPulseCount == 0) {
    // First pulse only latches baseline timestamp; never treat time since boot as 1 rev
    _isrLastPulseUs = nowUs;
    _isrPulseIntervalUs = 0;
    _isrPulseCount = 1;
    _isrNewPulse = true;
    return;
  }
  uint32_t delta = nowUs - _isrLastPulseUs;
  if (delta >= HALL_DEBOUNCE_US) {
    _isrPulseIntervalUs = delta;
    _isrLastPulseUs = nowUs;
    _isrPulseCount++;
    _isrNewPulse = true;
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD_RATE);
  delay(200);

  // Initialize hardware motor protection FIRST so motor stays safely OFF at boot
  motorController.begin();
  commsProtocol.begin();
  incidentRecorder.begin(commsProtocol.getBootEpoch());
  motorController.attachIncidentRecorder(&incidentRecorder);

  // Initialize sensors (MPU6500 @ 0x68, Dual DS18B20 @ GPIO4, A3144 Hall @ GPIO32)
  sensorManager.begin(DEFAULT_PULSES_PER_REV);
  wifiTelemetry.begin();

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
  Serial.print("\",\"boot_epoch\":");
  Serial.print(commsProtocol.getBootEpoch());
  Serial.print(",\"last_cmd_seq\":");
  Serial.print(commsProtocol.getLastCmdSeq());
  Serial.print(",\"operating_mode\":\"");
  Serial.print(operatingModeStr(motorController.getOperatingMode()));
  Serial.print("\",\"standalone_enabled\":");
  Serial.print(motorController.isStandaloneEnabled() ? "true" : "false");
  Serial.print(",\"offline_incidents_pending\":");
  Serial.print(incidentRecorder.getPendingCount());
  Serial.print(",\"system_state\":\"");
  Serial.print(systemStateStr(motorController.getSystemState()));
  Serial.println("\",\"motor_status\":\"STOPPED\",\"hardware_armed\":false}");
}

void loop() {
  esp_task_wdt_reset();

  // 1. Poll and validate incoming signed serial commands (optional in STANDALONE, required in WEBSITE_CONTROLLED)
  commsProtocol.pollSerialCommands(sensorManager, motorController, &incidentRecorder);

  // 2. Non-blocking sensor acquisition (pass minRpm, motor running state, and vibration limit)
  sensorManager.update(
    motorController.getCommandedRpm(),
    motorController.getThresholds().minRpm,
    motorController.isMotorRunning(),
    motorController.getThresholds().maxVibrationRms
  );

  // 3. Autonomous local hardware fault evaluation + offline incident capture + 4s demo timer
  motorController.evaluateProtection(sensorManager);

  // 5. Emit periodic structured JSON telemetry at 5 Hz, 10s Wi-Fi cloud ingest, and sync queued offline incidents
  unsigned long now = millis();
  if (now - lastTelemetryMs >= TELEMETRY_INTERVAL_MS) {
    lastTelemetryMs = now;
    char wifiIp[20];
    wifiTelemetry.copyIpStr(wifiIp, sizeof(wifiIp));
    commsProtocol.sendTelemetry(
      sensorManager,
      motorController,
      &incidentRecorder,
      wifiTelemetry.isEnabled(),
      wifiTelemetry.isConnected(),
      wifiTelemetry.getWifiStatusCode(),
      wifiTelemetry.getDisconnectReason(),
      wifiTelemetry.isAuthOk(),
      wifiTelemetry.getLastHttpCode(),
      wifiTelemetry.getPostCount(),
      wifiTelemetry.getStageStr(),
      wifiIp
    );
    wifiTelemetry.flushSerialLogs();
  }
  wifiTelemetry.maybeQueueTelemetry(sensorManager, motorController, commsProtocol.getBootEpoch());
  commsProtocol.maybeSyncOfflineIncident(incidentRecorder);
}
