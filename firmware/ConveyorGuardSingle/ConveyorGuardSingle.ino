/*
  CONVEYORGUARD - ESP32 COMPLETE PROTECTION SYSTEM (SINGLE .INO FILE)

  Board   : ESP32 Dev Module (ESP32-WROOM-32)
  Motor   : 12V DC Geared Motor
  Driver  : BTS7960 (RPWM=25, LPWM=26, R_EN=27, L_EN=14)
  Sensors : Dual DS18B20 (GPIO4), MPU6050/MPU6500 (I2C 21/22 @ 0x68), A3144 Hall (GPIO32)
  Cloud   : Wi-Fi -> Render API -> MongoDB Atlas -> Vercel (every 10 seconds)
  Serial  : Structured report at boot, on fault/command, and every 5 minutes

  Serial commands (115200 baud):
    1 = Start motor
    0 = Stop motor
    + = Increase speed
    - = Decrease speed
    R = Reset fault
    S = Print structured status immediately
*/

#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <esp_wifi.h>
#include <esp_task_wdt.h>
#include <math.h>

// Auto-load local secrets.h if present in ConveyorGuard/ folder.
// If using this .ino alone elsewhere, edit the Wi-Fi & password lines below.
#if defined(__has_include)
  #if __has_include("secrets.h")
    #include "secrets.h"
  #elif __has_include("../ConveyorGuard/secrets.h")
    #include "../ConveyorGuard/secrets.h"
  #endif
#endif

// ---------------- WI-FI & CLOUD SETTINGS ----------------

#ifndef CONVEYORGUARD_WIFI_SSID
  #define CONVEYORGUARD_WIFI_SSID       "YOUR_24GHZ_WIFI_SSID"
#endif
#ifndef CONVEYORGUARD_WIFI_PASSWORD
  #define CONVEYORGUARD_WIFI_PASSWORD   "YOUR_WIFI_PASSWORD"
#endif
#ifndef CONVEYORGUARD_CLOUD_API_BASE
  #define CONVEYORGUARD_CLOUD_API_BASE  "https://eri-convierbelt.onrender.com/api"
#endif
#ifndef CONVEYORGUARD_API_USERNAME
  #define CONVEYORGUARD_API_USERNAME    "admin"
#endif
#ifndef CONVEYORGUARD_API_PASSWORD
  #define CONVEYORGUARD_API_PASSWORD    "YOUR_API_PASSWORD"
#endif

#define DEVICE_ID "CONVEYOR-01"

// ---------------- PIN CONFIGURATION ----------------

#define PIN_DS18B20_DATA     4

#define PIN_I2C_SDA          21
#define PIN_I2C_SCL          22

#define PIN_HALL_SENSOR      32

#define PIN_BTS_RPWM         25
#define PIN_BTS_LPWM         26
#define PIN_BTS_R_EN         27
#define PIN_BTS_L_EN         14

#define PIN_LED_GREEN_RUN    18
#define PIN_LED_RED_STOP     19
#define PIN_LED_YELLOW_ALERT 23

#define PIN_BUZZER_CTRL      13

// ---------------- SENSOR & TIMING SETTINGS ----------------

#define MPU_ADDRESS          0x68

#define TEMP_LIMIT_C         70.0f
#define VIBRATION_LIMIT_G    0.35f

// Motor PWM speed settings (0 - 255)
#define DEFAULT_SPEED        180
#define MAX_SPEED            230
#define RAMP_STEP            5
#define BTS_PWM_FREQ_HZ      1000

// One magnet per revolution
#define PULSES_PER_REV       1

// Output & Cloud Intervals
#define PRINT_INTERVAL_MS    300000UL  // 5 minutes structured Serial report
#define WIFI_INTERVAL_MS     10000UL   // 10 seconds real-time Render/MongoDB upload

// ---------------- DS18B20 ----------------

OneWire oneWire(PIN_DS18B20_DATA);
DallasTemperature temperatureSensors(&oneWire);

int sensorCount = 0;
float temperature1C = NAN;
float temperature2C = NAN;
float temperatureC  = NAN;
bool tempConversionPending = false;
unsigned long lastTempReqMs = 0;

// ---------------- HALL SENSOR ----------------

volatile unsigned long hallPulses = 0;
volatile unsigned long lastHallPulseUs = 0;

float motorRPM = 0.0f;
const unsigned long HALL_DEBOUNCE_US = 2000;
unsigned long previousPulseCount = 0;

// ---------------- MPU6050 / MPU6500 ----------------

bool mpuConnected = false;
byte mpuWhoAmI = 0;
float accelXG = 0.0f;
float accelYG = 0.0f;
float accelZG = -1.0f;
float vibrationG = 0.0f;

// ---------------- MOTOR & WORKFLOW STATE ----------------

int targetSpeed = 0;
int currentSpeed = 0;

bool motorRunning = false;
bool faultDetected = false;
String faultMessage = "NONE";

bool pinREnState = false;
bool pinLEnState = false;
bool pinGreenState = false;
bool pinRedState = true;
bool pinYellowState = false;
bool pinBuzzerState = false;

unsigned long lastRampTime = 0;
unsigned long lastSensorTime = 0;
unsigned long lastRPMTime = 0;
unsigned long lastPrintTime = 0;

// ---------------- WI-FI CLOUD UPLOAD STATE (CORE 0) ----------------

SemaphoreHandle_t wifiMutex = nullptr;
TaskHandle_t wifiTaskHandle = nullptr;
bool wifiEnabled = false;
volatile bool wifiConnected = false;
volatile bool wifiAuthOk = false;
volatile int wifiHttpCode = 0;
volatile uint32_t wifiPosts = 0;
const char* volatile wifiStage = "DISABLED";
char wifiIpStr[20] = "0.0.0.0";
String jwtToken = "";
String pendingCloudPayload = "";
bool hasPendingCloudPayload = false;
unsigned long lastCloudQueueMs = 0;
uint32_t cloudSeq = 0;
unsigned long lastWifiAttemptMs = 0;
bool simStoppedOnce = false;

// ---------------- HALL INTERRUPT ----------------

void IRAM_ATTR hallISR() {
  unsigned long now = micros();
  if (now - lastHallPulseUs > HALL_DEBOUNCE_US) {
    hallPulses++;
    lastHallPulseUs = now;
  }
}

// ---------------- MPU REGISTER FUNCTIONS ----------------

bool writeMPU(byte reg, byte value) {
  Wire.beginTransmission(MPU_ADDRESS);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool readMPU(byte reg, byte *data, int length) {
  Wire.beginTransmission(MPU_ADDRESS);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  int received = Wire.requestFrom((uint8_t)MPU_ADDRESS, (size_t)length, true);
  if (received != length) return false;
  for (int i = 0; i < length; i++) {
    data[i] = Wire.read();
  }
  return true;
}

bool initializeMPU() {
  if (!readMPU(0x75, &mpuWhoAmI, 1)) return false;

  Serial.print("MPU WHO_AM_I: 0x");
  Serial.println(mpuWhoAmI, HEX);

  // MPU6050 = 0x68, MPU6500 = 0x70, MPU9250 = 0x71
  if (mpuWhoAmI != 0x68 && mpuWhoAmI != 0x70 && mpuWhoAmI != 0x71) {
    return false;
  }

  for (int attempt = 0; attempt < 2; attempt++) {
    // Full reset + PLL wake ensures +-4g latches reliably on MPU6500/6050
    writeMPU(0x6B, 0x80);
    delay(25);
    if (!writeMPU(0x6B, 0x01)) continue;
    delay(15);
    writeMPU(0x1A, 0x03); // DLPF ~41 Hz
    if (!writeMPU(0x1C, 0x08)) continue; // +/- 4g (8192 LSB/g)
    delay(5);

    byte cfg = 0xFF;
    if (readMPU(0x1C, &cfg, 1) && (cfg & 0x18) == 0x08) {
      return true;
    }
  }
  return false;
}

// ---------------- READ VIBRATION ----------------

bool readVibration() {
  byte data[6];
  if (!readMPU(0x3B, data, 6)) return false;

  int16_t ax = (int16_t)((data[0] << 8) | data[1]);
  int16_t ay = (int16_t)((data[2] << 8) | data[3]);
  int16_t az = (int16_t)((data[4] << 8) | data[5]);

  // +/- 4g range = 8192 LSB/g
  accelXG = ax / 8192.0f;
  accelYG = ay / 8192.0f;
  accelZG = az / 8192.0f;

  float magnitude = sqrtf(accelXG * accelXG + accelYG * accelYG + accelZG * accelZG);
  vibrationG = fabsf(magnitude - 1.0f);
  return true;
}

// ---------------- WORKFLOW PIN CONTROL (HIGH / LOW) ----------------

void applyMotorOutputs(int speedPwm) {
  // Reverse PWM always held LOW for unidirectional belt safety
  analogWrite(PIN_BTS_LPWM, 0);
  digitalWrite(PIN_BTS_LPWM, LOW);

  if (speedPwm <= 0 || faultDetected) {
    analogWrite(PIN_BTS_RPWM, 0);
    digitalWrite(PIN_BTS_R_EN, LOW);
    digitalWrite(PIN_BTS_L_EN, LOW);
    pinREnState = false;
    pinLEnState = false;
    motorRunning = false;
    currentSpeed = 0;
  } else {
    analogWrite(PIN_BTS_RPWM, speedPwm);
    digitalWrite(PIN_BTS_R_EN, HIGH);
    digitalWrite(PIN_BTS_L_EN, HIGH);
    pinREnState = true;
    pinLEnState = true;
    motorRunning = true;
  }
}

void updateIndicators() {
  if (faultDetected) {
    // FAULT WORKFLOW: GREEN=LOW, RED=LOW, YELLOW=HIGH, BUZZER=HIGH
    pinGreenState  = false;
    pinRedState    = false;
    pinYellowState = true;
    pinBuzzerState = true;
  } else if (motorRunning && currentSpeed > 0) {
    // RUNNING WORKFLOW: GREEN=HIGH, RED=LOW, YELLOW=LOW, BUZZER=LOW
    pinGreenState  = true;
    pinRedState    = false;
    pinYellowState = false;
    pinBuzzerState = false;
  } else {
    // STOPPED WORKFLOW: GREEN=LOW, RED=HIGH, YELLOW=LOW, BUZZER=LOW
    pinGreenState  = false;
    pinRedState    = true;
    pinYellowState = false;
    pinBuzzerState = false;
  }

  digitalWrite(PIN_LED_GREEN_RUN, pinGreenState ? HIGH : LOW);
  digitalWrite(PIN_LED_RED_STOP, pinRedState ? HIGH : LOW);
  digitalWrite(PIN_LED_YELLOW_ALERT, pinYellowState ? HIGH : LOW);
  digitalWrite(PIN_BUZZER_CTRL, pinBuzzerState ? HIGH : LOW);
}

void stopMotor() {
  targetSpeed = 0;
  currentSpeed = 0;
  applyMotorOutputs(0);
  updateIndicators();
}

void startMotor() {
  if (faultDetected) {
    Serial.println("START DENIED: RESET FAULT FIRST");
    return;
  }
  targetSpeed = DEFAULT_SPEED;
  motorRunning = true;
  Serial.println("MOTOR START REQUESTED");
}

void triggerFault(const char *message) {
  if (!faultDetected) {
    faultDetected = true;
    faultMessage = message;
    stopMotor();

    Serial.println();
    Serial.println("!!!!!!!! FAULT DETECTED !!!!!!!!");
    Serial.println(faultMessage);
    Serial.println("MOTOR STOPPED | YELLOW=HIGH | BUZZER=HIGH");
    Serial.println("Fix problem and send R to reset");
  }
}

// ---------------- SENSOR READING ----------------

void readTemperatureAsync(unsigned long now) {
  if (sensorCount <= 0) return;

  if (!tempConversionPending) {
    temperatureSensors.requestTemperatures();
    tempConversionPending = true;
    lastTempReqMs = now;
    return;
  }

  if (now - lastTempReqMs >= 780UL) {
    tempConversionPending = false;
    float t1 = temperatureSensors.getTempCByIndex(0);
    float t2 = (sensorCount >= 2) ? temperatureSensors.getTempCByIndex(1) : NAN;

    bool ok1 = (t1 != DEVICE_DISCONNECTED_C && isfinite(t1) && fabsf(t1 - 85.0f) > 0.001f);
    bool ok2 = (sensorCount >= 2 && t2 != DEVICE_DISCONNECTED_C && isfinite(t2) && fabsf(t2 - 85.0f) > 0.001f);

    if (!ok1) {
      triggerFault("DS18B20 SENSOR ERROR");
      return;
    }

    temperature1C = t1;
    temperature2C = ok2 ? t2 : NAN;
    temperatureC  = ok2 ? (0.5f * (t1 + t2)) : t1;

    if (t1 >= TEMP_LIMIT_C || (ok2 && t2 >= TEMP_LIMIT_C)) {
      triggerFault("HIGH TEMPERATURE");
    }
  }
}

void updateRPM() {
  unsigned long now = millis();
  if (now - lastRPMTime >= 1000UL) {
    unsigned long currentPulseCount;
    noInterrupts();
    currentPulseCount = hallPulses;
    interrupts();

    unsigned long difference = currentPulseCount - previousPulseCount;
    motorRPM = (difference * 60.0f) / (float)PULSES_PER_REV;

    previousPulseCount = currentPulseCount;
    lastRPMTime = now;
  }
}

// ---------------- SERIAL COMMANDS ----------------

void printStatusNow(const char *headerLabel);

void readCommands() {
  while (Serial.available() > 0) {
    char command = Serial.read();
    if (command == '\r' || command == '\n') continue;

    if (command == '1') {
      startMotor();
    } else if (command == '0') {
      stopMotor();
      Serial.println("MOTOR STOPPED");
    } else if (command == '+') {
      if (!faultDetected) {
        targetSpeed += 10;
        if (targetSpeed > MAX_SPEED) targetSpeed = MAX_SPEED;
        Serial.printf("TARGET PWM SPEED: %d\n", targetSpeed);
      }
    } else if (command == '-') {
      targetSpeed -= 10;
      if (targetSpeed < 0) targetSpeed = 0;
      Serial.printf("TARGET PWM SPEED: %d\n", targetSpeed);
    } else if (command == 'R' || command == 'r') {
      if (sensorCount == 0 || !mpuConnected || !isfinite(temperatureC) ||
          temperatureC >= TEMP_LIMIT_C || vibrationG >= VIBRATION_LIMIT_G) {
        Serial.println("RESET DENIED: CHECK SENSORS");
      } else {
        faultDetected = false;
        faultMessage = "NONE";
        stopMotor();
        Serial.println("FAULT RESET SUCCESSFUL - Send 1 to start motor");
      }
    } else if (command == 'S' || command == 's') {
      printStatusNow("ON-DEMAND STATUS");
    }
  }
}

// ---------------- MOTOR SPEED RAMP ----------------

void updateMotor() {
  if (faultDetected) {
    applyMotorOutputs(0);
    return;
  }

  if (millis() - lastRampTime >= 20UL) {
    lastRampTime = millis();

    if (currentSpeed < targetSpeed) {
      currentSpeed += RAMP_STEP;
      if (currentSpeed > targetSpeed) currentSpeed = targetSpeed;
    } else if (currentSpeed > targetSpeed) {
      currentSpeed -= RAMP_STEP;
      if (currentSpeed < targetSpeed) currentSpeed = targetSpeed;
    }

    applyMotorOutputs(currentSpeed);
  }
}

// ---------------- STRUCTURED SERIAL REPORT (5 MIN) ----------------

void printStatusNow(const char *headerLabel) {
  unsigned long sec = millis() / 1000UL;
  unsigned long hh = sec / 3600UL;
  unsigned long mm = (sec % 3600UL) / 60UL;
  unsigned long ss = sec % 60UL;

  char ipBuf[20] = "0.0.0.0";
  if (wifiMutex != nullptr && xSemaphoreTake(wifiMutex, 0) == pdTRUE) {
    snprintf(ipBuf, sizeof(ipBuf), "%s", wifiIpStr);
    xSemaphoreGive(wifiMutex);
  }

  const char *wfState = faultDetected ? "FAULT_LATCHED" : ((motorRunning && currentSpeed > 0) ? "RUNNING" : "STOPPED");

  Serial.println();
  Serial.println("================ CONVEYORGUARD AI ================");
  Serial.printf(" REPORT     : %s (Uptime %02lu:%02lu:%02lu)\n", headerLabel, hh, mm, ss);
  Serial.printf(" WORKFLOW   : %s | FAULT: %s\n", wfState, faultDetected ? faultMessage.c_str() : "NONE");
  Serial.println("--------------------------------------------------");
  Serial.printf(" Temp Avg   : %.2f C (T1=%.2f C, T2=%.2f C)\n",
                temperatureC, temperature1C, isnan(temperature2C) ? 0.0f : temperature2C);
  Serial.printf(" Vibration  : %.3f g (%.3f m/s2)\n", vibrationG, vibrationG * 9.80665f);
  Serial.printf(" Motor RPM  : %.1f RPM  (Hall Pulses: %lu)\n", motorRPM, hallPulses);
  Serial.printf(" Motor PWM  : %d / 255 (%d%%)\n", currentSpeed, (currentSpeed * 100) / 255);
  Serial.println("--------------------------------------------------");
  Serial.printf(" MOTOR PINS : R_EN=%s | L_EN=%s | LPWM=LOW | RPWM=%d\n",
                pinREnState ? "HIGH" : "LOW", pinLEnState ? "HIGH" : "LOW", currentSpeed);
  Serial.printf(" IND PINS   : GREEN=%s | RED=%s | YELLOW=%s | BUZZER=%s\n",
                pinGreenState ? "HIGH" : "LOW",
                pinRedState ? "HIGH" : "LOW",
                pinYellowState ? "HIGH" : "LOW",
                pinBuzzerState ? "HIGH" : "LOW");
  Serial.println("--------------------------------------------------");
  Serial.printf(" WI-FI      : %s | IP=%s | RSSI=%d dBm\n",
                wifiConnected ? "CONNECTED" : "DISCONNECTED",
                ipBuf,
                wifiConnected ? WiFi.RSSI() : 0);
  Serial.printf(" CLOUD (10s): Stage=%s | Auth=%s | HTTP=%d | Posts=%lu\n",
                wifiStage, wifiAuthOk ? "OK" : "NO", wifiHttpCode, (unsigned long)wifiPosts);
  Serial.println("--------------------------------------------------");
  Serial.println(" Commands: 1=Start  0=Stop  +=Faster  -=Slower  R=Reset  S=Status");
  Serial.println("==================================================");
}

void printStatus() {
  if (millis() - lastPrintTime >= PRINT_INTERVAL_MS) {
    lastPrintTime = millis();
    printStatusNow("5-MIN STRUCTURED REPORT");
  }
}

// ---------------- WI-FI + RENDER CLOUD (EVERY 10 SEC ON CORE 0) ----------------

String extractJsonField(const String &json, const char *key) {
  String needle = String("\"") + key + "\"";
  int idx = json.indexOf(needle);
  if (idx < 0) return "";
  int colon = json.indexOf(':', idx + needle.length());
  if (colon < 0) return "";
  int q1 = json.indexOf('"', colon + 1);
  if (q1 < 0) return "";
  int q2 = json.indexOf('"', q1 + 1);
  return (q2 > q1) ? json.substring(q1 + 1, q2) : "";
}

int postCloudJson(const String &path, const String &body, bool useAuth, String *outResp = nullptr) {
  WiFiClientSecure client;
  client.setInsecure();
  client.setHandshakeTimeout(15);
  HTTPClient http;
  http.setTimeout(20000);
  String base = String(CONVEYORGUARD_CLOUD_API_BASE);
  base.trim();
  while (base.endsWith("/")) base.remove(base.length() - 1);
  if (!http.begin(client, base + path)) return -1;
  http.addHeader("Content-Type", "application/json");
  if (useAuth && jwtToken.length() > 0) {
    http.addHeader("Authorization", "Bearer " + jwtToken);
  }
  int code = http.POST(body);
  if (outResp != nullptr && code > 0) *outResp = http.getString();
  http.end();
  return code;
}

void wifiCloudTask(void * /*arg*/) {
  vTaskDelay(pdMS_TO_TICKS(1000));
  for (;;) {
    ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(2000));

    wl_status_t st = WiFi.status();
    if (st != WL_CONNECTED) {
      wifiConnected = false;
      wifiStage = "CONNECTING";
      unsigned long now = millis();
      if (lastWifiAttemptMs == 0 || (now - lastWifiAttemptMs) >= 20000UL) {
        if (lastWifiAttemptMs > 0) { WiFi.disconnect(false); vTaskDelay(pdMS_TO_TICKS(100)); }
        WiFi.begin(CONVEYORGUARD_WIFI_SSID, CONVEYORGUARD_WIFI_PASSWORD);
        lastWifiAttemptMs = now;
      }
      unsigned long wStart = millis();
      while (WiFi.status() != WL_CONNECTED && (millis() - wStart) < 5000UL) {
        vTaskDelay(pdMS_TO_TICKS(250));
      }
      if (WiFi.status() != WL_CONNECTED) {
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }
    }

    wifiConnected = true;
    String ip = WiFi.localIP().toString();
    if (xSemaphoreTake(wifiMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
      snprintf(wifiIpStr, sizeof(wifiIpStr), "%s", ip.c_str());
      xSemaphoreGive(wifiMutex);
    }

    if (jwtToken.length() == 0 && strlen(CONVEYORGUARD_API_PASSWORD) > 0) {
      wifiStage = "AUTH_IN_FLIGHT";
      String loginBody = String("{\"username\":\"") + CONVEYORGUARD_API_USERNAME +
                         "\",\"password\":\"" + CONVEYORGUARD_API_PASSWORD + "\"}";
      String resp;
      int code = postCloudJson("/auth/login", loginBody, false, &resp);
      if (code == 200) {
        String tok = extractJsonField(resp, "token");
        if (tok.length() > 0) {
          jwtToken = tok;
          wifiAuthOk = true;
          wifiStage = "AUTH_OK";
        }
      }
      if (!wifiAuthOk) {
        wifiHttpCode = code;
        wifiStage = "AUTH_ERR";
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }
    }

    String payload;
    bool hasWork = false;
    if (xSemaphoreTake(wifiMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      if (hasPendingCloudPayload) {
        payload = pendingCloudPayload;
        hasPendingCloudPayload = false;
        hasWork = true;
      }
      xSemaphoreGive(wifiMutex);
    }

    if (hasWork) {
      wifiStage = "POST_IN_FLIGHT";
      int code = postCloudJson("/telemetry/ingest", payload, true);
      if (code == 401 && strlen(CONVEYORGUARD_API_PASSWORD) > 0) {
        jwtToken = "";
        wifiAuthOk = false;
      }
      wifiHttpCode = code;
      if (code >= 200 && code < 300) {
        wifiPosts++;
        wifiStage = "OK";
        if (!simStoppedOnce) {
          int sc = postCloudJson("/simulation/stop", "{}", true);
          if (sc >= 200 && sc < 300) simStoppedOnce = true;
        }
      } else {
        wifiStage = "POST_ERR";
      }
    }
  }
}

void initWifiCloud() {
  String ssid = String(CONVEYORGUARD_WIFI_SSID);
  ssid.trim();
  wifiEnabled = (ssid.length() > 0 && ssid != "YOUR_24GHZ_WIFI_SSID" && ssid != "YOUR_WIFI_NAME");
  if (!wifiEnabled) {
    wifiStage = "DISABLED";
    return;
  }

  wifiMutex = xSemaphoreCreateMutex();
  wifiStage = "INIT";
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
  WiFi.setMinSecurity(WIFI_AUTH_OPEN);

  wifi_country_t country = {.cc = "IN", .schan = 1, .nchan = 13, .max_tx_power = 20, .policy = WIFI_COUNTRY_POLICY_MANUAL};
  esp_wifi_set_country(&country);

  xTaskCreatePinnedToCore(wifiCloudTask, "cg_wifi_http", 10240, nullptr, 1, &wifiTaskHandle, 0);
}

void queueCloudTelemetryIfDue(unsigned long now) {
  if (!wifiEnabled || wifiMutex == nullptr) return;
  if (lastCloudQueueMs > 0 && (now - lastCloudQueueMs) < WIFI_INTERVAL_MS) return;

  auto numOrNull = [](float v) -> String { return (isnan(v) || isinf(v)) ? String("null") : String(v, 2); };

  int pwmPct = (currentSpeed * 100) / 255;
  float vibMs2 = vibrationG * 9.80665f;
  float estCmdRpm = (targetSpeed > 0) ? ((float)targetSpeed * 180.0f / (float)MAX_SPEED) : 0.0f;

  String j;
  j.reserve(900);
  j += "{\"device_id\":\""; j += DEVICE_ID;
  j += "\",\"source_mode\":\"HARDWARE\",\"sequence\":"; j += String(cloudSeq + 1);
  j += ",\"uptime_ms\":"; j += String(now);
  j += ",\"commanded_rpm\":"; j += String(estCmdRpm, 1);
  j += ",\"actual_rpm\":"; j += String(motorRPM, 1);
  j += ",\"temperature\":"; j += numOrNull(temperatureC);
  j += ",\"temperature_1\":"; j += numOrNull(temperature1C);
  j += ",\"temperature_2\":"; j += numOrNull(temperature2C);
  j += ",\"temperature_1_status\":\""; j += (isnan(temperature1C) ? "DISCONNECTED" : "HEALTHY");
  j += "\",\"temperature_2_status\":\""; j += (isnan(temperature2C) ? "UNAVAILABLE" : "HEALTHY");
  j += "\",\"mpu_who_am_i\":\"0x";
  if (mpuWhoAmI < 16) j += "0";
  j += String(mpuWhoAmI, HEX);
  j += "\",\"vibration_rms\":"; j += String(vibMs2, 3);
  j += ",\"acceleration_x\":"; j += String(accelXG * 9.80665f, 3);
  j += ",\"acceleration_y\":"; j += String(accelYG * 9.80665f, 3);
  j += ",\"acceleration_z\":"; j += String(accelZG * 9.80665f, 3);
  j += ",\"pwm_duty\":"; j += String(pwmPct);
  j += ",\"calculated_pwm_duty\":"; j += String(pwmPct);
  j += ",\"applied_pwm_duty\":"; j += String(pwmPct);
  j += ",\"pwm_initialized\":true,\"lpwm_state\":false";
  j += ",\"r_en_state\":"; j += (pinREnState ? "true" : "false");
  j += ",\"l_en_state\":"; j += (pinLEnState ? "true" : "false");
  j += ",\"hall_pulse_count\":"; j += String(hallPulses);
  j += ",\"motor_status\":\""; j += (faultDetected ? "FAULT_LATCHED" : ((motorRunning && currentSpeed > 0) ? "RUNNING" : "STOPPED"));
  j += "\",\"system_state\":\""; j += (faultDetected ? "FAULT_LATCHED" : ((motorRunning && currentSpeed > 0) ? "NORMAL_RUNNING" : "STOPPED"));
  j += "\",\"operating_mode\":\"STANDALONE\",\"fault_latched\":"; j += (faultDetected ? "true" : "false");
  j += ",\"genuine_fault_active\":"; j += (faultDetected ? "true" : "false");
  j += ",\"fault_reason\":\""; j += faultMessage;
  j += "\",\"sensor_health\":{\"MPU6500\":\""; j += (mpuConnected ? "HEALTHY" : "DISCONNECTED");
  j += "\",\"DS18B20_1\":\""; j += (isnan(temperature1C) ? "DISCONNECTED" : "HEALTHY");
  j += "\",\"DS18B20_2\":\""; j += (isnan(temperature2C) ? "UNAVAILABLE" : "HEALTHY");
  j += "\",\"A3144\":\"HEALTHY\"},\"heartbeat_age_ms\":200}";

  if (xSemaphoreTake(wifiMutex, 0) == pdTRUE) {
    if (!hasPendingCloudPayload) {
      pendingCloudPayload = j;
      hasPendingCloudPayload = true;
      lastCloudQueueMs = now;
      cloudSeq++;
    }
    xSemaphoreGive(wifiMutex);
    if (wifiTaskHandle != nullptr) xTaskNotifyGive(wifiTaskHandle);
  }
}

// ---------------- SETUP ----------------

void setup() {
  Serial.begin(115200);
  delay(200);

  // Motor pins
  pinMode(PIN_BTS_RPWM, OUTPUT);
  pinMode(PIN_BTS_LPWM, OUTPUT);
  pinMode(PIN_BTS_R_EN, OUTPUT);
  pinMode(PIN_BTS_L_EN, OUTPUT);
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  analogWriteFrequency(PIN_BTS_RPWM, BTS_PWM_FREQ_HZ);
#endif

  // Indicator pins
  pinMode(PIN_LED_GREEN_RUN, OUTPUT);
  pinMode(PIN_LED_RED_STOP, OUTPUT);
  pinMode(PIN_LED_YELLOW_ALERT, OUTPUT);
  pinMode(PIN_BUZZER_CTRL, OUTPUT);

  // Hall sensor
  pinMode(PIN_HALL_SENSOR, INPUT_PULLUP);

  // Keep motor disabled during startup (RED=HIGH)
  stopMotor();

  // Initialize DS18B20
  temperatureSensors.begin();
  temperatureSensors.setWaitForConversion(true);
  sensorCount = temperatureSensors.getDeviceCount();
  Serial.print("DS18B20 Sensors Found: ");
  Serial.println(sensorCount);

  if (sensorCount > 0) {
    temperatureSensors.requestTemperatures();
    temperature1C = temperatureSensors.getTempCByIndex(0);
    temperature2C = (sensorCount >= 2) ? temperatureSensors.getTempCByIndex(1) : NAN;
    temperatureC  = (!isnan(temperature2C) && temperature2C != DEVICE_DISCONNECTED_C)
                      ? 0.5f * (temperature1C + temperature2C)
                      : temperature1C;
  }
  // Switch DS18B20 to non-blocking async mode for loop()
  temperatureSensors.setWaitForConversion(false);

  // Initialize I2C & MPU6050/MPU6500
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000UL);
  mpuConnected = initializeMPU();
  Serial.print("MPU Sensor Status: ");
  Serial.println(mpuConnected ? "CONNECTED" : "NOT FOUND");
  if (mpuConnected) readVibration();

  // Initialize Hall sensor interrupt
  attachInterrupt(digitalPinToInterrupt(PIN_HALL_SENSOR), hallISR, FALLING);

  // Initial safety checks
  if (sensorCount == 0) triggerFault("DS18B20 NOT FOUND");
  if (!mpuConnected)   triggerFault("MPU SENSOR NOT FOUND");

  // Start background Wi-Fi -> Render Cloud uploader (10s interval)
  initWifiCloud();

  // Hardware Watchdog (8s)
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  esp_task_wdt_config_t wdtCfg = {.timeout_ms = 8000, .idle_core_mask = 0, .trigger_panic = true};
  esp_task_wdt_init(&wdtCfg);
  esp_task_wdt_add(NULL);
#else
  esp_task_wdt_init(8, true);
  esp_task_wdt_add(NULL);
#endif

  updateIndicators();
  lastPrintTime = millis();
  printStatusNow("INITIAL STARTUP REPORT");
}

// ---------------- MAIN LOOP ----------------

void loop() {
  esp_task_wdt_reset();

  readCommands();

  unsigned long now = millis();
  if (now - lastSensorTime >= 1000UL) {
    lastSensorTime = now;
    readTemperatureAsync(now);

    if (mpuConnected) {
      if (!readVibration()) {
        triggerFault("MPU READING ERROR");
      } else if (vibrationG >= VIBRATION_LIMIT_G) {
        triggerFault("HIGH VIBRATION");
      }
    }
  }

  updateRPM();
  updateMotor();
  updateIndicators();
  queueCloudTelemetryIfDue(now);
  printStatus();
}
