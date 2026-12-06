#ifndef CONVEYORGUARD_COMMS_PROTOCOL_H
#define CONVEYORGUARD_COMMS_PROTOCOL_H

#include <Arduino.h>
#include "config.h"
#include "sensors.h"
#include "motor_protection.h"

// Lightweight zero-external-dependency JSON line parser & emitter for ESP32 serial.
// Newline-delimited JSON protocol for telemetry and validated control commands.

class CommsProtocol {
public:
  CommsProtocol() : _authToken(DEFAULT_AUTH_TOKEN) {}

  void setAuthToken(const String& token) {
    if (token.length() > 4) _authToken = token;
  }

  void sendTelemetry(const SensorManager& sensors, const MotorProtectionController& motor) {
    const SensorTelemetry& d = sensors.getData();
    const IndicatorStates& ind = motor.getIndicators();
    _telemetrySeq++;

    Serial.print("{\"type\":\"telemetry\"");
    Serial.print(",\"device_id\":\""); Serial.print(DEVICE_ID); Serial.print("\"");
    Serial.print(",\"sequence\":"); Serial.print(_telemetrySeq);
    Serial.print(",\"uptime_ms\":"); Serial.print(millis());
    Serial.print(",\"commanded_rpm\":"); Serial.print(motor.getCommandedRpm(), 1);
    Serial.print(",\"actual_rpm\":"); Serial.print(d.actualRpm, 1);
    Serial.print(",\"motor_current\":"); Serial.print(d.currentA, 3);
    Serial.print(",\"motor_voltage\":"); Serial.print(d.voltageV, 2);
    Serial.print(",\"motor_power\":"); Serial.print(d.powerW, 2);
    Serial.print(",\"temperature\":"); Serial.print(d.temperatureC, 2);
    Serial.print(",\"vibration_rms\":"); Serial.print(d.vibrationRms, 3);
    Serial.print(",\"acceleration_x\":"); Serial.print(d.accelX, 3);
    Serial.print(",\"acceleration_y\":"); Serial.print(d.accelY, 3);
    Serial.print(",\"acceleration_z\":"); Serial.print(d.accelZ, 3);
    Serial.print(",\"pwm_duty\":"); Serial.print(motor.getPwmDutyPct());
    Serial.print(",\"motor_status\":\""); Serial.print(motorStateStr(motor.getMotorState())); Serial.print("\"");
    Serial.print(",\"sensor_health\":{");
    Serial.print("\"INA226\":\""); Serial.print(sensorStatusStr(d.ina226Status)); Serial.print("\",");
    Serial.print("\"MPU6050\":\""); Serial.print(sensorStatusStr(d.mpu6050Status)); Serial.print("\",");
    Serial.print("\"DS18B20\":\""); Serial.print(sensorStatusStr(d.ds18b20Status)); Serial.print("\",");
    Serial.print("\"A3144\":\""); Serial.print(sensorStatusStr(d.hallStatus)); Serial.print("\"");
    Serial.print("}");
    Serial.print(",\"indicators\":{");
    Serial.print("\"green_run\":"); Serial.print(ind.greenRun ? "true" : "false"); Serial.print(",");
    Serial.print("\"red_stop\":"); Serial.print(ind.redStop ? "true" : "false"); Serial.print(",");
    Serial.print("\"yellow_alert\":"); Serial.print(ind.yellowAlert ? "true" : "false"); Serial.print(",");
    Serial.print("\"buzzer\":"); Serial.print(ind.buzzerOn ? "true" : "false");
    Serial.print("}");
    Serial.print(",\"fault_latched\":"); Serial.print(motor.isFaultLatched() ? "true" : "false");
    Serial.print(",\"fault_reason\":\""); Serial.print(motor.getFaultReason()); Serial.print("\"");
    Serial.print(",\"heartbeat_age_ms\":"); Serial.print(motor.getHeartbeatAgeMs());
    Serial.print(",\"shunt_ohms\":"); Serial.print(sensors.getShuntOhms(), 4);
    Serial.println("}");
  }

  void pollSerialCommands(SensorManager& sensors, MotorProtectionController& motor) {
    while (Serial.available() > 0) {
      char c = (char)Serial.read();
      if (c == '\n') {
        _rxBuffer.trim();
        if (_rxBuffer.length() > 0) {
          processCommandLine(_rxBuffer, sensors, motor);
        }
        _rxBuffer = "";
      } else if (c != '\r') {
        if (_rxBuffer.length() < MAX_CMD_LINE_LEN) {
          _rxBuffer += c;
        } else {
          _rxBuffer = "";
          sendAck("unknown", "REJECTED", "COMMAND_TOO_LONG");
        }
      }
    }
  }

private:
  String _rxBuffer;
  String _authToken;
  uint32_t _telemetrySeq = 0;
  uint32_t _lastCmdSeq = 0;

  // Simple JSON string field extractor for flat command payloads
  String extractJsonString(const String& json, const String& key) {
    String pattern = "\"" + key + "\":\"";
    int idx = json.indexOf(pattern);
    if (idx < 0) return "";
    int start = idx + pattern.length();
    int end = json.indexOf("\"", start);
    if (end < 0) return "";
    return json.substring(start, end);
  }

  float extractJsonNumber(const String& json, const String& key, float fallback = -1.0f) {
    String pattern = "\"" + key + "\":";
    int idx = json.indexOf(pattern);
    if (idx < 0) return fallback;
    int start = idx + pattern.length();
    while (start < (int)json.length() && json[start] == ' ') start++;
    int end = start;
    while (end < (int)json.length() &&
           (isDigit(json[end]) || json[end] == '.' || json[end] == '-')) {
      end++;
    }
    if (end == start) return fallback;
    return json.substring(start, end).toFloat();
  }

  void sendAck(const String& cmdId, const char* status, const String& detail) {
    Serial.print("{\"type\":\"ack\"");
    Serial.print(",\"device_id\":\""); Serial.print(DEVICE_ID); Serial.print("\"");
    Serial.print(",\"cmd_id\":\""); Serial.print(cmdId); Serial.print("\"");
    Serial.print(",\"status\":\""); Serial.print(status); Serial.print("\"");
    Serial.print(",\"detail\":\""); Serial.print(detail); Serial.print("\"");
    Serial.print(",\"uptime_ms\":"); Serial.print(millis());
    Serial.println("}");
  }

  void processCommandLine(const String& line, SensorManager& sensors, MotorProtectionController& motor) {
    String cmdId = extractJsonString(line, "cmd_id");
    if (cmdId.length() == 0) cmdId = "none";

    String cmd = extractJsonString(line, "cmd");
    String token = extractJsonString(line, "auth_token");
    long seq = (long)extractJsonNumber(line, "seq", -1.0f);

    if (cmd.length() == 0) {
      sendAck(cmdId, "REJECTED", "INVALID_COMMAND_FORMAT");
      return;
    }

    // Validate authentication token on all control commands
    if (token != _authToken) {
      sendAck(cmdId, "REJECTED", "UNAUTHORIZED_TOKEN");
      return;
    }

    // Anti-replay sequence check (when seq > 0 provided)
    if (seq > 0) {
      if ((uint32_t)seq <= _lastCmdSeq) {
        sendAck(cmdId, "REJECTED", "REPLAY_OR_STALE_SEQUENCE");
        return;
      }
      _lastCmdSeq = (uint32_t)seq;
    }

    // Validated message updates heartbeat
    motor.recordHeartbeat();

    if (cmd == "HEARTBEAT") {
      motor.setHeartbeatMonitoringEnabled(true);
      sendAck(cmdId, "OK", "HEARTBEAT_ACK");
      return;
    }

    if (cmd == "START_MOTOR") {
      float targetRpm = extractJsonNumber(line, "target_rpm", 100.0f);
      String reason;
      if (motor.startMotor(targetRpm, reason)) {
        sendAck(cmdId, "OK", "MOTOR_STARTED");
      } else {
        sendAck(cmdId, "REJECTED", reason);
      }
      return;
    }

    if (cmd == "STOP_MOTOR") {
      motor.stopMotor("COMMAND_STOP");
      sendAck(cmdId, "OK", "MOTOR_STOPPED");
      return;
    }

    if (cmd == "SET_SPEED") {
      float targetRpm = extractJsonNumber(line, "target_rpm", -1.0f);
      String reason;
      if (motor.setSpeed(targetRpm, reason)) {
        sendAck(cmdId, "OK", "SPEED_UPDATED");
      } else {
        sendAck(cmdId, "REJECTED", reason);
      }
      return;
    }

    if (cmd == "EMERGENCY_FAULT") {
      String reason = extractJsonString(line, "reason");
      if (reason.length() == 0) reason = "HOST_PROTECTION_TRIP";
      motor.latchFault(reason);
      sendAck(cmdId, "OK", "FAULT_LATCHED_MOTOR_STOPPED");
      return;
    }

    if (cmd == "RESET_FAULT") {
      String reason;
      if (motor.resetFault(sensors.getData(), reason)) {
        sendAck(cmdId, "OK", "FAULT_RESET_MOTOR_READY_STOPPED");
      } else {
        sendAck(cmdId, "REJECTED", reason);
      }
      return;
    }

    if (cmd == "SET_CALIBRATION") {
      float shunt = extractJsonNumber(line, "shunt_ohms", -1.0f);
      float maxCur = extractJsonNumber(line, "max_current_a", -1.0f);
      float ppr = extractJsonNumber(line, "pulses_per_rev", -1.0f);
      if (shunt > 0.0f && maxCur > 0.0f) {
        if (!sensors.reconfigureINA226(shunt, maxCur)) {
          sendAck(cmdId, "REJECTED", "INA226_CALIBRATION_FAILED");
          return;
        }
      }
      if (ppr >= 1.0f) {
        sensors.setPulsesPerRev((uint8_t)ppr);
      }
      ProtectionThresholds t = motor.getThresholds();
      float limitCur = extractJsonNumber(line, "limit_current_a", -1.0f);
      float limitTemp = extractJsonNumber(line, "limit_temp_c", -1.0f);
      float limitVib = extractJsonNumber(line, "limit_vib_rms", -1.0f);
      float limitRpm = extractJsonNumber(line, "limit_max_rpm", -1.0f);
      if (limitCur > 0.2f) t.maxCurrentA = limitCur;
      if (limitTemp > 25.0f) t.maxTempC = limitTemp;
      if (limitVib > 0.2f) t.maxVibrationRms = limitVib;
      if (limitRpm > 20.0f) t.maxRpm = limitRpm;
      motor.updateThresholds(t);
      sendAck(cmdId, "OK", "CALIBRATION_APPLIED");
      return;
    }

    sendAck(cmdId, "REJECTED", "COMMAND_NOT_ALLOWLISTED");
  }
};

#endif // CONVEYORGUARD_COMMS_PROTOCOL_H
