#ifndef CONVEYORGUARD_INCIDENT_RECORDER_H
#define CONVEYORGUARD_INCIDENT_RECORDER_H

#include <Arduino.h>
#include <FS.h>
#include <LittleFS.h>
#include <Preferences.h>
#include "config.h"
#include "sensors.h"

// Bounded persistent offline incident queue stored on ESP32 LittleFS.
// Preserves genuine fault records (with real sensor readings, thresholds,
// uptime, operating mode, and protective actions — never fabricating wall-clock
// timestamps or unavailable sensor readings) across ESP32 restarts until
// explicitly acknowledged by the backend after MongoDB Atlas persistence.

class OfflineIncidentRecorder {
public:
  void begin(uint32_t bootEpoch) {
    _bootEpoch = bootEpoch;

    Preferences prefs;
    if (prefs.begin("cg_inc", false)) {
      _incSeq = prefs.getUInt("seq", 0);
      prefs.end();
    }

    _fsReady = LittleFS.begin(true);
    _pendingCount = 0;
    if (_fsReady) {
      recountQueue();
    }
  }

  bool isStorageReady() const { return _fsReady; }
  uint16_t getPendingCount() const { return _pendingCount; }
  uint32_t getTotalRecorded() const { return _incSeq; }

  String recordGenuineFault(
    const String& faultReason,
    const String& faultClass,
    const String& operatingModeStr,
    const String& systemStateStr,
    const String& motorStateStr,
    bool motorWasRunning,
    float commandedRpm,
    int appliedPwmPct,
    float maxTempC,
    float maxVibrationRms,
    float maxRpm,
    float minRpm,
    const String& protectiveAction,
    const SensorTelemetry& d
  ) {
    uint32_t nextSeq = ++_incSeq;
    Preferences prefs;
    if (prefs.begin("cg_inc", false)) {
      prefs.putUInt("seq", _incSeq);
      prefs.end();
    }

    String offId = String(DEVICE_ID) + ":OFF-" + String(_bootEpoch) + "-" + String(nextSeq);
    String jsonLine = buildJsonLine(
      offId,
      faultReason,
      faultClass,
      operatingModeStr,
      systemStateStr,
      motorStateStr,
      motorWasRunning,
      commandedRpm,
      appliedPwmPct,
      maxTempC,
      maxVibrationRms,
      maxRpm,
      minRpm,
      protectiveAction,
      d
    );

    if (_fsReady) {
      appendBoundedRecord(jsonLine);
    }
    return offId;
  }

  bool peekOldest(String& outJsonLine, String& outOfflineId) const {
    if (!_fsReady || _pendingCount == 0) return false;
    if (!LittleFS.exists(OFFLINE_INCIDENTS_FILE)) return false;

    File f = LittleFS.open(OFFLINE_INCIDENTS_FILE, "r");
    if (!f) return false;

    bool found = false;
    while (f.available()) {
      String line = f.readStringUntil('\n');
      line.trim();
      if (line.length() > 0 && line.startsWith("{")) {
        outJsonLine = line;
        outOfflineId = extractOfflineId(line);
        found = (outOfflineId.length() > 0);
        break;
      }
    }
    f.close();
    return found;
  }

  bool acknowledgeIncident(const String& offlineId) {
    if (!_fsReady || offlineId.length() == 0) return false;
    if (!LittleFS.exists(OFFLINE_INCIDENTS_FILE)) {
      _pendingCount = 0;
      return false;
    }

    File src = LittleFS.open(OFFLINE_INCIDENTS_FILE, "r");
    if (!src) return false;

    File dst = LittleFS.open(OFFLINE_INCIDENTS_TMP, "w");
    if (!dst) {
      src.close();
      return false;
    }

    bool removed = false;
    uint16_t remaining = 0;
    while (src.available()) {
      String line = src.readStringUntil('\n');
      line.trim();
      if (line.length() == 0 || !line.startsWith("{")) continue;
      if (!removed && extractOfflineId(line) == offlineId) {
        removed = true;
        continue;
      }
      dst.println(line);
      remaining++;
    }
    src.close();
    dst.close();

    LittleFS.remove(OFFLINE_INCIDENTS_FILE);
    LittleFS.rename(OFFLINE_INCIDENTS_TMP, OFFLINE_INCIDENTS_FILE);
    _pendingCount = remaining;
    return removed;
  }

private:
  uint32_t _bootEpoch = 1;
  uint32_t _incSeq = 0;
  bool _fsReady = false;
  uint16_t _pendingCount = 0;

  static void appendFloatOrNull(String& out, float val, int decimals) {
    if (isnan(val) || isinf(val)) {
      out += "null";
    } else {
      out += String(val, decimals);
    }
  }

  static String extractOfflineId(const String& jsonLine) {
    const char* key = "\"offline_incident_id\":\"";
    int idx = jsonLine.indexOf(key);
    if (idx < 0) return "";
    int start = idx + (int)strlen(key);
    int end = jsonLine.indexOf('"', start);
    if (end <= start) return "";
    return jsonLine.substring(start, end);
  }

  void recountQueue() {
    _pendingCount = 0;
    if (!LittleFS.exists(OFFLINE_INCIDENTS_FILE)) return;
    File f = LittleFS.open(OFFLINE_INCIDENTS_FILE, "r");
    if (!f) return;
    while (f.available()) {
      String line = f.readStringUntil('\n');
      line.trim();
      if (line.length() > 0 && line.startsWith("{")) {
        _pendingCount++;
      }
    }
    f.close();
  }

  void appendBoundedRecord(const String& jsonLine) {
    if (_pendingCount >= OFFLINE_INCIDENT_MAX_QUEUE && LittleFS.exists(OFFLINE_INCIDENTS_FILE)) {
      // FIFO eviction of oldest entries to keep flash queue strictly bounded
      File src = LittleFS.open(OFFLINE_INCIDENTS_FILE, "r");
      File dst = LittleFS.open(OFFLINE_INCIDENTS_TMP, "w");
      if (src && dst) {
        int skipped = 0;
        int excess = (int)_pendingCount - (OFFLINE_INCIDENT_MAX_QUEUE - 1);
        uint16_t kept = 0;
        while (src.available()) {
          String line = src.readStringUntil('\n');
          line.trim();
          if (line.length() == 0 || !line.startsWith("{")) continue;
          if (skipped < excess) {
            skipped++;
            continue;
          }
          dst.println(line);
          kept++;
        }
        src.close();
        dst.close();
        LittleFS.remove(OFFLINE_INCIDENTS_FILE);
        LittleFS.rename(OFFLINE_INCIDENTS_TMP, OFFLINE_INCIDENTS_FILE);
        _pendingCount = kept;
      } else {
        if (src) src.close();
        if (dst) dst.close();
      }
    }

    File f = LittleFS.open(OFFLINE_INCIDENTS_FILE, "a");
    if (!f) return;
    f.println(jsonLine);
    f.close();
    _pendingCount++;
  }

  String buildJsonLine(
    const String& offId,
    const String& faultReason,
    const String& faultClass,
    const String& operatingModeStr,
    const String& systemStateStr,
    const String& motorStateStr,
    bool motorWasRunning,
    float commandedRpm,
    int appliedPwmPct,
    float maxTempC,
    float maxVibrationRms,
    float maxRpm,
    float minRpm,
    const String& protectiveAction,
    const SensorTelemetry& d
  ) const {
    String j;
    j.reserve(900);
    j += "{\"type\":\"offline_incident\"";
    j += ",\"device_id\":\"" + String(DEVICE_ID) + "\"";
    j += ",\"offline_incident_id\":\"" + offId + "\"";
    j += ",\"boot_epoch\":" + String(_bootEpoch);
    j += ",\"uptime_ms\":" + String(millis());
    j += ",\"fault_reason\":\"" + faultReason + "\"";
    j += ",\"fault_class\":\"" + faultClass + "\"";
    j += ",\"operating_mode\":\"" + operatingModeStr + "\"";
    j += ",\"system_state\":\"" + systemStateStr + "\"";
    j += ",\"motor_status\":\"" + motorStateStr + "\"";
    j += ",\"motor_was_running\":" + String(motorWasRunning ? "true" : "false");
    j += ",\"protective_action\":\"" + protectiveAction + "\"";

    j += ",\"thresholds\":{";
    j += "\"max_temp_c\":" + String(maxTempC, 1);
    j += ",\"max_vibration_rms\":" + String(maxVibrationRms, 2);
    j += ",\"max_rpm\":" + String(maxRpm, 1);
    j += ",\"min_rpm\":" + String(minRpm, 1);
    j += "}";

    j += ",\"readings\":{";
    j += "\"commanded_rpm\":" + String(commandedRpm, 1);
    j += ",\"actual_rpm\":" + String(d.actualRpm, 1);
    j += ",\"pwm_duty\":" + String(appliedPwmPct);
    j += ",\"temperature\":"; appendFloatOrNull(j, d.temperatureC, 2);
    j += ",\"temperature_1\":"; appendFloatOrNull(j, d.temperature1C, 2);
    j += ",\"temperature_2\":"; appendFloatOrNull(j, d.temperature2C, 2);
    j += ",\"temperature_difference\":"; appendFloatOrNull(j, d.tempDiffC, 2);
    j += ",\"temperature_1_status\":\"" + String(sensorStatusStr(d.temp1Status)) + "\"";
    j += ",\"temperature_2_status\":\"" + String(sensorStatusStr(d.temp2Status)) + "\"";
    j += ",\"vibration_rms\":" + String(d.vibrationRms, 3);
    j += ",\"vibration_status\":\"" + String(vibrationStatusStr(d.vibrationStatus)) + "\"";
    j += ",\"acceleration_x\":" + String(d.accelX, 3);
    j += ",\"acceleration_y\":" + String(d.accelY, 3);
    j += ",\"acceleration_z\":" + String(d.accelZ, 3);
    j += ",\"accel_magnitude\":" + String(d.accelMagnitude, 3);
    j += ",\"raw_accel_x\":" + String(d.rawAccelX);
    j += ",\"raw_accel_y\":" + String(d.rawAccelY);
    j += ",\"raw_accel_z\":" + String(d.rawAccelZ);
    j += ",\"mpu_who_am_i\":\"0x" + String(d.mpuWhoAmI < 16 ? "0" : "") + String(d.mpuWhoAmI, HEX) + "\"";
    j += ",\"mpu_accel_range_g\":" + String(d.mpuAccelRangeG);
    j += ",\"mpu_accel_config_reg\":\"0x" + String(d.mpuAccelConfigReg < 16 ? "0" : "") + String(d.mpuAccelConfigReg, HEX) + "\"";
    j += ",\"mpu_pwr_mgmt_1_reg\":\"0x" + String(d.mpuPwrMgmt1Reg < 16 ? "0" : "") + String(d.mpuPwrMgmt1Reg, HEX) + "\"";
    j += ",\"mpu_config_valid\":" + String(d.mpuConfigValid ? "true" : "false");
    j += ",\"mpu_reset_detected\":" + String(d.mpuResetDetected ? "true" : "false");
    j += ",\"mpu_reset_count\":" + String(d.mpuResetCount);
    j += ",\"mpu_cal_status\":\"" + String(mpuCalStatusStr(d.mpuCalStatus)) + "\"";
    j += ",\"mpu_gravity_baseline\":" + String(d.gravityBaselineMag, 3);
    j += ",\"hall_pulse_count\":" + String(d.pulseCount);
    j += ",\"sensor_health\":{";
    j += "\"MPU6500\":\"" + String(sensorStatusStr(d.mpu6500Status)) + "\",";
    j += "\"DS18B20_1\":\"" + String(sensorStatusStr(d.temp1Status)) + "\",";
    j += "\"DS18B20_2\":\"" + String(sensorStatusStr(d.temp2Status)) + "\",";
    j += "\"A3144\":\"" + String(sensorStatusStr(d.hallStatus)) + "\"";
    j += "}";
    j += "}";
    j += "}";
    return j;
  }
};

#endif // CONVEYORGUARD_INCIDENT_RECORDER_H
