#ifndef CONVEYORGUARD_WIFI_TELEMETRY_H
#define CONVEYORGUARD_WIFI_TELEMETRY_H

#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_wifi.h>
#include "config.h"
#include "sensors.h"
#include "motor_protection.h"
#include "incident_recorder.h"

// ============================================================================
// Non-Blocking Dual-Core ESP32 Wi-Fi -> Render Cloud -> MongoDB Atlas Bridge
// ============================================================================
// - Runs TLS/HTTPS networking exclusively inside a pinned Core-0 FreeRTOS task
//   so Core-1 sensor polling, 1 kHz BTS7960 protection, Hall ISR, and the
//   8s hardware Task Watchdog NEVER block during Wi-Fi/TLS handshakes.
// - Sends real-time telemetry snapshots every WIFI_TELEMETRY_INTERVAL_MS (10s)
//   to POST <CONVEYORGUARD_CLOUD_API_BASE>/telemetry/ingest.
// ============================================================================

class WifiTelemetryClient {
public:
  void begin() {
    _mutex = xSemaphoreCreateMutex();
    _ssid = String(CONVEYORGUARD_WIFI_SSID);
    _password = String(CONVEYORGUARD_WIFI_PASSWORD);
    _apiBase = String(CONVEYORGUARD_CLOUD_API_BASE);
    _apiUser = String(CONVEYORGUARD_API_USERNAME);
    _apiPass = String(CONVEYORGUARD_API_PASSWORD);

    _ssid.trim();
    _apiBase.trim();
    while (_apiBase.endsWith("/")) {
      _apiBase.remove(_apiBase.length() - 1);
    }

    _enabled = (_ssid.length() > 0 && _ssid != "YOUR_WIFI_NAME" && _apiBase.length() > 0);
    if (!_enabled) {
      _stageStr = "DISABLED";
      Serial.println("{\"type\":\"wifi_status\",\"enabled\":false,\"detail\":\"Set CONVEYORGUARD_WIFI_SSID & CONVEYORGUARD_WIFI_PASSWORD in secrets.h to enable direct 10s Wi-Fi cloud ingest\"}");
      return;
    }

    _stageStr = "INIT";

    s_instance = this;
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);
    WiFi.setAutoReconnect(true);
    WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
    WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
    WiFi.setMinSecurity(WIFI_AUTH_OPEN);
    WiFi.onEvent(onWifiEvent);

    // Enable 2.4 GHz channels 1-13 (India / IN) instead of default US 1-11
    wifi_country_t country = {
      .cc = "IN",
      .schan = 1,
      .nchan = 13,
      .max_tx_power = 20,
      .policy = WIFI_COUNTRY_POLICY_MANUAL
    };
    esp_wifi_set_country(&country);

    xTaskCreatePinnedToCore(
      wifiTaskEntry,
      "cg_wifi_http",
      10240,
      this,
      1,
      &_taskHandle,
      0  // Core 0: isolated from Core-1 Arduino loop & motor protection
    );
  }

  // Called from Core 1 loop(); never blocks on network/mutex.
  void maybeQueueTelemetry(
    const SensorManager& sensors,
    const MotorProtectionController& motor,
    uint32_t bootEpoch
  ) {
    if (!_enabled || _mutex == nullptr) return;

    unsigned long now = millis();
    if (_lastQueueMs > 0 && (now - _lastQueueMs) < WIFI_TELEMETRY_INTERVAL_MS) {
      return;
    }

    String json = buildTelemetryPayload(sensors, motor, bootEpoch);
    if (xSemaphoreTake(_mutex, 0) == pdTRUE) {
      if (!_hasPendingTelemetry) {
        _pendingTelemetryJson = json;
        _hasPendingTelemetry = true;
        _lastQueueMs = now;
        _cloudSeq++;
      }
      xSemaphoreGive(_mutex);
      if (_taskHandle != nullptr) {
        xTaskNotifyGive(_taskHandle);
      }
    }
  }

  // Called from Core 1 loop() only: drains Core-0 log lines cleanly between telemetry JSON frames.
  void flushSerialLogs() {
    if (!_enabled || _mutex == nullptr) return;
    String logs;
    if (xSemaphoreTake(_mutex, 0) == pdTRUE) {
      if (_pendingSerialLogs.length() > 0) {
        logs = _pendingSerialLogs;
        _pendingSerialLogs = "";
      }
      xSemaphoreGive(_mutex);
    }
    if (logs.length() > 0) {
      Serial.print(logs);
    }
  }

  void copyIpStr(char* out, size_t maxLen) const {
    if (out == nullptr || maxLen == 0) return;
    out[0] = '\0';
    if (_mutex == nullptr) return;
    if (xSemaphoreTake(_mutex, 0) == pdTRUE) {
      snprintf(out, maxLen, "%s", _ipStr);
      xSemaphoreGive(_mutex);
    }
  }

  bool isEnabled() const { return _enabled; }
  bool isConnected() const { return _wifiConnected; }
  int getWifiStatusCode() const { return _wifiStatusCode; }
  int getDisconnectReason() const { return _lastDisconnectReason; }
  bool isAuthOk() const { return _authOk; }
  int getLastHttpCode() const { return _lastHttpCode; }
  uint32_t getPostCount() const { return _postCount; }
  const char* getStageStr() const { return _stageStr; }

private:
  inline static WifiTelemetryClient* s_instance = nullptr;
  SemaphoreHandle_t _mutex = nullptr;
  TaskHandle_t _taskHandle = nullptr;

  String _ssid;
  String _password;
  String _apiBase;
  String _apiUser;
  String _apiPass;
  String _jwtToken;

  bool _enabled = false;
  volatile bool _wifiConnected = false;
  volatile int _wifiStatusCode = 0;
  volatile int _lastDisconnectReason = 0;
  volatile bool _authOk = false;
  volatile int _lastHttpCode = 0;
  volatile uint32_t _postCount = 0;
  const char* volatile _stageStr = "DISABLED";
  char _ipStr[20] = "";
  String _pendingSerialLogs;
  bool _simStoppedOnce = false;
  bool _scanPrintedOnce = false;
  unsigned long _lastWifiBeginMs = 0;

  bool _hasPendingTelemetry = false;
  String _pendingTelemetryJson;
  unsigned long _lastQueueMs = 0;
  uint32_t _cloudSeq = 0;

  static void wifiTaskEntry(void* arg) {
    static_cast<WifiTelemetryClient*>(arg)->runTask();
  }

  static void appendJsonFloatOrNull(String& out, float val, unsigned int decimals) {
    if (isnan(val) || isinf(val)) {
      out += "null";
    } else {
      out += String(val, decimals);
    }
  }

  String buildTelemetryPayload(
    const SensorManager& sensors,
    const MotorProtectionController& motor,
    uint32_t bootEpoch
  ) const {
    const SensorTelemetry& d = sensors.getData();
    SystemState sysState = motor.getSystemState();
    String out;
    out.reserve(1280);

    out += "{\"device_id\":\"";
    out += DEVICE_ID;
    out += "\",\"source_mode\":\"HARDWARE\",\"sequence\":";
    out += String(_cloudSeq + 1);
    out += ",\"uptime_ms\":";
    out += String(millis());
    out += ",\"boot_epoch\":";
    out += String(bootEpoch);
    out += ",\"commanded_rpm\":";
    out += String(motor.getCommandedRpm(), 2);
    out += ",\"actual_rpm\":";
    out += String(d.actualRpm, 2);

    out += ",\"temperature\":";
    appendJsonFloatOrNull(out, d.temperatureC, 2);
    out += ",\"temperature_1\":";
    appendJsonFloatOrNull(out, d.temperature1C, 2);
    out += ",\"temperature_2\":";
    appendJsonFloatOrNull(out, d.temperature2C, 2);
    out += ",\"temperature_difference\":";
    appendJsonFloatOrNull(out, d.tempDiffC, 2);
    out += ",\"temperature_1_status\":\"";
    out += sensorStatusStr(d.temp1Status);
    out += "\",\"temperature_2_status\":\"";
    out += sensorStatusStr(d.temp2Status);

    out += "\",\"mpu_who_am_i\":\"0x";
    if (d.mpuWhoAmI < 16) out += "0";
    out += String(d.mpuWhoAmI, HEX);
    out += "\",\"mpu_accel_range_g\":";
    out += String(d.mpuAccelRangeG);
    out += ",\"mpu_accel_config_reg\":\"0x";
    if (d.mpuAccelConfigReg < 16) out += "0";
    out += String(d.mpuAccelConfigReg, HEX);
    out += "\",\"mpu_pwr_mgmt_1_reg\":\"0x";
    if (d.mpuPwrMgmt1Reg < 16) out += "0";
    out += String(d.mpuPwrMgmt1Reg, HEX);
    out += "\",\"mpu_config_valid\":";
    out += (d.mpuConfigValid ? "true" : "false");
    out += ",\"mpu_reset_detected\":";
    out += (d.mpuResetDetected ? "true" : "false");
    out += ",\"mpu_reset_count\":";
    out += String(d.mpuResetCount);
    out += ",\"mpu_cal_status\":\"";
    out += mpuCalStatusStr(d.mpuCalStatus);
    out += "\",\"mpu_gravity_baseline\":";
    out += String(d.gravityBaselineMag, 3);

    out += ",\"vibration_rms\":";
    out += String(d.vibrationRms, 3);
    out += ",\"vibration_status\":\"";
    out += vibrationStatusStr(d.vibrationStatus);
    out += "\",\"acceleration_x\":";
    out += String(d.accelX, 3);
    out += ",\"acceleration_y\":";
    out += String(d.accelY, 3);
    out += ",\"acceleration_z\":";
    out += String(d.accelZ, 3);
    out += ",\"accel_magnitude\":";
    out += String(d.accelMagnitude, 3);
    out += ",\"raw_accel_x\":";
    out += String(d.rawAccelX);
    out += ",\"raw_accel_y\":";
    out += String(d.rawAccelY);
    out += ",\"raw_accel_z\":";
    out += String(d.rawAccelZ);

    out += ",\"pwm_duty\":";
    out += String(motor.getAppliedPwmDutyPct());
    out += ",\"calculated_pwm_duty\":";
    out += String(motor.getPwmDutyPct());
    out += ",\"applied_pwm_duty\":";
    out += String(motor.getAppliedPwmDutyPct());
    out += ",\"pwm_initialized\":";
    out += (motor.isPwmInitialized() ? "true" : "false");
    out += ",\"drive_output_mode\":\"";
    out += driveOutputModeStr(motor.getDriveMode());
    out += "\",\"ledc_actual_freq_hz\":";
    out += String(motor.getLedcActualFreqHz());
    out += ",\"ledc_read_duty_raw\":";
    out += String(motor.getLedcReadDutyRaw());
    out += ",\"lpwm_state\":";
    out += (motor.getLpwmState() ? "true" : "false");
    out += ",\"r_en_state\":";
    out += (motor.getREnState() ? "true" : "false");
    out += ",\"l_en_state\":";
    out += (motor.getLEnState() ? "true" : "false");

    out += ",\"hall_pulse_count\":";
    out += String(d.pulseCount);
    out += ",\"hall_pin_state\":";
    out += (d.hallPinState ? "true" : "false");
    out += ",\"hall_last_pulse_age_ms\":";
    out += String(d.hallLastPulseAgeMs);
    out += ",\"hall_operation_established\":";
    out += (d.hallOperationEstablished ? "true" : "false");

    out += ",\"motor_status\":\"";
    out += motorStateStr(sysState, motor.getCommandedRpm());
    out += "\",\"system_state\":\"";
    out += systemStateStr(sysState);
    out += "\",\"operating_mode\":\"";
    out += operatingModeStr(motor.getOperatingMode());
    out += "\",\"standalone_enabled\":";
    out += (motor.isStandaloneEnabled() ? "true" : "false");
    out += ",\"standalone_target_rpm\":";
    out += String(motor.getThresholds().standaloneTargetRpm, 1);
    out += ",\"armed\":";
    out += (motor.isHardwareArmed() ? "true" : "false");
    out += ",\"fault_latched\":";
    out += (motor.isFaultLatched() ? "true" : "false");
    out += ",\"genuine_fault_active\":";
    out += (motor.isGenuineFaultActive() ? "true" : "false");
    out += ",\"fault_reason\":\"";
    out += motor.getFaultReason();

    out += "\",\"sensor_health\":{\"MPU6500\":\"";
    out += sensorStatusStr(d.mpu6500Status);
    out += "\",\"DS18B20_1\":\"";
    out += sensorStatusStr(d.temp1Status);
    out += "\",\"DS18B20_2\":\"";
    out += sensorStatusStr(d.temp2Status);
    out += "\",\"A3144\":\"";
    out += sensorStatusStr(d.hallStatus);
    out += "\"},\"heartbeat_age_ms\":200}";
    return out;
  }

  static String extractJsonField(const String& json, const char* key) {
    String needle = String("\"") + key + "\"";
    int idx = json.indexOf(needle);
    if (idx < 0) return "";
    int colon = json.indexOf(':', idx + needle.length());
    if (colon < 0) return "";
    int q1 = json.indexOf('"', colon + 1);
    if (q1 < 0) return "";
    int q2 = json.indexOf('"', q1 + 1);
    if (q2 <= q1) return "";
    return json.substring(q1 + 1, q2);
  }

  static void onWifiEvent(WiFiEvent_t event, WiFiEventInfo_t info) {
    if (s_instance == nullptr) return;
    if (event == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
      s_instance->_lastDisconnectReason = (int)info.wifi_sta_disconnected.reason;
    } else if (event == ARDUINO_EVENT_WIFI_STA_GOT_IP) {
      s_instance->_lastDisconnectReason = 0;
    }
  }

  void queueSerialLog(const String& line) {
    if (_mutex == nullptr) return;
    if (xSemaphoreTake(_mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      if (_pendingSerialLogs.length() < 1536) {
        _pendingSerialLogs += line;
        if (!line.endsWith("\n")) {
          _pendingSerialLogs += "\n";
        }
      }
      xSemaphoreGive(_mutex);
    }
  }

  void setIpStr(const String& ip) {
    if (_mutex == nullptr) return;
    if (xSemaphoreTake(_mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
      snprintf(_ipStr, sizeof(_ipStr), "%s", ip.c_str());
      xSemaphoreGive(_mutex);
    }
  }

  void emitDiagnosticScan() {
    int n = WiFi.scanNetworks(false, false);
    bool targetSeen = false;
    String line;
    line.reserve(512);
    line += "{\"type\":\"wifi_scan\",\"channels\":\"1-13(2.4GHz)\",\"count\":";
    line += String(n);
    line += ",\"networks\":[";
    int limit = min(n, 10);
    for (int i = 0; i < limit; i++) {
      String foundSsid = WiFi.SSID(i);
      if (foundSsid == _ssid) targetSeen = true;
      if (i > 0) line += ",";
      line += "{\"ssid\":\"";
      line += foundSsid;
      line += "\",\"ch\":";
      line += String(WiFi.channel(i));
      line += ",\"rssi\":";
      line += String(WiFi.RSSI(i));
      line += ",\"enc\":";
      line += String((int)WiFi.encryptionType(i));
      line += "}";
    }
    line += "],\"target_found_24ghz\":";
    line += (targetSeen ? "true" : "false");
    line += "}";
    WiFi.scanDelete();
    queueSerialLog(line);
  }

  bool ensureWifiConnected() {
    wl_status_t st = WiFi.status();
    _wifiStatusCode = (int)st;
    if (st == WL_CONNECTED) {
      if (!_wifiConnected) {
        _wifiConnected = true;
        _scanPrintedOnce = false;
        String ip = WiFi.localIP().toString();
        setIpStr(ip);
        if (_postCount == 0 && !_authOk) {
          _stageStr = "CONNECTED";
        }
        queueSerialLog("{\"type\":\"wifi_status\",\"connected\":true,\"ip\":\"" + ip + "\",\"rssi\":" + String(WiFi.RSSI()) + "}");
      }
      return true;
    }

    _wifiConnected = false;
    _stageStr = "CONNECTING";
    setIpStr("");
    unsigned long now = millis();
    if (_lastWifiBeginMs == 0 || (now - _lastWifiBeginMs) >= 20000UL) {
      if (_lastWifiBeginMs > 0) {
        if (!_scanPrintedOnce) {
          _scanPrintedOnce = true;
          emitDiagnosticScan();
        }
        WiFi.disconnect(false);
        vTaskDelay(pdMS_TO_TICKS(100));
      }
      WiFi.begin(_ssid.c_str(), _password.c_str());
      _lastWifiBeginMs = now;
      queueSerialLog("{\"type\":\"wifi_status\",\"connected\":false,\"status_code\":" + String((int)st) + ",\"disconnect_reason\":" + String(_lastDisconnectReason) + ",\"detail\":\"Connecting to 2.4GHz WiFi (ch 1-13)\"}");
    }

    unsigned long waitStart = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - waitStart) < 5000UL) {
      vTaskDelay(pdMS_TO_TICKS(250));
    }
    st = WiFi.status();
    _wifiStatusCode = (int)st;
    _wifiConnected = (st == WL_CONNECTED);
    if (_wifiConnected) {
      _scanPrintedOnce = false;
      String ip = WiFi.localIP().toString();
      setIpStr(ip);
      _stageStr = "CONNECTED";
      queueSerialLog("{\"type\":\"wifi_status\",\"connected\":true,\"ip\":\"" + ip + "\",\"rssi\":" + String(WiFi.RSSI()) + "}");
    }
    return _wifiConnected;
  }

  int postJson(const String& path, const String& body, bool useAuth, String* outResp = nullptr) {
    WiFiClientSecure client;
    client.setInsecure();  // Embedded IoT TLS to Render endpoint
    client.setHandshakeTimeout(15);
    HTTPClient http;
    http.setTimeout(20000);
    String url = _apiBase + path;
    if (!http.begin(client, url)) {
      return -1;
    }
    http.addHeader("Content-Type", "application/json");
    if (useAuth && _jwtToken.length() > 0) {
      http.addHeader("Authorization", "Bearer " + _jwtToken);
    }
    int code = http.POST(body);
    if (outResp != nullptr && code > 0) {
      *outResp = http.getString();
    }
    http.end();
    return code;
  }

  void ensureAuthenticated() {
    if (_jwtToken.length() > 0 || _apiPass.length() == 0) {
      _authOk = (_jwtToken.length() > 0);
      return;
    }
    _stageStr = "AUTH_IN_FLIGHT";
    String loginBody = "{\"username\":\"" + _apiUser + "\",\"password\":\"" + _apiPass + "\"}";
    String resp;
    int code = postJson("/auth/login", loginBody, false, &resp);
    if (code == 200) {
      String tok = extractJsonField(resp, "token");
      if (tok.length() > 0) {
        _jwtToken = tok;
        _authOk = true;
        _stageStr = "AUTH_OK";
        queueSerialLog("{\"type\":\"wifi_status\",\"auth\":\"OK\"}");
        return;
      }
    }
    _authOk = false;
    _lastHttpCode = code;
    _stageStr = "AUTH_ERR";
    queueSerialLog("{\"type\":\"wifi_status\",\"auth\":\"HTTP_" + String(code) + "\"}");
  }

  void runTask() {
    vTaskDelay(pdMS_TO_TICKS(1000));
    for (;;) {
      ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(2000));

      if (!ensureWifiConnected()) {
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }

      ensureAuthenticated();
      if (!_authOk) {
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }

      String payload;
      bool hasWork = false;
      if (xSemaphoreTake(_mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (_hasPendingTelemetry) {
          payload = _pendingTelemetryJson;
          _hasPendingTelemetry = false;
          hasWork = true;
        }
        xSemaphoreGive(_mutex);
      }

      if (hasWork) {
        _stageStr = "POST_IN_FLIGHT";
        String resp;
        int code = postJson("/telemetry/ingest", payload, true, &resp);
        if (code == 401 && _apiPass.length() > 0) {
          _jwtToken = "";
          ensureAuthenticated();
          if (_authOk) {
            _stageStr = "POST_IN_FLIGHT";
            code = postJson("/telemetry/ingest", payload, true, &resp);
          }
        }
        _lastHttpCode = code;
        if (code >= 200 && code < 300) {
          _postCount++;
          _stageStr = "OK";
          if (!_simStoppedOnce) {
            int sc = postJson("/simulation/stop", "{}", true);
            if (sc >= 200 && sc < 300) {
              _simStoppedOnce = true;
            }
          }
        } else {
          _stageStr = "POST_ERR";
        }
        queueSerialLog("{\"type\":\"wifi_telemetry_status\",\"http_code\":" + String(code) + ",\"posts\":" + String((unsigned long)_postCount) + ",\"connected\":" + String(_wifiConnected ? "true" : "false") + "}");
      }
    }
  }
};

#endif // CONVEYORGUARD_WIFI_TELEMETRY_H
