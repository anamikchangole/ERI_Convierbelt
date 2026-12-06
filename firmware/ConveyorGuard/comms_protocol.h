#ifndef CONVEYORGUARD_COMMS_PROTOCOL_H
#define CONVEYORGUARD_COMMS_PROTOCOL_H

#include "config.h"
#include "incident_recorder.h"
#include "motor_protection.h"
#include "sensors.h"
#include <Arduino.h>
#include <Preferences.h>
#include <mbedtls/md.h>

// Structured newline-delimited JSON parser & emitter for ESP32 serial (115200
// baud). Validates device_id, auth_token, anti-replay boot_epoch + cmd_id +
// seq, expiry, and mandatory HMAC-SHA256.

struct ParsedJsonKv {
  String key;
  String val;
  bool isString = false;
  bool isNull = false;
};

class CommsProtocol {
public:
  CommsProtocol()
      : _authToken(DEFAULT_AUTH_TOKEN), _hmacSecret(DEFAULT_HMAC_SECRET) {}

  void begin() {
    Preferences prefs;
    if (prefs.begin("cg_sec", false)) {
      _bootEpoch = prefs.getUInt("epoch", 0) + 1;
      prefs.putUInt("epoch", _bootEpoch);
      prefs.end();
    } else {
      _bootEpoch = 1;
    }
  }

  uint32_t getBootEpoch() const { return _bootEpoch; }
  uint32_t getLastCmdSeq() const { return _lastCmdSeq; }

  void sendTelemetry(const SensorManager &sensors,
                     const MotorProtectionController &motor,
                     const OfflineIncidentRecorder *recorder = nullptr,
                     bool wifiEnabled = false,
                     bool wifiConnected = false,
                     int wifiStatusCode = 0,
                     int wifiReason = 0,
                     bool wifiAuthOk = false,
                     int wifiHttpCode = 0,
                     uint32_t wifiPosts = 0,
                     const char *wifiStage = "DISABLED",
                     const char *wifiIp = "") {
    const SensorTelemetry &d = sensors.getData();
    const IndicatorStates &ind = motor.getIndicators();
    SystemState sysState = motor.getSystemState();
    _telemetrySeq++;

    Serial.print("{\"type\":\"telemetry\"");
    Serial.print(",\"device_id\":\"");
    Serial.print(DEVICE_ID);
    Serial.print("\"");
    Serial.print(",\"sequence\":");
    Serial.print(_telemetrySeq);
    Serial.print(",\"uptime_ms\":");
    Serial.print(millis());
    Serial.print(",\"commanded_rpm\":");
    Serial.print(motor.getCommandedRpm(), 1);
    Serial.print(",\"actual_rpm\":");
    Serial.print(d.actualRpm, 1);
    Serial.print(",\"motor_current\":null");
    Serial.print(",\"motor_voltage\":null");
    Serial.print(",\"motor_power\":null");

    Serial.print(",\"temperature\":");
    printFloatOrNull(d.temperatureC, 2);
    Serial.print(",\"temperature_1\":");
    printFloatOrNull(d.temperature1C, 2);
    Serial.print(",\"temperature_2\":");
    printFloatOrNull(d.temperature2C, 2);
    Serial.print(",\"temperature_difference\":");
    printFloatOrNull(d.tempDiffC, 2);
    Serial.print(",\"temperature_1_status\":\"");
    Serial.print(sensorStatusStr(d.temp1Status));
    Serial.print("\"");
    Serial.print(",\"temperature_2_status\":\"");
    Serial.print(sensorStatusStr(d.temp2Status));
    Serial.print("\"");
    Serial.print(",\"ds18b20_1_rom\":\"");
    Serial.print(d.rom1Hex);
    Serial.print("\"");
    Serial.print(",\"ds18b20_2_rom\":\"");
    Serial.print(d.rom2Hex);
    Serial.print("\"");

    Serial.print(",\"vibration_rms\":");
    Serial.print(d.vibrationRms, 3);
    Serial.print(",\"vibration_status\":\"");
    Serial.print(vibrationStatusStr(d.vibrationStatus));
    Serial.print("\"");
    Serial.print(",\"acceleration_x\":");
    Serial.print(d.accelX, 3);
    Serial.print(",\"acceleration_y\":");
    Serial.print(d.accelY, 3);
    Serial.print(",\"acceleration_z\":");
    Serial.print(d.accelZ, 3);
    Serial.print(",\"accel_magnitude\":");
    Serial.print(d.accelMagnitude, 3);
    Serial.print(",\"raw_accel_x\":");
    Serial.print(d.rawAccelX);
    Serial.print(",\"raw_accel_y\":");
    Serial.print(d.rawAccelY);
    Serial.print(",\"raw_accel_z\":");
    Serial.print(d.rawAccelZ);
    Serial.print(",\"mpu_who_am_i\":\"0x");
    if (d.mpuWhoAmI < 16)
      Serial.print("0");
    Serial.print(d.mpuWhoAmI, HEX);
    Serial.print("\"");
    Serial.print(",\"mpu_accel_range_g\":");
    Serial.print(d.mpuAccelRangeG);
    Serial.print(",\"mpu_accel_config_reg\":\"0x");
    if (d.mpuAccelConfigReg < 16)
      Serial.print("0");
    Serial.print(d.mpuAccelConfigReg, HEX);
    Serial.print("\"");
    Serial.print(",\"mpu_pwr_mgmt_1_reg\":\"0x");
    if (d.mpuPwrMgmt1Reg < 16)
      Serial.print("0");
    Serial.print(d.mpuPwrMgmt1Reg, HEX);
    Serial.print("\"");
    Serial.print(",\"mpu_config_valid\":");
    Serial.print(d.mpuConfigValid ? "true" : "false");
    Serial.print(",\"mpu_reset_detected\":");
    Serial.print(d.mpuResetDetected ? "true" : "false");
    Serial.print(",\"mpu_reset_count\":");
    Serial.print(d.mpuResetCount);
    Serial.print(",\"mpu_cal_status\":\"");
    Serial.print(mpuCalStatusStr(d.mpuCalStatus));
    Serial.print("\"");
    Serial.print(",\"mpu_gravity_baseline\":");
    Serial.print(d.gravityBaselineMag, 3);

    Serial.print(",\"pwm_duty\":");
    Serial.print(motor.getAppliedPwmDutyPct());
    Serial.print(",\"calculated_pwm_duty\":");
    Serial.print(motor.getPwmDutyPct());
    Serial.print(",\"applied_pwm_duty\":");
    Serial.print(motor.getAppliedPwmDutyPct());
    Serial.print(",\"pwm_initialized\":");
    Serial.print(motor.isPwmInitialized() ? "true" : "false");
    Serial.print(",\"r_en_state\":");
    Serial.print(motor.getREnState() ? "true" : "false");
    Serial.print(",\"l_en_state\":");
    Serial.print(motor.getLEnState() ? "true" : "false");
    Serial.print(",\"lpwm_state\":");
    Serial.print(motor.getLpwmState() ? "true" : "false");
    Serial.print(",\"drive_output_mode\":\"");
    Serial.print(driveOutputModeStr(motor.getDriveMode()));
    Serial.print("\"");
    Serial.print(",\"ledc_actual_freq_hz\":");
    Serial.print(motor.getLedcActualFreqHz());
    Serial.print(",\"ledc_read_duty_raw\":");
    Serial.print(motor.getLedcReadDutyRaw());
    Serial.print(",\"motor_start_requested\":");
    Serial.print(motor.isMotorStartRequested() ? "true" : "false");
    Serial.print(",\"motor_start_accepted\":");
    Serial.print(motor.isMotorStartAccepted() ? "true" : "false");
    Serial.print(",\"hall_pulse_count\":");
    Serial.print(d.pulseCount);
    Serial.print(",\"hall_pin_state\":");
    Serial.print(d.hallPinState ? "true" : "false");
    Serial.print(",\"hall_last_pulse_age_ms\":");
    Serial.print(d.hallLastPulseAgeMs);
    Serial.print(",\"hall_operation_established\":");
    Serial.print(d.hallOperationEstablished ? "true" : "false");
    Serial.print(",\"last_run_hall_delta\":");
    Serial.print(motor.getLastRunHallDelta());
    Serial.print(",\"last_run_max_rpm\":");
    Serial.print(motor.getLastRunMaxRpm(), 2);
    Serial.print(",\"last_run_peak_vib\":");
    Serial.print(motor.getLastRunPeakVib(), 4);
    Serial.print(",\"last_diag_conclusion\":\"");
    Serial.print(motor.getLastDiagConclusion());
    Serial.print("\"");
    Serial.print(",\"diag_active\":");
    Serial.print(motor.isDiagActive() ? "true" : "false");
    Serial.print(",\"motor_status\":\"");
    Serial.print(motorStateStr(sysState, motor.getCommandedRpm()));
    Serial.print("\"");
    Serial.print(",\"operating_mode\":\"");
    Serial.print(operatingModeStr(motor.getOperatingMode()));
    Serial.print("\"");
    Serial.print(",\"standalone_enabled\":");
    Serial.print(motor.isStandaloneEnabled() ? "true" : "false");
    Serial.print(",\"standalone_target_rpm\":");
    Serial.print(motor.getThresholds().standaloneTargetRpm, 1);
    Serial.print(",\"system_state\":\"");
    Serial.print(systemStateStr(sysState));
    Serial.print("\"");
    Serial.print(",\"hardware_armed\":");
    Serial.print(motor.isHardwareArmed() ? "true" : "false");

    Serial.print(",\"sensor_health\":{");
    Serial.print("\"MPU6050\":\"");
    Serial.print(sensorStatusStr(d.mpu6500Status));
    Serial.print("\",");
    Serial.print("\"MPU6500\":\"");
    Serial.print(sensorStatusStr(d.mpu6500Status));
    Serial.print("\",");
    Serial.print("\"DS18B20\":\"");
    Serial.print(sensorStatusStr(d.ds18b20Status));
    Serial.print("\",");
    Serial.print("\"DS18B20_1\":\"");
    Serial.print(sensorStatusStr(d.temp1Status));
    Serial.print("\",");
    Serial.print("\"DS18B20_2\":\"");
    Serial.print(sensorStatusStr(d.temp2Status));
    Serial.print("\",");
    Serial.print("\"A3144\":\"");
    Serial.print(sensorStatusStr(d.hallStatus));
    Serial.print("\"");
    Serial.print("}");

    Serial.print(",\"indicators\":{");
    Serial.print("\"green_run\":");
    Serial.print(ind.greenRun ? "true" : "false");
    Serial.print(",");
    Serial.print("\"red_stop\":");
    Serial.print(ind.redStop ? "true" : "false");
    Serial.print(",");
    Serial.print("\"yellow_alert\":");
    Serial.print(ind.yellowAlert ? "true" : "false");
    Serial.print(",");
    Serial.print("\"buzzer\":");
    Serial.print(ind.buzzerOn ? "true" : "false");
    Serial.print("}");

    Serial.print(",\"fault_latched\":");
    Serial.print(motor.isFaultLatched() ? "true" : "false");
    Serial.print(",\"genuine_fault_active\":");
    Serial.print(motor.isGenuineFaultActive() ? "true" : "false");
    Serial.print(",\"fault_reason\":\"");
    Serial.print(motor.getFaultReason());
    Serial.print("\"");
    Serial.print(",\"motor_shutdown_reason\":\"");
    Serial.print(motor.getMotorShutdownReason());
    Serial.print("\"");
    Serial.print(",\"heartbeat_age_ms\":");
    Serial.print(motor.getHeartbeatAgeMs());
    Serial.print(",\"boot_epoch\":");
    Serial.print(_bootEpoch);
    Serial.print(",\"last_cmd_seq\":");
    Serial.print(_lastCmdSeq);
    Serial.print(",\"demo_speed_reduction_factor\":");
    Serial.print(motor.getThresholds().demoSpeedReductionFactor, 2);
    Serial.print(",\"min_start_duty_pct\":");
    Serial.print(motor.getThresholds().minStartDutyPct);
    Serial.print(",\"min_running_duty_pct\":");
    Serial.print(motor.getThresholds().minRunningDutyPct);
    Serial.print(",\"max_running_duty_pct\":");
    Serial.print(motor.getThresholds().maxRunningDutyPct);
    Serial.print(",\"kickstart_duration_ms\":");
    Serial.print(motor.getThresholds().kickstartDurationMs);
    Serial.print(",\"buzzer_active_high\":");
    Serial.print(motor.getThresholds().buzzerActiveHigh ? "true" : "false");

    Serial.print(",\"active_scenario\":\"");
    Serial.print(motor.getActiveScenario());
    Serial.print("\"");
    Serial.print(",\"active_subtype\":\"");
    Serial.print(motor.getActiveSubtype());
    Serial.print("\"");
    Serial.print(",\"scenario_run_id\":\"");
    Serial.print(motor.getScenarioRunId());
    Serial.print("\"");
    Serial.print(",\"scenario_state\":\"");
    Serial.print(motor.getDemoStateStr());
    Serial.print("\"");
    Serial.print(",\"scenario_elapsed_ms\":");
    Serial.print(motor.getScenarioElapsedMs());
    Serial.print(",\"scenario_remaining_ms\":");
    Serial.print(motor.getScenarioRemainingMs());

    Serial.print(",\"last_ack_cmd_id\":\"");
    Serial.print(_lastAckCmdId);
    Serial.print("\"");
    Serial.print(",\"last_ack_status\":\"");
    Serial.print(_lastAckStatus);
    Serial.print("\"");
    Serial.print(",\"last_ack_detail\":\"");
    Serial.print(_lastAckDetail);
    Serial.print("\"");
    if (recorder != nullptr) {
      Serial.print(",\"offline_incidents_pending\":");
      Serial.print(recorder->getPendingCount());
      Serial.print(",\"offline_incidents_total\":");
      Serial.print(recorder->getTotalRecorded());
      Serial.print(",\"offline_storage_ready\":");
      Serial.print(recorder->isStorageReady() ? "true" : "false");
    }
    Serial.print(",\"wifi_enabled\":");
    Serial.print(wifiEnabled ? "true" : "false");
    Serial.print(",\"wifi_connected\":");
    Serial.print(wifiConnected ? "true" : "false");
    Serial.print(",\"wifi_status_code\":");
    Serial.print(wifiStatusCode);
    Serial.print(",\"wifi_reason\":");
    Serial.print(wifiReason);
    Serial.print(",\"wifi_auth_ok\":");
    Serial.print(wifiAuthOk ? "true" : "false");
    Serial.print(",\"wifi_http_code\":");
    Serial.print(wifiHttpCode);
    Serial.print(",\"wifi_posts\":");
    Serial.print(wifiPosts);
    Serial.print(",\"wifi_stage\":\"");
    Serial.print(wifiStage != nullptr ? wifiStage : "UNKNOWN");
    Serial.print("\",\"wifi_ip\":\"");
    Serial.print(wifiIp != nullptr ? wifiIp : "");
    Serial.println("\"}");
  }

  void maybeSyncOfflineIncident(OfflineIncidentRecorder &recorder) {
    if (recorder.getPendingCount() == 0)
      return;
    unsigned long now = millis();
    if (_lastOfflineSyncEmitMs > 0 &&
        (now - _lastOfflineSyncEmitMs) < OFFLINE_SYNC_RETRY_INTERVAL_MS) {
      return;
    }
    String jsonLine, offId;
    if (recorder.peekOldest(jsonLine, offId)) {
      _lastOfflineSyncEmitMs = now;
      Serial.println(jsonLine);
    }
  }

  void pollSerialCommands(SensorManager &sensors,
                          MotorProtectionController &motor,
                          OfflineIncidentRecorder *recorder = nullptr) {
    while (Serial.available() > 0) {
      char c = (char)Serial.read();
      if (c == '\n') {
        _rxBuffer.trim();
        if (_rxBuffer.length() > 0) {
          processCommandLine(_rxBuffer, sensors, motor, recorder);
        }
        _rxBuffer = "";
      } else if (c != '\r') {
        if (_rxBuffer.length() < MAX_CMD_LINE_LEN) {
          _rxBuffer += c;
        } else {
          _rxBuffer = "";
          sendAck("unknown", "REJECTED", "COMMAND_TOO_LONG", motor);
        }
      }
    }
  }

private:
  static const int MAX_KV = 24;
  String _rxBuffer;
  String _authToken;
  String _hmacSecret;
  uint32_t _telemetrySeq = 0;
  uint32_t _bootEpoch = 1;
  uint32_t _lastCmdSeq = 0;
  unsigned long _lastOfflineSyncEmitMs = 0;
  String _seenCmdIds[CMD_REPLAY_CACHE_SIZE];
  int _seenCmdWriteIdx = 0;
  String _lastAckCmdId = "";
  String _lastAckStatus = "NONE";
  String _lastAckDetail = "NONE";

  void printFloatOrNull(float val, int decimals) const {
    if (isnan(val) || isinf(val)) {
      Serial.print("null");
    } else {
      Serial.print(val, decimals);
    }
  }

  static bool constantTimeEquals(const String &a, const String &b) {
    if (a.length() != b.length())
      return false;
    uint8_t diff = 0;
    for (unsigned int i = 0; i < a.length(); i++) {
      diff |= (uint8_t)(a[i] ^ b[i]);
    }
    return diff == 0;
  }

  bool isDuplicateCmdId(const String &cmdId) const {
    for (int i = 0; i < CMD_REPLAY_CACHE_SIZE; i++) {
      if (_seenCmdIds[i].length() > 0 && _seenCmdIds[i] == cmdId) {
        return true;
      }
    }
    return false;
  }

  void rememberCmdId(const String &cmdId) {
    _seenCmdIds[_seenCmdWriteIdx] = cmdId;
    _seenCmdWriteIdx = (_seenCmdWriteIdx + 1) % CMD_REPLAY_CACHE_SIZE;
  }

  // Strict top-level JSON object parser supporting quoted strings, escapes,
  // numbers, booleans, and null.
  bool parseJsonObject(const String &json, ParsedJsonKv *outKvs,
                       int &outCount) {
    outCount = 0;
    int n = (int)json.length();
    int pos = 0;
    auto skipWs = [&]() {
      while (pos < n && (json[pos] == ' ' || json[pos] == '\t' ||
                         json[pos] == '\r' || json[pos] == '\n')) {
        pos++;
      }
    };
    auto readQuoted = [&](String &out) -> bool {
      if (pos >= n || json[pos] != '"')
        return false;
      pos++;
      out = "";
      while (pos < n) {
        char ch = json[pos++];
        if (ch == '\\' && pos < n) {
          char esc = json[pos++];
          if (esc == '"' || esc == '\\' || esc == '/')
            out += esc;
          else if (esc == 'n')
            out += '\n';
          else if (esc == 't')
            out += '\t';
          else
            out += esc;
        } else if (ch == '"') {
          return true;
        } else {
          out += ch;
        }
      }
      return false;
    };

    skipWs();
    if (pos >= n || json[pos] != '{')
      return false;
    pos++;
    skipWs();
    if (pos < n && json[pos] == '}')
      return true;

    while (pos < n) {
      skipWs();
      String key;
      if (!readQuoted(key))
        return false;
      skipWs();
      if (pos >= n || json[pos] != ':')
        return false;
      pos++;
      skipWs();
      if (pos >= n)
        return false;

      ParsedJsonKv kv;
      kv.key = key;
      if (json[pos] == '"') {
        kv.isString = true;
        if (!readQuoted(kv.val))
          return false;
      } else if (json[pos] == '{' || json[pos] == '[') {
        char openCh = json[pos];
        char closeCh = (openCh == '{') ? '}' : ']';
        int depth = 0;
        bool inStr = false;
        int start = pos;
        while (pos < n) {
          char ch = json[pos++];
          if (ch == '\\' && inStr && pos < n) {
            pos++;
            continue;
          }
          if (ch == '"')
            inStr = !inStr;
          else if (!inStr) {
            if (ch == openCh)
              depth++;
            else if (ch == closeCh) {
              depth--;
              if (depth == 0)
                break;
            }
          }
        }
        if (depth != 0)
          return false;
        kv.val = json.substring(start, pos);
      } else {
        int start = pos;
        while (pos < n && json[pos] != ',' && json[pos] != '}' &&
               json[pos] != ' ' && json[pos] != '\t') {
          pos++;
        }
        kv.val = json.substring(start, pos);
        if (kv.val == "null")
          kv.isNull = true;
      }

      if (outCount < MAX_KV) {
        outKvs[outCount++] = kv;
      }
      skipWs();
      if (pos < n && json[pos] == ',') {
        pos++;
        continue;
      }
      if (pos < n && json[pos] == '}') {
        return true;
      }
      return false;
    }
    return false;
  }

  static String getStr(const ParsedJsonKv *kvs, int count, const char *key,
                       const char *fallback = "") {
    for (int i = 0; i < count; i++) {
      if (kvs[i].key == key && !kvs[i].isNull)
        return kvs[i].val;
    }
    return String(fallback);
  }

  static float getFloat(const ParsedJsonKv *kvs, int count, const char *key,
                        float fallback = -1.0f) {
    for (int i = 0; i < count; i++) {
      if (kvs[i].key == key && !kvs[i].isNull && kvs[i].val.length() > 0) {
        return kvs[i].val.toFloat();
      }
    }
    return fallback;
  }

  static long getLong(const ParsedJsonKv *kvs, int count, const char *key,
                      long fallback = -1L) {
    for (int i = 0; i < count; i++) {
      if (kvs[i].key == key && !kvs[i].isNull && kvs[i].val.length() > 0) {
        return kvs[i].val.toInt();
      }
    }
    return fallback;
  }

  static bool hasKey(const ParsedJsonKv *kvs, int count, const char *key) {
    for (int i = 0; i < count; i++) {
      if (kvs[i].key == key && !kvs[i].isNull)
        return true;
    }
    return false;
  }

  static bool getBool(const ParsedJsonKv *kvs, int count, const char *key,
                      bool fallback = false) {
    for (int i = 0; i < count; i++) {
      if (kvs[i].key == key && !kvs[i].isNull) {
        return (kvs[i].val == "true" || kvs[i].val == "1");
      }
    }
    return fallback;
  }

  static bool isHeaderOrAuthKey(const String &k) {
    return (k == "cmd_id" || k == "cmd" || k == "seq" || k == "device_id" ||
            k == "ttl_ms" || k == "boot_epoch" || k == "esp_deadline_ms" ||
            k == "auth_token" || k == "hmac_signature");
  }

  static String buildCanonicalParams(const ParsedJsonKv *kvs, int count) {
    ParsedJsonKv params[MAX_KV];
    int pCount = 0;
    for (int i = 0; i < count; i++) {
      if (!kvs[i].isNull && !isHeaderOrAuthKey(kvs[i].key)) {
        params[pCount++] = kvs[i];
      }
    }
    for (int i = 0; i < pCount - 1; i++) {
      for (int j = i + 1; j < pCount; j++) {
        if (params[j].key < params[i].key) {
          ParsedJsonKv tmp = params[i];
          params[i] = params[j];
          params[j] = tmp;
        }
      }
    }
    String out = "";
    for (int i = 0; i < pCount; i++) {
      if (i > 0)
        out += "&";
      out += params[i].key + "=" + params[i].val;
    }
    return out;
  }

  bool verifyHmacSignature(const String &cmdId, const String &cmd, long seq,
                           const String &deviceId, long expiresInMs,
                           long bootEpoch, long espDeadlineMs,
                           const ParsedJsonKv *kvs, int kvCount,
                           const String &providedSigHex) const {
    if (_hmacSecret.length() == 0 || providedSigHex.length() != 64)
      return false;
    String paramsCanonical = buildCanonicalParams(kvs, kvCount);
    String msg = cmdId + ":" + cmd + ":" + String(seq) + ":" + deviceId + ":" +
                 String(expiresInMs) + ":" + String(bootEpoch) + ":" +
                 String(espDeadlineMs) + ":" + paramsCanonical;

    uint8_t digest[32];
    mbedtls_md_context_t ctx;
    mbedtls_md_init(&ctx);
    const mbedtls_md_info_t *info =
        mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (!info || mbedtls_md_setup(&ctx, info, 1) != 0) {
      mbedtls_md_free(&ctx);
      return false;
    }
    mbedtls_md_hmac_starts(&ctx, (const unsigned char *)_hmacSecret.c_str(),
                           _hmacSecret.length());
    mbedtls_md_hmac_update(&ctx, (const unsigned char *)msg.c_str(),
                           msg.length());
    mbedtls_md_hmac_finish(&ctx, digest);
    mbedtls_md_free(&ctx);

    static const char hex[] = "0123456789abcdef";
    char expectedHex[65];
    for (int i = 0; i < 32; i++) {
      expectedHex[i * 2] = hex[(digest[i] >> 4) & 0x0F];
      expectedHex[i * 2 + 1] = hex[digest[i] & 0x0F];
    }
    expectedHex[64] = '\0';

    String lowerProvided = providedSigHex;
    lowerProvided.toLowerCase();
    return constantTimeEquals(String(expectedHex), lowerProvided);
  }

  void sendAck(const String &cmdId, const char *status, const String &detail,
               const MotorProtectionController &motor) {
    _lastAckCmdId = cmdId;
    _lastAckStatus = status;
    _lastAckDetail = detail;

    Serial.print("{\"type\":\"ack\"");
    Serial.print(",\"device_id\":\"");
    Serial.print(DEVICE_ID);
    Serial.print("\"");
    Serial.print(",\"cmd_id\":\"");
    Serial.print(cmdId);
    Serial.print("\"");
    Serial.print(",\"status\":\"");
    Serial.print(status);
    Serial.print("\"");
    Serial.print(",\"detail\":\"");
    Serial.print(detail);
    Serial.print("\"");
    Serial.print(",\"operating_mode\":\"");
    Serial.print(operatingModeStr(motor.getOperatingMode()));
    Serial.print("\"");
    Serial.print(",\"standalone_enabled\":");
    Serial.print(motor.isStandaloneEnabled() ? "true" : "false");
    Serial.print(",\"system_state\":\"");
    Serial.print(systemStateStr(motor.getSystemState()));
    Serial.print("\"");
    Serial.print(",\"scenario_state\":\"");
    Serial.print(motor.getDemoStateStr());
    Serial.print("\"");
    Serial.print(",\"boot_epoch\":");
    Serial.print(_bootEpoch);
    Serial.print(",\"last_cmd_seq\":");
    Serial.print(_lastCmdSeq);
    Serial.print(",\"pwm_initialized\":");
    Serial.print(motor.isPwmInitialized() ? "true" : "false");
    Serial.print(",\"calculated_pwm_duty\":");
    Serial.print(motor.getPwmDutyPct());
    Serial.print(",\"applied_pwm_duty\":");
    Serial.print(motor.getAppliedPwmDutyPct());
    Serial.print(",\"r_en_state\":");
    Serial.print(motor.getREnState() ? "true" : "false");
    Serial.print(",\"l_en_state\":");
    Serial.print(motor.getLEnState() ? "true" : "false");
    Serial.print(",\"fault_latched\":");
    Serial.print(motor.isFaultLatched() ? "true" : "false");
    Serial.print(",\"uptime_ms\":");
    Serial.print(millis());
    Serial.println("}");
  }

  void processCommandLine(const String &line, SensorManager &sensors,
                          MotorProtectionController &motor,
                          OfflineIncidentRecorder *recorder = nullptr) {
    ParsedJsonKv kvs[MAX_KV];
    int kvCount = 0;
    if (!parseJsonObject(line, kvs, kvCount)) {
      sendAck("none", "REJECTED", "MALFORMED_JSON", motor);
      return;
    }

    String cmdId = getStr(kvs, kvCount, "cmd_id", "");
    String cmd = getStr(kvs, kvCount, "cmd", "");
    String deviceId = getStr(kvs, kvCount, "device_id", DEVICE_ID);
    String token = getStr(kvs, kvCount, "auth_token", "");
    long seq = getLong(kvs, kvCount, "seq", -1L);
    long ttlMs = getLong(kvs, kvCount, "ttl_ms", 10000L);
    long cmdBootEpoch = getLong(kvs, kvCount, "boot_epoch", 0L);
    long espDeadlineMs = getLong(kvs, kvCount, "esp_deadline_ms", 0L);
    String hmacSig = getStr(kvs, kvCount, "hmac_signature", "");

    if (cmdId.length() == 0 || cmd.length() == 0) {
      sendAck(cmdId.length() ? cmdId : "none", "REJECTED",
              "MISSING_CMD_OR_CMD_ID", motor);
      return;
    }

    if (deviceId != DEVICE_ID) {
      sendAck(cmdId, "REJECTED", "DEVICE_ID_MISMATCH", motor);
      return;
    }

    if (!constantTimeEquals(token, _authToken)) {
      sendAck(cmdId, "REJECTED", "UNAUTHORIZED_TOKEN", motor);
      return;
    }

    if (ttlMs <= 0 || ttlMs > 60000L) {
      sendAck(cmdId, "REJECTED", "COMMAND_EXPIRED_OR_INVALID_TTL", motor);
      return;
    }

    if (!hasKey(kvs, kvCount, "boot_epoch") || cmdBootEpoch <= 0) {
      sendAck(cmdId, "REJECTED", "MISSING_OR_INVALID_BOOT_EPOCH", motor);
      return;
    }

    if (!hasKey(kvs, kvCount, "esp_deadline_ms") || espDeadlineMs <= 0) {
      sendAck(cmdId, "REJECTED", "MISSING_OR_INVALID_DEADLINE", motor);
      return;
    }

    if ((long)millis() > espDeadlineMs) {
      sendAck(cmdId, "REJECTED", "COMMAND_EXPIRED_DEADLINE", motor);
      return;
    }

    if (hmacSig.length() != 64 ||
        !verifyHmacSignature(cmdId, cmd, seq, deviceId, ttlMs, cmdBootEpoch,
                             espDeadlineMs, kvs, kvCount, hmacSig)) {
      sendAck(cmdId, "REJECTED",
              hmacSig.length() == 0 ? "MISSING_HMAC_SIGNATURE"
                                    : "HMAC_SIGNATURE_MISMATCH",
              motor);
      return;
    }

    if ((uint32_t)cmdBootEpoch != _bootEpoch) {
      sendAck(cmdId, "REJECTED", "STALE_BOOT_EPOCH_REPLAY", motor);
      return;
    }

    if (isDuplicateCmdId(cmdId)) {
      sendAck(cmdId, "REJECTED", "DUPLICATE_CMD_ID_REPLAY", motor);
      return;
    }

    if (seq <= 0 || (uint32_t)seq <= _lastCmdSeq) {
      sendAck(cmdId, "REJECTED", "REPLAY_OR_STALE_SEQUENCE", motor);
      return;
    }

    _lastCmdSeq = (uint32_t)seq;
    rememberCmdId(cmdId);
    motor.recordHeartbeat();

    if (cmd == "HEARTBEAT") {
      motor.setHeartbeatMonitoringEnabled(true);
      sendAck(cmdId, "OK", "HEARTBEAT_ACK", motor);
      return;
    }

    if (cmd == "SET_OPERATING_MODE") {
      String modeStr = getStr(kvs, kvCount, "operating_mode", "");
      modeStr.toUpperCase();
      String reason;
      if (motor.setOperatingMode(modeStr, reason)) {
        sendAck(cmdId, "OK",
                modeStr == "STANDALONE" ? "MODE_STANDALONE"
                                        : "MODE_WEBSITE_CONTROLLED",
                motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "ARM_HARDWARE") {
      bool armed = getBool(kvs, kvCount, "armed", true);
      String reason;
      if (motor.setArmed(armed, sensors, reason)) {
        sendAck(cmdId, "OK", armed ? "HARDWARE_ARMED" : "HARDWARE_DISARMED",
                motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "START_MOTOR") {
      float targetRpm = getFloat(kvs, kvCount, "target_rpm", 100.0f);
      String reason;
      if (motor.startMotor(targetRpm, sensors, reason)) {
        sendAck(cmdId, "OK", "MOTOR_STARTED", motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "START_OUTPUT_DIAGNOSTIC") {
      String modeStr = getStr(kvs, kvCount, "mode", "DIGITAL_FULL");
      long durMs = getLong(kvs, kvCount, "duration_ms", (long)OUTPUT_DIAG_DEFAULT_MS);
      String reason;
      if (motor.startOutputDiagnostic(modeStr, (uint32_t)durMs, sensors, reason)) {
        sendAck(cmdId, "OK", "OUTPUT_DIAGNOSTIC_STARTED", motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "STOP_MOTOR") {
      motor.stopMotor("COMMAND_STOP");
      sendAck(cmdId, "OK", "MOTOR_STOPPED", motor);
      return;
    }

    if (cmd == "SET_SPEED") {
      float targetRpm = getFloat(kvs, kvCount, "target_rpm", -1.0f);
      String reason;
      if (motor.setSpeed(targetRpm, reason)) {
        sendAck(cmdId, "OK", "SPEED_UPDATED", motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "START_DEMO") {
      String runId = getStr(kvs, kvCount, "scenario_run_id", "");
      String scenario = getStr(kvs, kvCount, "scenario", "");
      String subtype = getStr(kvs, kvCount, "subtype", "");
      float targetRpm = getFloat(kvs, kvCount, "target_rpm", 100.0f);
      long durMs = getLong(kvs, kvCount, "duration_ms", (long)DEMO_DURATION_MS);
      String reason;
      if (motor.startDemo(runId, scenario, subtype, targetRpm, (uint32_t)durMs,
                          sensors, reason)) {
        sendAck(cmdId, "OK", "DEMO_STARTED", motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "STOP_DEMO") {
      motor.stopDemo("OPERATOR_STOP_DEMO");
      sendAck(cmdId, "OK", "DEMO_STOPPED", motor);
      return;
    }

    if (cmd == "QUERY_DEMO_STATE") {
      sendAck(cmdId, "OK", "DEMO_STATE_REPORTED", motor);
      return;
    }

    if (cmd == "EMERGENCY_FAULT") {
      String reason = getStr(kvs, kvCount, "reason", "HOST_PROTECTION_TRIP");
      bool genuine = getBool(kvs, kvCount, "genuine", true);
      motor.latchFault(reason, genuine);
      sendAck(cmdId, "OK", "FAULT_LATCHED_MOTOR_STOPPED", motor);
      return;
    }

    if (cmd == "RESET_FAULT") {
      String reason;
      if (motor.resetFault(sensors, reason)) {
        sendAck(cmdId, "OK", "FAULT_RESET_MOTOR_READY_STOPPED", motor);
      } else {
        sendAck(cmdId, "REJECTED", reason, motor);
      }
      return;
    }

    if (cmd == "ACK_OFFLINE_INCIDENT") {
      String offId = getStr(kvs, kvCount, "offline_incident_id", "");
      if (offId.length() == 0) {
        sendAck(cmdId, "REJECTED", "MISSING_OFFLINE_INCIDENT_ID", motor);
        return;
      }
      bool removed =
          (recorder != nullptr) ? recorder->acknowledgeIncident(offId) : false;
      _lastOfflineSyncEmitMs = 0;
      sendAck(cmdId, "OK",
              removed ? "OFFLINE_INCIDENT_ACKED_REMOVED"
                      : "OFFLINE_INCIDENT_ALREADY_CLEARED",
              motor);
      return;
    }

    if (cmd == "SYNC_OFFLINE_INCIDENTS") {
      _lastOfflineSyncEmitMs = 0;
      sendAck(cmdId, "OK", "OFFLINE_SYNC_TRIGGERED", motor);
      return;
    }

    if (cmd == "SET_CALIBRATION") {
      ProtectionThresholds t = motor.getThresholds();
      float ppr = getFloat(kvs, kvCount, "pulses_per_rev", -1.0f);
      float limitTemp = getFloat(kvs, kvCount, "limit_temp_c", -1.0f);
      float limitVib = getFloat(kvs, kvCount, "limit_vib_rms", -1.0f);
      float limitMaxRpm = getFloat(kvs, kvCount, "limit_max_rpm", -1.0f);
      float limitMinRpm = getFloat(kvs, kvCount, "limit_min_rpm", -1.0f);
      float standaloneRpm =
          getFloat(kvs, kvCount, "standalone_target_rpm", -1.0f);
      float speedRed =
          getFloat(kvs, kvCount, "demo_speed_reduction_factor", -1.0f);
      long minStartDuty = getLong(kvs, kvCount, "min_start_duty_pct", -1L);
      long kickstartMs = getLong(kvs, kvCount, "kickstart_duration_ms", -1L);
      long minRunDuty = getLong(kvs, kvCount, "min_running_duty_pct", -1L);
      long maxRunDuty = getLong(kvs, kvCount, "max_running_duty_pct", -1L);

      // Strict calibration bounds validation against safe hardware limits
      if (hasKey(kvs, kvCount, "pulses_per_rev") &&
          (ppr < 1.0f || ppr > 64.0f)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: pulses_per_rev [1, 64]", motor);
        return;
      }
      if (hasKey(kvs, kvCount, "limit_max_rpm") &&
          (limitMaxRpm < 20.0f || limitMaxRpm > 250.0f)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: limit_max_rpm [20, 250]", motor);
        return;
      }
      float nextMaxRpm =
          hasKey(kvs, kvCount, "limit_max_rpm") ? limitMaxRpm : t.maxRpm;
      float nextMinRpm =
          hasKey(kvs, kvCount, "limit_min_rpm") ? limitMinRpm : t.minRpm;
      if (hasKey(kvs, kvCount, "limit_min_rpm") &&
          (limitMinRpm < 5.0f || limitMinRpm >= nextMaxRpm)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: limit_min_rpm [5, maxRpm)", motor);
        return;
      }
      if (hasKey(kvs, kvCount, "standalone_target_rpm") &&
          (standaloneRpm < nextMinRpm || standaloneRpm > nextMaxRpm)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: standalone_target_rpm [minRpm, "
                "maxRpm]",
                motor);
        return;
      }
      if (hasKey(kvs, kvCount, "limit_temp_c") &&
          (limitTemp < 30.0f || limitTemp > 95.0f)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: limit_temp_c [30, 95]", motor);
        return;
      }
      if (hasKey(kvs, kvCount, "limit_vib_rms") &&
          (limitVib < 0.3f || limitVib > 10.0f)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: limit_vib_rms [0.3, 10.0]", motor);
        return;
      }
      if (hasKey(kvs, kvCount, "demo_speed_reduction_factor") &&
          (speedRed < 0.30f || speedRed > 0.90f)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: demo_speed_reduction_factor "
                "[0.30, 0.90]",
                motor);
        return;
      }
      if (hasKey(kvs, kvCount, "min_start_duty_pct") &&
          (minStartDuty < 25 || minStartDuty > 95)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: min_start_duty_pct [25, 95]",
                motor);
        return;
      }
      if (hasKey(kvs, kvCount, "kickstart_duration_ms") &&
          (kickstartMs < 0 || kickstartMs > 1000)) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: kickstart_duration_ms [0, 1000]",
                motor);
        return;
      }
      int nextMinDuty = hasKey(kvs, kvCount, "min_running_duty_pct")
                            ? (int)minRunDuty
                            : t.minRunningDutyPct;
      int nextMaxDuty = hasKey(kvs, kvCount, "max_running_duty_pct")
                            ? (int)maxRunDuty
                            : t.maxRunningDutyPct;
      if (nextMinDuty < 20 || nextMinDuty > 85 || nextMaxDuty < nextMinDuty ||
          nextMaxDuty > 100) {
        sendAck(cmdId, "REJECTED",
                "INVALID_CALIBRATION_BOUNDS: running duty pct invalid", motor);
        return;
      }

      if (hasKey(kvs, kvCount, "pulses_per_rev"))
        sensors.setPulsesPerRev((uint8_t)ppr);
      if (hasKey(kvs, kvCount, "limit_max_rpm"))
        t.maxRpm = limitMaxRpm;
      if (hasKey(kvs, kvCount, "limit_min_rpm"))
        t.minRpm = limitMinRpm;
      if (hasKey(kvs, kvCount, "standalone_target_rpm"))
        t.standaloneTargetRpm = standaloneRpm;
      if (hasKey(kvs, kvCount, "limit_temp_c"))
        t.maxTempC = limitTemp;
      if (hasKey(kvs, kvCount, "limit_vib_rms"))
        t.maxVibrationRms = limitVib;
      if (hasKey(kvs, kvCount, "demo_speed_reduction_factor"))
        t.demoSpeedReductionFactor = speedRed;
      if (hasKey(kvs, kvCount, "min_start_duty_pct"))
        t.minStartDutyPct = (int)minStartDuty;
      if (hasKey(kvs, kvCount, "kickstart_duration_ms"))
        t.kickstartDurationMs = (uint32_t)kickstartMs;
      if (hasKey(kvs, kvCount, "min_running_duty_pct"))
        t.minRunningDutyPct = nextMinDuty;
      if (hasKey(kvs, kvCount, "max_running_duty_pct"))
        t.maxRunningDutyPct = nextMaxDuty;
      if (hasKey(kvs, kvCount, "buzzer_active_high")) {
        t.buzzerActiveHigh = getBool(kvs, kvCount, "buzzer_active_high",
                                     DEFAULT_BUZZER_ACTIVE_HIGH);
      }
      if (hasKey(kvs, kvCount, "relearn_roms") &&
          getBool(kvs, kvCount, "relearn_roms", false)) {
        sensors.relearnDS18B20Roms();
      }
      motor.updateThresholds(t);
      sendAck(cmdId, "OK", "CALIBRATION_APPLIED", motor);
      return;
    }

    sendAck(cmdId, "REJECTED", "COMMAND_NOT_ALLOWLISTED", motor);
  }
};

#endif // CONVEYORGUARD_COMMS_PROTOCOL_H
