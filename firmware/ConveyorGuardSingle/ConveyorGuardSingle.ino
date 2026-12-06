/**
 * ============================================================================
 * ConveyorGuard AI — All-in-One Standalone ESP32 Firmware (Single .ino File)
 * ============================================================================
 * Everything is in THIS SINGLE FILE — no extra .h files required to upload:
 *   1. Pin Definitions (Sensors, BTS7960 Motor Driver, LEDs, Buzzer)
 *   2. Wi-Fi Network & Render Cloud Endpoint Settings
 *   3. Workflow State Machine (HIGH / LOW pin control based on Conveyor State)
 *   4. Real Sensor Drivers (Dual DS18B20, MPU6500 @ 0x68, A3144 Hall ISR)
 *   5. Non-blocking Core-0 Wi-Fi -> Render -> MongoDB Atlas upload (every 10s)
 *   6. Clean Structured Serial Monitor Report (on boot + every 5 minutes)
 *
 * Board in Arduino IDE : ESP32 Dev Module (ESP32-WROOM-32, Core 2.x or 3.x)
 * Baud Rate            : 115200
 * Required Libraries   : OneWire, DallasTemperature (standard ESP32 built-ins
 *                        used for Wire, WiFi, WiFiClientSecure, HTTPClient,
 *                        Preferences)
 * ============================================================================
 */

#include <Arduino.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Preferences.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <esp_wifi.h>
#include <esp_task_wdt.h>

// Optional auto-load of local secrets.h if compiling inside this repository.
// If you copy ONLY this .ino file elsewhere, edit the #define values below.
#if defined(__has_include)
  #if __has_include("secrets.h")
    #include "secrets.h"
  #elif __has_include("../ConveyorGuard/secrets.h")
    #include "../ConveyorGuard/secrets.h"
  #endif
#endif

// ============================================================================
// 1. WI-FI NETWORK & RENDER CLOUD API SETTINGS
// ============================================================================
// Replace the fallback strings below ONLY if not using secrets.h:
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

#define DEVICE_ID                 "CONVEYOR-01"
#define FIRMWARE_VERSION          "2.1.0-SINGLE"
#define SERIAL_BAUD_RATE          115200

// ============================================================================
// 2. HARDWARE GPIO PIN DEFINITIONS
// ============================================================================
// --- Sensors ---
#define PIN_DS18B20_DATA          4     // OneWire bus: Dual DS18B20 Temp Probes
#define PIN_I2C_SDA               21    // I2C SDA: MPU6500 (0x68, WHO_AM_I 0x70)
#define PIN_I2C_SCL               22    // I2C SCL: MPU6500 Clock
#define PIN_HALL_SENSOR           32    // A3144 Hall Sensor (INPUT_PULLUP, FALLING ISR)

// --- BTS7960 H-Bridge Motor Driver ---
#define PIN_BTS_RPWM              25    // Forward PWM drive (1 kHz LEDC)
#define PIN_BTS_LPWM              26    // Reverse PWM (held LOW for forward-only safety)
#define PIN_BTS_R_EN              27    // Forward driver enable (HIGH=Run, LOW=Stop)
#define PIN_BTS_L_EN              14    // Reverse driver enable (HIGH=Run, LOW=Stop)

// --- Status LEDs & Buzzer (Active-HIGH) ---
#define PIN_LED_GREEN_RUN         18    // HIGH when motor running normally
#define PIN_LED_RED_STOP          19    // HIGH when motor stopped or faulted
#define PIN_LED_YELLOW_ALERT      23    // HIGH on warning or fault latch
#define PIN_BUZZER_CTRL           13    // HIGH when fault is latched
#define BUZZER_ACTIVE_HIGH        true

// ============================================================================
// 3. TIMING INTERVALS & PROTECTION THRESHOLDS
// ============================================================================
#define SERIAL_REPORT_INTERVAL_MS 300000UL // 5 minutes (300,000 ms) structured output
#define WIFI_TELEMETRY_INTERVAL_MS 10000UL // 10 seconds cloud -> MongoDB upload
#define SENSOR_FAST_INTERVAL_MS   20UL     // 50 Hz MPU6500 accelerometer sampling
#define TEMP_CONV_INTERVAL_MS     1000UL   // 1 Hz DS18B20 async read cycle
#define INITIAL_WARMUP_REPORT_MS  3500UL   // First boot summary once sensors calibrate
#define WDT_TIMEOUT_SECONDS       8        // Hardware Task Watchdog (8s)

// Safety Envelope & BTS7960 PWM Tuning
#define MAX_TEMP_C                65.0f
#define MAX_VIBRATION_RMS         1.80f    // m/s^2 dynamic RMS limit while running
#define MOTION_VERIFY_VIB_RMS     0.15f    // Vibrations indicating shaft spin if Hall=0
#define MIN_MOTOR_RPM             20.0f
#define MAX_MOTOR_RPM             180.0f
#define DEFAULT_TARGET_RPM        120.0f
#define STALL_TIMEOUT_MS          2500UL
#define PULSES_PER_REV            1
#define HALL_DEBOUNCE_US          2000UL
#define HALL_MIN_ZERO_TIMEOUT_MS  2500UL

#define PWM_FREQ_HZ               1000     // 1 kHz BTS7960 switching
#define PWM_RESOLUTION_BITS       8
#define PWM_CH_RPWM               0
#define MIN_START_DUTY_PCT        85       // Kickstart breakaway duty (%)
#define KICKSTART_DURATION_MS     600UL
#define MIN_RUNNING_DUTY_PCT      50
#define MAX_RUNNING_DUTY_PCT      95

// MPU6500 Registers
#define I2C_ADDR_MPU6500          0x68
#define MPU_EXPECTED_ACCEL_CONFIG 0x08     // +-4g (8192 LSB/g)
#define MPU_CAL_SAMPLES           10

// ============================================================================
// 4. WORKFLOW STATES & PIN OUTPUT DEFINITIONS (HIGH / LOW MATRIX)
// ============================================================================
//  Workflow State      | RPWM    | LPWM | R_EN | L_EN | GREEN | RED  | YELLOW | BUZZER
//  --------------------+---------+------+------+------+-------+------+--------+-------
//  WF_STOPPED          | 0 (LOW) | LOW  | LOW  | LOW  | LOW   | HIGH | LOW    | LOW
//  WF_SENSOR_WARNING   | 0 (LOW) | LOW  | LOW  | LOW  | LOW   | HIGH | HIGH   | LOW
//  WF_RUNNING          | PWM     | LOW  | HIGH | HIGH | HIGH  | LOW  | LOW    | LOW
//  WF_FAULT_LATCHED    | 0 (LOW) | LOW  | LOW  | LOW  | LOW   | HIGH | HIGH   | HIGH

enum WorkflowState {
  WF_STOPPED = 0,
  WF_SENSOR_WARNING,
  WF_RUNNING,
  WF_FAULT_LATCHED
};

enum SensorHealth {
  SH_HEALTHY = 0,
  SH_CALIBRATING,
  SH_DISCONNECTED,
  SH_INVALID_DATA,
  SH_STALE
};

inline const char* workflowStateStr(WorkflowState s) {
  switch (s) {
    case WF_STOPPED:        return "STOPPED";
    case WF_SENSOR_WARNING: return "SENSOR_WARNING";
    case WF_RUNNING:        return "RUNNING";
    case WF_FAULT_LATCHED:  return "FAULT_LATCHED";
    default:                return "UNKNOWN";
  }
}

inline const char* sensorHealthStr(SensorHealth h) {
  switch (h) {
    case SH_HEALTHY:      return "HEALTHY";
    case SH_CALIBRATING:  return "CALIBRATING";
    case SH_DISCONNECTED: return "DISCONNECTED";
    case SH_INVALID_DATA: return "INVALID_DATA";
    case SH_STALE:        return "STALE";
    default:              return "UNKNOWN";
  }
}

struct PinOutputSnapshot {
  bool rEnHigh = false;
  bool lEnHigh = false;
  bool lpwmHigh = false;
  bool greenHigh = false;
  bool redHigh = true;
  bool yellowHigh = false;
  bool buzzerHigh = false;
  int pwmDutyPct = 0;
  uint32_t ledcRaw = 0;
  uint32_t ledcFreqHz = PWM_FREQ_HZ;
};

struct ConveyorSensors {
  // Dual DS18B20
  float temp1C = NAN;
  float temp2C = NAN;
  float tempAvgC = NAN;
  float tempDiffC = NAN;
  SensorHealth temp1Health = SH_DISCONNECTED;
  SensorHealth temp2Health = SH_DISCONNECTED;
  char rom1Hex[17] = "NONE";
  char rom2Hex[17] = "NONE";

  // MPU6500
  uint8_t mpuWhoAmI = 0;
  uint8_t mpuAccelCfg = 0;
  uint8_t mpuPwrMgmt1 = 0;
  bool mpuConfigValid = false;
  bool mpuCalibrated = false;
  float accelX = 0.0f;
  float accelY = 0.0f;
  float accelZ = -9.81f;
  float accelMag = 9.81f;
  float gravityBaseline = 9.81f;
  float vibrationRms = 0.0f;
  SensorHealth mpuHealth = SH_DISCONNECTED;

  // A3144 Hall Sensor
  float actualRpm = 0.0f;
  uint32_t hallPulses = 0;
  bool hallPinActive = false;
  uint32_t hallLastPulseAgeMs = 0;
  bool hallEstablished = false;
  SensorHealth hallHealth = SH_HEALTHY;
};

// ============================================================================
// 5. GLOBAL RUNTIME STATE & SENSOR OBJECTS
// ============================================================================
OneWire g_oneWire(PIN_DS18B20_DATA);
DallasTemperature g_ds18b20(&g_oneWire);

ConveyorSensors g_sensors;
PinOutputSnapshot g_pins;

WorkflowState g_workflowState = WF_STOPPED;
String g_faultReason = "NONE";
String g_shutdownReason = "INITIAL_BOOT_SAFE_STOP";
float g_commandedRpm = 0.0f;
bool g_faultLatched = false;
bool g_pwmReady = false;
bool g_rpwmAttached = false;
bool g_kickstartActive = false;
unsigned long g_motorStartMs = 0;
unsigned long g_stallStartMs = 0;
uint32_t g_bootEpoch = 1;

// Sensor internal state
DeviceAddress g_rom1 = {0};
DeviceAddress g_rom2 = {0};
bool g_hasRom1 = false;
bool g_hasRom2 = false;
uint8_t g_ds1Err = 0, g_ds2Err = 0;
bool g_tempPending = false;
unsigned long g_lastTempReqMs = 0;
unsigned long g_lastFastMpuMs = 0;

uint8_t g_mpuErrCount = 0;
uint8_t g_mpuCfgTicks = 0;
uint8_t g_mpuScaleGlitches = 0;
bool g_gravInit = false;
float g_gravX = 0.0f, g_gravY = 0.0f, g_gravZ = 9.81f;
int g_calCount = 0;
float g_calSumX = 0.0f, g_calSumY = 0.0f, g_calSumZ = 0.0f;
float g_prevCalX = 0.0f, g_prevCalY = 0.0f, g_prevCalZ = 0.0f;
static const int VIB_WINDOW = 25;
float g_vibSq[VIB_WINDOW] = {0};
int g_vibIdx = 0, g_vibCount = 0;

// Hall ISR volatiles
volatile uint32_t g_isrLastPulseUs = 0;
volatile uint32_t g_isrIntervalUs = 0;
volatile uint32_t g_isrPulseCount = 0;
volatile bool g_isrNewPulse = false;
unsigned long g_lastPulseSeenMs = 0;
unsigned long g_hallMissingStartMs = 0;

// Reporting & Command buffer
unsigned long g_lastReportMs = 0;
bool g_bootReportPrinted = false;
String g_serialCmdBuf;

// Wi-Fi Core-0 Cloud Client State
SemaphoreHandle_t g_wifiMutex = nullptr;
TaskHandle_t g_wifiTaskHandle = nullptr;
bool g_wifiEnabled = false;
volatile bool g_wifiConnected = false;
volatile int g_wifiStatusCode = 0;
volatile int g_wifiDisconnectReason = 0;
volatile bool g_wifiAuthOk = false;
volatile int g_wifiHttpCode = 0;
volatile uint32_t g_wifiPosts = 0;
const char* volatile g_wifiStage = "DISABLED";
char g_wifiIp[20] = "";
String g_jwtToken = "";
String g_pendingCloudJson = "";
bool g_hasPendingCloudJson = false;
unsigned long g_lastCloudQueueMs = 0;
uint32_t g_cloudSeq = 0;
unsigned long g_lastWifiBeginMs = 0;
bool g_simStoppedOnce = false;

// ============================================================================
// 6. INTERRUPT & LOW-LEVEL HARDWARE HELPERS
// ============================================================================
void IRAM_ATTR onHallPulseIsr() {
  uint32_t nowUs = (uint32_t)esp_timer_get_time();
  if (g_isrPulseCount == 0) {
    g_isrLastPulseUs = nowUs;
    g_isrIntervalUs = 0;
    g_isrPulseCount = 1;
    g_isrNewPulse = true;
    return;
  }
  uint32_t delta = nowUs - g_isrLastPulseUs;
  if (delta >= HALL_DEBOUNCE_US) {
    g_isrIntervalUs = delta;
    g_isrLastPulseUs = nowUs;
    g_isrPulseCount++;
    g_isrNewPulse = true;
  }
}

bool i2cDevicePresent(uint8_t addr) {
  Wire.beginTransmission(addr);
  return (Wire.endTransmission() == 0);
}

bool writeReg(uint8_t addr, uint8_t reg, uint8_t val) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  Wire.write(val);
  return (Wire.endTransmission() == 0);
}

bool readRegs(uint8_t addr, uint8_t reg, uint8_t count, uint8_t* out) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)addr, (int)count, (int)true) != count) return false;
  for (uint8_t i = 0; i < count; i++) out[i] = Wire.read();
  return true;
}

void formatRomHex(const DeviceAddress addr, char* outBuf) {
  static const char hex[] = "0123456789ABCDEF";
  for (int i = 0; i < 8; i++) {
    outBuf[i * 2] = hex[(addr[i] >> 4) & 0x0F];
    outBuf[i * 2 + 1] = hex[addr[i] & 0x0F];
  }
  outBuf[16] = '\0';
}

// ============================================================================
// 7. WORKFLOW PIN CONTROL (EXPLICIT HIGH / LOW OUTPUT ENGINE)
// ============================================================================
bool initMotorPwm() {
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  bool ok = ledcAttach(PIN_BTS_RPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
  bool zOk = ok ? ledcWrite(PIN_BTS_RPWM, 0) : false;
  g_pins.ledcRaw = zOk ? ledcRead(PIN_BTS_RPWM) : 0;
  g_pins.ledcFreqHz = (ok && zOk) ? PWM_FREQ_HZ : 0;
  g_rpwmAttached = (ok && zOk);
  return g_rpwmAttached;
#else
  ledcSetup(PWM_CH_RPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
  ledcAttachPin(PIN_BTS_RPWM, PWM_CH_RPWM);
  ledcWrite(PWM_CH_RPWM, 0);
  g_pins.ledcRaw = 0;
  g_pins.ledcFreqHz = PWM_FREQ_HZ;
  g_rpwmAttached = true;
  return true;
#endif
}

bool writeRpwmDutyPct(int dutyPct) {
  int pwmVal = map(constrain(dutyPct, 0, 100), 0, 100, 0, 255);
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  bool ok = ledcWrite(PIN_BTS_RPWM, pwmVal);
  if (ok) {
    g_pins.ledcRaw = ledcRead(PIN_BTS_RPWM);
    g_pins.ledcFreqHz = (g_pins.ledcRaw > 0) ? ledcReadFreq(PIN_BTS_RPWM) : PWM_FREQ_HZ;
  }
  return ok;
#else
  ledcWrite(PWM_CH_RPWM, pwmVal);
  g_pins.ledcRaw = pwmVal;
  g_pins.ledcFreqHz = PWM_FREQ_HZ;
  return true;
#endif
}

int rpmToDutyPct(float rpm) {
  if (rpm <= 0.5f) return 0;
  float clamped = constrain(rpm, MIN_MOTOR_RPM, MAX_MOTOR_RPM);
  float frac = (clamped - MIN_MOTOR_RPM) / max(1.0f, MAX_MOTOR_RPM - MIN_MOTOR_RPM);
  float pct = (float)MIN_RUNNING_DUTY_PCT + frac * (float)(MAX_RUNNING_DUTY_PCT - MIN_RUNNING_DUTY_PCT);
  return constrain((int)roundf(pct), MIN_RUNNING_DUTY_PCT, MAX_RUNNING_DUTY_PCT);
}

bool sensorsReadyForRun() {
  return (g_sensors.mpuHealth == SH_HEALTHY) &&
         g_sensors.mpuConfigValid &&
         g_sensors.mpuCalibrated &&
         (g_sensors.temp1Health == SH_HEALTHY) &&
         (g_sensors.temp2Health == SH_HEALTHY) &&
         (g_sensors.hallHealth == SH_HEALTHY);
}

// Applies exact HIGH / LOW pin states for every conveyor workflow state
void applyWorkflowOutputs() {
  // Always hold LPWM LOW for strict unidirectional conveyor safety
  digitalWrite(PIN_BTS_LPWM, LOW);
  g_pins.lpwmHigh = false;

  if (g_faultLatched) {
    g_workflowState = WF_FAULT_LATCHED;
  } else if (g_commandedRpm > 0.5f && g_pwmReady) {
    g_workflowState = WF_RUNNING;
  } else if (!sensorsReadyForRun()) {
    g_workflowState = WF_SENSOR_WARNING;
  } else {
    g_workflowState = WF_STOPPED;
  }

  switch (g_workflowState) {
    case WF_RUNNING: {
      int targetDuty = rpmToDutyPct(g_commandedRpm);
      if (g_kickstartActive && (millis() - g_motorStartMs < KICKSTART_DURATION_MS)) {
        targetDuty = max(targetDuty, MIN_START_DUTY_PCT);
      } else {
        g_kickstartActive = false;
      }
      if (!g_pwmReady || !writeRpwmDutyPct(targetDuty)) {
        g_faultLatched = true;
        g_faultReason = "PWM_WRITE_FAILED";
        g_commandedRpm = 0.0f;
        digitalWrite(PIN_BTS_R_EN, LOW);
        digitalWrite(PIN_BTS_L_EN, LOW);
        g_pins.rEnHigh = false;
        g_pins.lEnHigh = false;
        g_pins.pwmDutyPct = 0;
        g_pins.greenHigh = false;
        g_pins.redHigh = true;
        g_pins.yellowHigh = true;
        g_pins.buzzerHigh = true;
      } else {
        digitalWrite(PIN_BTS_R_EN, HIGH);
        digitalWrite(PIN_BTS_L_EN, HIGH);
        g_pins.rEnHigh = true;
        g_pins.lEnHigh = true;
        g_pins.pwmDutyPct = targetDuty;
        g_pins.greenHigh = true;
        g_pins.redHigh = false;
        g_pins.yellowHigh = false;
        g_pins.buzzerHigh = false;
      }
      break;
    }

    case WF_FAULT_LATCHED:
      writeRpwmDutyPct(0);
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
      g_pins.rEnHigh = false;
      g_pins.lEnHigh = false;
      g_pins.pwmDutyPct = 0;
      g_pins.greenHigh = false;
      g_pins.redHigh = true;
      g_pins.yellowHigh = true;
      g_pins.buzzerHigh = true;
      break;

    case WF_SENSOR_WARNING:
      writeRpwmDutyPct(0);
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
      g_pins.rEnHigh = false;
      g_pins.lEnHigh = false;
      g_pins.pwmDutyPct = 0;
      g_pins.greenHigh = false;
      g_pins.redHigh = true;
      g_pins.yellowHigh = true;
      g_pins.buzzerHigh = false;
      break;

    case WF_STOPPED:
    default:
      writeRpwmDutyPct(0);
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
      g_pins.rEnHigh = false;
      g_pins.lEnHigh = false;
      g_pins.pwmDutyPct = 0;
      g_pins.greenHigh = false;
      g_pins.redHigh = true;
      g_pins.yellowHigh = false;
      g_pins.buzzerHigh = false;
      break;
  }

  digitalWrite(PIN_LED_GREEN_RUN, g_pins.greenHigh ? HIGH : LOW);
  digitalWrite(PIN_LED_RED_STOP, g_pins.redHigh ? HIGH : LOW);
  digitalWrite(PIN_LED_YELLOW_ALERT, g_pins.yellowHigh ? HIGH : LOW);
  bool buzLevel = BUZZER_ACTIVE_HIGH ? g_pins.buzzerHigh : !g_pins.buzzerHigh;
  digitalWrite(PIN_BUZZER_CTRL, buzLevel ? HIGH : LOW);
}

void latchWorkflowFault(const String& reason) {
  g_faultLatched = true;
  g_faultReason = reason;
  g_shutdownReason = reason;
  g_commandedRpm = 0.0f;
  g_kickstartActive = false;
  g_stallStartMs = 0;
  applyWorkflowOutputs();
}

// ============================================================================
// 8. SENSOR INITIALIZATION & NON-BLOCKING POLLING
// ============================================================================
bool initMPU6500() {
  g_sensors.mpuConfigValid = false;
  g_sensors.mpuCalibrated = false;
  if (!i2cDevicePresent(I2C_ADDR_MPU6500)) {
    g_sensors.mpuHealth = SH_DISCONNECTED;
    g_sensors.mpuWhoAmI = 0;
    return false;
  }
  uint8_t who = 0;
  if (!readRegs(I2C_ADDR_MPU6500, 0x75, 1, &who) ||
      (who != 0x70 && who != 0x68 && who != 0x71)) {
    g_sensors.mpuHealth = SH_INVALID_DATA;
    g_sensors.mpuWhoAmI = who;
    return false;
  }
  g_sensors.mpuWhoAmI = who;

  bool cfgOk = false;
  uint8_t pwr = 0xFF, cfg = 0xFF;
  for (int attempt = 0; attempt < 2 && !cfgOk; attempt++) {
    writeReg(I2C_ADDR_MPU6500, 0x6B, 0x80); // Full chip reset
    delay(25);
    if (!writeReg(I2C_ADDR_MPU6500, 0x6B, 0x01)) continue; // PLL clock
    delay(10);
    writeReg(I2C_ADDR_MPU6500, 0x1A, 0x03); // DLPF ~41 Hz
    if (!writeReg(I2C_ADDR_MPU6500, 0x1C, MPU_EXPECTED_ACCEL_CONFIG)) continue; // +-4g
    writeReg(I2C_ADDR_MPU6500, 0x1D, 0x03); // Accel DLPF ~44.8 Hz
    delay(5);

    if (readRegs(I2C_ADDR_MPU6500, 0x6B, 1, &pwr) &&
        readRegs(I2C_ADDR_MPU6500, 0x1C, 1, &cfg)) {
      g_sensors.mpuPwrMgmt1 = pwr;
      g_sensors.mpuAccelCfg = cfg;
      if ((pwr & 0x40) == 0 && (cfg & 0x18) == MPU_EXPECTED_ACCEL_CONFIG) {
        cfgOk = true;
      }
    }
  }

  if (!cfgOk) {
    g_sensors.mpuHealth = SH_INVALID_DATA;
    return false;
  }

  g_sensors.mpuConfigValid = true;
  g_sensors.mpuHealth = SH_CALIBRATING;
  g_mpuErrCount = 0;
  g_mpuCfgTicks = 0;
  g_mpuScaleGlitches = 0;
  g_gravInit = false;
  g_calCount = 0;
  g_calSumX = g_calSumY = g_calSumZ = 0.0f;
  g_vibIdx = 0;
  g_vibCount = 0;
  g_sensors.vibrationRms = 0.0f;
  return true;
}

void scanDS18B20() {
  g_ds18b20.begin();
  g_ds18b20.setWaitForConversion(false);
  uint8_t count = g_ds18b20.getDeviceCount();
  DeviceAddress found[2] = {{0}, {0}};
  uint8_t valid = 0;
  for (uint8_t i = 0; i < min((uint8_t)2, count); i++) {
    if (g_ds18b20.getAddress(found[valid], i)) valid++;
  }

  DeviceAddress s1 = {0}, s2 = {0};
  bool hs1 = false, hs2 = false;
  Preferences prefs;
  if (prefs.begin("cg_roms", false)) {
    hs1 = (prefs.getBytesLength("rom1") == 8) && (prefs.getBytes("rom1", s1, 8) == 8);
    hs2 = (prefs.getBytesLength("rom2") == 8) && (prefs.getBytes("rom2", s2, 8) == 8);
    if ((!hs1 || !hs2) && valid >= 2) {
      if (memcmp(found[0], found[1], 8) > 0) {
        DeviceAddress tmp;
        memcpy(tmp, found[0], 8);
        memcpy(found[0], found[1], 8);
        memcpy(found[1], tmp, 8);
      }
      memcpy(s1, found[0], 8);
      memcpy(s2, found[1], 8);
      prefs.putBytes("rom1", s1, 8);
      prefs.putBytes("rom2", s2, 8);
      hs1 = hs2 = true;
    }
    prefs.end();
  }

  g_hasRom1 = g_hasRom2 = false;
  if (hs1 && hs2) {
    for (uint8_t i = 0; i < valid; i++) {
      if (memcmp(found[i], s1, 8) == 0) { memcpy(g_rom1, found[i], 8); g_hasRom1 = true; }
      else if (memcmp(found[i], s2, 8) == 0) { memcpy(g_rom2, found[i], 8); g_hasRom2 = true; }
    }
  } else {
    if (valid >= 2 && memcmp(found[0], found[1], 8) > 0) {
      DeviceAddress tmp;
      memcpy(tmp, found[0], 8);
      memcpy(found[0], found[1], 8);
      memcpy(found[1], tmp, 8);
    }
    if (valid >= 1) { memcpy(g_rom1, found[0], 8); g_hasRom1 = true; }
    if (valid >= 2) { memcpy(g_rom2, found[1], 8); g_hasRom2 = true; }
  }

  if (g_hasRom1) {
    g_ds18b20.setResolution(g_rom1, 12);
    formatRomHex(g_rom1, g_sensors.rom1Hex);
  } else {
    g_sensors.temp1Health = SH_DISCONNECTED;
  }
  if (g_hasRom2) {
    g_ds18b20.setResolution(g_rom2, 12);
    formatRomHex(g_rom2, g_sensors.rom2Hex);
  } else {
    g_sensors.temp2Health = SH_DISCONNECTED;
  }
}

void updateMPU6500(unsigned long now, bool motorRunning) {
  if (!i2cDevicePresent(I2C_ADDR_MPU6500)) {
    if (++g_mpuErrCount >= 5) {
      g_sensors.mpuHealth = SH_DISCONNECTED;
      g_sensors.mpuConfigValid = false;
    }
    return;
  }
  if (g_sensors.mpuHealth == SH_DISCONNECTED) {
    initMPU6500();
    return;
  }

  if (++g_mpuCfgTicks >= 10) {
    g_mpuCfgTicks = 0;
    uint8_t pwr = 0xFF, cfg = 0xFF;
    if (!readRegs(I2C_ADDR_MPU6500, 0x6B, 1, &pwr) ||
        !readRegs(I2C_ADDR_MPU6500, 0x1C, 1, &cfg) ||
        (pwr & 0x40) != 0 || (cfg & 0x18) != MPU_EXPECTED_ACCEL_CONFIG) {
      initMPU6500();
      return;
    }
    g_sensors.mpuPwrMgmt1 = pwr;
    g_sensors.mpuAccelCfg = cfg;
    g_sensors.mpuConfigValid = true;
  }

  uint8_t buf[6] = {0};
  if (!readRegs(I2C_ADDR_MPU6500, 0x3B, 6, buf)) {
    if (++g_mpuErrCount >= 5) g_sensors.mpuHealth = SH_INVALID_DATA;
    return;
  }

  int16_t rx = (int16_t)((buf[0] << 8) | buf[1]);
  int16_t ry = (int16_t)((buf[2] << 8) | buf[3]);
  int16_t rz = (int16_t)((buf[4] << 8) | buf[5]);
  if (rx == 0 && ry == 0 && rz == 0) {
    if (++g_mpuErrCount >= 5) g_sensors.mpuHealth = SH_INVALID_DATA;
    return;
  }

  const float scale = 9.80665f / 8192.0f; // +-4g verified
  float ax = (float)rx * scale;
  float ay = (float)ry * scale;
  float az = (float)rz * scale;
  float mag = sqrtf(ax * ax + ay * ay + az * az);

  if (!motorRunning && (mag > 13.5f || mag < 6.0f)) {
    if (++g_mpuScaleGlitches >= 3) initMPU6500();
    return;
  }
  g_mpuScaleGlitches = 0;
  g_mpuErrCount = 0;

  g_sensors.accelX = ax;
  g_sensors.accelY = ay;
  g_sensors.accelZ = az;
  g_sensors.accelMag = mag;

  if (!g_sensors.mpuCalibrated) {
    float step = 0.0f;
    if (g_calCount > 0) {
      float dx = ax - g_prevCalX, dy = ay - g_prevCalY, dz = az - g_prevCalZ;
      step = sqrtf(dx * dx + dy * dy + dz * dz);
    }
    g_prevCalX = ax; g_prevCalY = ay; g_prevCalZ = az;

    if (mag < 7.5f || mag > 12.2f || (g_calCount > 0 && step > 0.85f)) {
      g_calCount = 0;
      g_calSumX = g_calSumY = g_calSumZ = 0.0f;
      g_sensors.mpuHealth = SH_CALIBRATING;
      return;
    }
    g_calSumX += ax; g_calSumY += ay; g_calSumZ += az;
    g_calCount++;
    if (g_calCount >= MPU_CAL_SAMPLES) {
      g_gravX = g_calSumX / (float)MPU_CAL_SAMPLES;
      g_gravY = g_calSumY / (float)MPU_CAL_SAMPLES;
      g_gravZ = g_calSumZ / (float)MPU_CAL_SAMPLES;
      g_sensors.gravityBaseline = sqrtf(g_gravX * g_gravX + g_gravY * g_gravY + g_gravZ * g_gravZ);
      g_gravInit = true;
      g_sensors.mpuCalibrated = true;
      g_sensors.mpuHealth = SH_HEALTHY;
    }
    return;
  }

  g_sensors.mpuHealth = SH_HEALTHY;
  float dx = ax - g_gravX, dy = ay - g_gravY, dz = az - g_gravZ;
  float dynSq = dx * dx + dy * dy + dz * dz;
  if (dynSq < 0.20f && fabsf(mag - g_sensors.gravityBaseline) < 0.8f) {
    g_gravX = 0.98f * g_gravX + 0.02f * ax;
    g_gravY = 0.98f * g_gravY + 0.02f * ay;
    g_gravZ = 0.98f * g_gravZ + 0.02f * az;
    g_sensors.gravityBaseline = sqrtf(g_gravX * g_gravX + g_gravY * g_gravY + g_gravZ * g_gravZ);
  }

  g_vibSq[g_vibIdx] = dynSq;
  g_vibIdx = (g_vibIdx + 1) % VIB_WINDOW;
  if (g_vibCount < VIB_WINDOW) g_vibCount++;
  float sumSq = 0.0f;
  for (int i = 0; i < g_vibCount; i++) sumSq += g_vibSq[i];
  g_sensors.vibrationRms = sqrtf(sumSq / max(1, g_vibCount));
}

void readSingleDS(bool hasRom, const DeviceAddress rom, float& outT, SensorHealth& outH, uint8_t& err) {
  if (!hasRom) { outT = NAN; outH = SH_DISCONNECTED; return; }
  float t = g_ds18b20.getTempC(rom);
  if (t == DEVICE_DISCONNECTED_C || isnan(t)) {
    if (++err >= 3) { outT = NAN; outH = SH_DISCONNECTED; }
  } else if (t < -55.0f || t > 125.0f || fabsf(t - 85.0f) < 0.001f) {
    if (++err >= 3) outH = SH_INVALID_DATA;
  } else {
    err = 0; outT = t; outH = SH_HEALTHY;
  }
}

void updateDS18B20(unsigned long now) {
  if (g_tempPending) {
    if (now - g_lastTempReqMs >= 780UL) {
      readSingleDS(g_hasRom1, g_rom1, g_sensors.temp1C, g_sensors.temp1Health, g_ds1Err);
      readSingleDS(g_hasRom2, g_rom2, g_sensors.temp2C, g_sensors.temp2Health, g_ds2Err);
      bool ok1 = (g_sensors.temp1Health == SH_HEALTHY) && !isnan(g_sensors.temp1C);
      bool ok2 = (g_sensors.temp2Health == SH_HEALTHY) && !isnan(g_sensors.temp2C);
      if (ok1 && ok2) {
        g_sensors.tempAvgC = 0.5f * (g_sensors.temp1C + g_sensors.temp2C);
        g_sensors.tempDiffC = fabsf(g_sensors.temp1C - g_sensors.temp2C);
      } else if (ok1) {
        g_sensors.tempAvgC = g_sensors.temp1C;
        g_sensors.tempDiffC = NAN;
      } else if (ok2) {
        g_sensors.tempAvgC = g_sensors.temp2C;
        g_sensors.tempDiffC = NAN;
      } else {
        g_sensors.tempAvgC = NAN;
        g_sensors.tempDiffC = NAN;
      }
      g_tempPending = false;
    }
  } else if (now - g_lastTempReqMs >= TEMP_CONV_INTERVAL_MS) {
    if (!g_hasRom1 || !g_hasRom2) scanDS18B20();
    if (g_hasRom1 || g_hasRom2) {
      g_ds18b20.requestTemperatures();
      g_tempPending = true;
    }
    g_lastTempReqMs = now;
  }
}

void updateHallRpm(unsigned long now) {
  g_sensors.hallPinActive = (digitalRead(PIN_HALL_SENSOR) == LOW);
  noInterrupts();
  uint32_t intervalUs = g_isrIntervalUs;
  g_sensors.hallPulses = g_isrPulseCount;
  bool newPulse = g_isrNewPulse;
  g_isrNewPulse = false;
  interrupts();

  if (newPulse) {
    g_lastPulseSeenMs = now;
    g_hallMissingStartMs = 0;
  }
  g_sensors.hallLastPulseAgeMs = (g_lastPulseSeenMs > 0) ? (uint32_t)(now - g_lastPulseSeenMs) : 0;

  unsigned long zeroTimeout = max((unsigned long)HALL_MIN_ZERO_TIMEOUT_MS,
                                  (unsigned long)((60000.0f / (MIN_MOTOR_RPM * PULSES_PER_REV)) * 1.75f));
  if (g_lastPulseSeenMs == 0 || (now - g_lastPulseSeenMs) > zeroTimeout) {
    g_sensors.actualRpm = 0.0f;
    if (g_commandedRpm > 25.0f && g_sensors.vibrationRms >= MOTION_VERIFY_VIB_RMS) {
      if (g_hallMissingStartMs == 0) g_hallMissingStartMs = now;
      if (now - g_hallMissingStartMs > zeroTimeout + 1000UL) {
        g_sensors.hallHealth = SH_STALE;
        g_sensors.hallEstablished = false;
      }
    } else {
      g_hallMissingStartMs = 0;
      g_sensors.hallHealth = SH_HEALTHY;
    }
  } else if (newPulse && g_sensors.hallPulses >= 2 && intervalUs > 0) {
    float instantRpm = 60000000.0f / ((float)intervalUs * (float)PULSES_PER_REV);
    if (instantRpm >= 0.0f && instantRpm <= 600.0f) {
      g_sensors.actualRpm = (g_sensors.actualRpm < 1.0f) ? instantRpm : (0.65f * g_sensors.actualRpm + 0.35f * instantRpm);
      g_sensors.hallHealth = SH_HEALTHY;
      g_sensors.hallEstablished = true;
    } else {
      g_sensors.hallHealth = SH_INVALID_DATA;
    }
  }
}

void evaluateWorkflowSafety(unsigned long now) {
  if (g_faultLatched) {
    applyWorkflowOutputs();
    return;
  }

  bool isRunning = (g_commandedRpm > 0.5f && g_pwmReady);

  // Overtemperature protection (either DS18B20 probe)
  if ((g_sensors.temp1Health == SH_HEALTHY && !isnan(g_sensors.temp1C) && g_sensors.temp1C > MAX_TEMP_C) ||
      (g_sensors.temp2Health == SH_HEALTHY && !isnan(g_sensors.temp2C) && g_sensors.temp2C > MAX_TEMP_C)) {
    latchWorkflowFault("OVERTEMPERATURE_DS18B20");
    return;
  }

  if (isRunning) {
    if (g_sensors.mpuHealth != SH_HEALTHY || !g_sensors.mpuConfigValid) {
      latchWorkflowFault("MPU6500_SENSOR_FAULT");
      return;
    }
    if (g_sensors.temp1Health != SH_HEALTHY || g_sensors.temp2Health != SH_HEALTHY) {
      latchWorkflowFault("DS18B20_SENSOR_FAULT");
      return;
    }
    if (g_sensors.vibrationRms > MAX_VIBRATION_RMS) {
      if (g_sensors.vibrationRms >= MAX_VIBRATION_RMS * 1.5f || (now - g_motorStartMs) >= 500UL) {
        latchWorkflowFault("EXCESSIVE_VIBRATION");
        return;
      }
    }
    if (now - g_motorStartMs > 3500UL) {
      if (g_sensors.actualRpm < 5.0f) {
        if (g_stallStartMs == 0) g_stallStartMs = now;
        if (now - g_stallStartMs >= STALL_TIMEOUT_MS) {
          latchWorkflowFault("MOTOR_STALL_OR_NO_HALL");
          return;
        }
      } else {
        g_stallStartMs = 0;
      }
    }
  }
  applyWorkflowOutputs();
}

// ============================================================================
// 9. CORE-0 NON-BLOCKING WI-FI + RENDER CLOUD UPLOAD (EVERY 10 SECONDS)
// ============================================================================
void onWifiEvent(WiFiEvent_t event, WiFiEventInfo_t info) {
  if (event == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
    g_wifiDisconnectReason = (int)info.wifi_sta_disconnected.reason;
  } else if (event == ARDUINO_EVENT_WIFI_STA_GOT_IP) {
    g_wifiDisconnectReason = 0;
  }
}

String extractJsonString(const String& json, const char* key) {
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

int postCloudJson(const String& path, const String& body, bool useAuth, String* outResp = nullptr) {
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
  if (useAuth && g_jwtToken.length() > 0) {
    http.addHeader("Authorization", "Bearer " + g_jwtToken);
  }
  int code = http.POST(body);
  if (outResp != nullptr && code > 0) *outResp = http.getString();
  http.end();
  return code;
}

void wifiCloudTask(void* /*arg*/) {
  vTaskDelay(pdMS_TO_TICKS(1000));
  for (;;) {
    ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(2000));

    wl_status_t st = WiFi.status();
    g_wifiStatusCode = (int)st;
    if (st != WL_CONNECTED) {
      g_wifiConnected = false;
      g_wifiStage = "CONNECTING";
      if (xSemaphoreTake(g_wifiMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
        g_wifiIp[0] = '\0';
        xSemaphoreGive(g_wifiMutex);
      }
      unsigned long now = millis();
      if (g_lastWifiBeginMs == 0 || (now - g_lastWifiBeginMs) >= 20000UL) {
        if (g_lastWifiBeginMs > 0) { WiFi.disconnect(false); vTaskDelay(pdMS_TO_TICKS(100)); }
        WiFi.begin(CONVEYORGUARD_WIFI_SSID, CONVEYORGUARD_WIFI_PASSWORD);
        g_lastWifiBeginMs = now;
      }
      unsigned long wStart = millis();
      while (WiFi.status() != WL_CONNECTED && (millis() - wStart) < 5000UL) {
        vTaskDelay(pdMS_TO_TICKS(250));
      }
      st = WiFi.status();
      g_wifiStatusCode = (int)st;
      g_wifiConnected = (st == WL_CONNECTED);
      if (!g_wifiConnected) {
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }
    }

    g_wifiConnected = true;
    String ipStr = WiFi.localIP().toString();
    if (xSemaphoreTake(g_wifiMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
      snprintf(g_wifiIp, sizeof(g_wifiIp), "%s", ipStr.c_str());
      xSemaphoreGive(g_wifiMutex);
    }

    if (g_jwtToken.length() == 0 && strlen(CONVEYORGUARD_API_PASSWORD) > 0) {
      g_wifiStage = "AUTH_IN_FLIGHT";
      String loginBody = String("{\"username\":\"") + CONVEYORGUARD_API_USERNAME +
                         "\",\"password\":\"" + CONVEYORGUARD_API_PASSWORD + "\"}";
      String resp;
      int code = postCloudJson("/auth/login", loginBody, false, &resp);
      if (code == 200) {
        String tok = extractJsonString(resp, "token");
        if (tok.length() > 0) {
          g_jwtToken = tok;
          g_wifiAuthOk = true;
          g_wifiStage = "AUTH_OK";
        }
      }
      if (!g_wifiAuthOk) {
        g_wifiHttpCode = code;
        g_wifiStage = "AUTH_ERR";
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }
    }

    String payload;
    bool hasWork = false;
    if (xSemaphoreTake(g_wifiMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      if (g_hasPendingCloudJson) {
        payload = g_pendingCloudJson;
        g_hasPendingCloudJson = false;
        hasWork = true;
      }
      xSemaphoreGive(g_wifiMutex);
    }

    if (hasWork) {
      g_wifiStage = "POST_IN_FLIGHT";
      String resp;
      int code = postCloudJson("/telemetry/ingest", payload, true, &resp);
      if (code == 401 && strlen(CONVEYORGUARD_API_PASSWORD) > 0) {
        g_jwtToken = "";
        g_wifiAuthOk = false;
      }
      g_wifiHttpCode = code;
      if (code >= 200 && code < 300) {
        g_wifiPosts++;
        g_wifiStage = "OK";
        if (!g_simStoppedOnce) {
          int sc = postCloudJson("/simulation/stop", "{}", true);
          if (sc >= 200 && sc < 300) g_simStoppedOnce = true;
        }
      } else {
        g_wifiStage = "POST_ERR";
      }
    }
  }
}

void initWifiCloud() {
  String ssid = String(CONVEYORGUARD_WIFI_SSID);
  ssid.trim();
  g_wifiEnabled = (ssid.length() > 0 && ssid != "YOUR_24GHZ_WIFI_SSID" && ssid != "YOUR_WIFI_NAME");
  if (!g_wifiEnabled) {
    g_wifiStage = "DISABLED";
    return;
  }
  g_wifiMutex = xSemaphoreCreateMutex();
  g_wifiStage = "INIT";
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
  WiFi.setMinSecurity(WIFI_AUTH_OPEN);
  WiFi.onEvent(onWifiEvent);

  wifi_country_t country = {.cc = "IN", .schan = 1, .nchan = 13, .max_tx_power = 20, .policy = WIFI_COUNTRY_POLICY_MANUAL};
  esp_wifi_set_country(&country);

  xTaskCreatePinnedToCore(wifiCloudTask, "cg_wifi_http", 10240, nullptr, 1, &g_wifiTaskHandle, 0);
}

void queueCloudTelemetryIfDue(unsigned long now) {
  if (!g_wifiEnabled || g_wifiMutex == nullptr) return;
  if (g_lastCloudQueueMs > 0 && (now - g_lastCloudQueueMs) < WIFI_TELEMETRY_INTERVAL_MS) return;

  auto numOrNull = [](float v) -> String { return (isnan(v) || isinf(v)) ? String("null") : String(v, 2); };

  String j;
  j.reserve(1024);
  j += "{\"device_id\":\""; j += DEVICE_ID;
  j += "\",\"source_mode\":\"HARDWARE\",\"sequence\":"; j += String(g_cloudSeq + 1);
  j += ",\"uptime_ms\":"; j += String(now);
  j += ",\"boot_epoch\":"; j += String(g_bootEpoch);
  j += ",\"commanded_rpm\":"; j += String(g_commandedRpm, 2);
  j += ",\"actual_rpm\":"; j += String(g_sensors.actualRpm, 2);
  j += ",\"temperature\":"; j += numOrNull(g_sensors.tempAvgC);
  j += ",\"temperature_1\":"; j += numOrNull(g_sensors.temp1C);
  j += ",\"temperature_2\":"; j += numOrNull(g_sensors.temp2C);
  j += ",\"temperature_difference\":"; j += numOrNull(g_sensors.tempDiffC);
  j += ",\"temperature_1_status\":\""; j += sensorHealthStr(g_sensors.temp1Health);
  j += "\",\"temperature_2_status\":\""; j += sensorHealthStr(g_sensors.temp2Health);
  j += "\",\"mpu_who_am_i\":\"0x";
  if (g_sensors.mpuWhoAmI < 16) j += "0";
  j += String(g_sensors.mpuWhoAmI, HEX);
  j += "\",\"vibration_rms\":"; j += String(g_sensors.vibrationRms, 3);
  j += ",\"acceleration_x\":"; j += String(g_sensors.accelX, 3);
  j += ",\"acceleration_y\":"; j += String(g_sensors.accelY, 3);
  j += ",\"acceleration_z\":"; j += String(g_sensors.accelZ, 3);
  j += ",\"pwm_duty\":"; j += String(g_pins.pwmDutyPct);
  j += ",\"calculated_pwm_duty\":"; j += String(g_pins.pwmDutyPct);
  j += ",\"applied_pwm_duty\":"; j += String(g_pins.pwmDutyPct);
  j += ",\"pwm_initialized\":"; j += (g_pwmReady ? "true" : "false");
  j += ",\"drive_output_mode\":\""; j += (g_pins.pwmDutyPct > 0 ? "PWM" : "STOPPED");
  j += "\",\"ledc_actual_freq_hz\":"; j += String(g_pins.ledcFreqHz);
  j += ",\"ledc_read_duty_raw\":"; j += String(g_pins.ledcRaw);
  j += ",\"lpwm_state\":false,\"r_en_state\":"; j += (g_pins.rEnHigh ? "true" : "false");
  j += ",\"l_en_state\":"; j += (g_pins.lEnHigh ? "true" : "false");
  j += ",\"hall_pulse_count\":"; j += String(g_sensors.hallPulses);
  j += ",\"hall_pin_state\":"; j += (g_sensors.hallPinActive ? "true" : "false");
  j += ",\"hall_last_pulse_age_ms\":"; j += String(g_sensors.hallLastPulseAgeMs);
  j += ",\"hall_operation_established\":"; j += (g_sensors.hallEstablished ? "true" : "false");
  j += ",\"motor_status\":\""; j += (g_workflowState == WF_RUNNING ? "RUNNING" : (g_faultLatched ? "FAULT_LATCHED" : "STOPPED"));
  j += "\",\"system_state\":\""; j += workflowStateStr(g_workflowState);
  j += "\",\"operating_mode\":\"STANDALONE\",\"standalone_enabled\":"; j += (g_commandedRpm > 0.5f ? "true" : "false");
  j += ",\"armed\":"; j += (g_commandedRpm > 0.5f ? "true" : "false");
  j += ",\"fault_latched\":"; j += (g_faultLatched ? "true" : "false");
  j += ",\"genuine_fault_active\":"; j += (g_faultLatched ? "true" : "false");
  j += ",\"fault_reason\":\""; j += g_faultReason;
  j += "\",\"motor_shutdown_reason\":\""; j += g_shutdownReason;
  j += "\",\"sensor_health\":{\"MPU6500\":\""; j += sensorHealthStr(g_sensors.mpuHealth);
  j += "\",\"DS18B20_1\":\""; j += sensorHealthStr(g_sensors.temp1Health);
  j += "\",\"DS18B20_2\":\""; j += sensorHealthStr(g_sensors.temp2Health);
  j += "\",\"A3144\":\""; j += sensorHealthStr(g_sensors.hallHealth);
  j += "\"},\"heartbeat_age_ms\":200}";

  if (xSemaphoreTake(g_wifiMutex, 0) == pdTRUE) {
    if (!g_hasPendingCloudJson) {
      g_pendingCloudJson = j;
      g_hasPendingCloudJson = true;
      g_lastCloudQueueMs = now;
      g_cloudSeq++;
    }
    xSemaphoreGive(g_wifiMutex);
    if (g_wifiTaskHandle != nullptr) xTaskNotifyGive(g_wifiTaskHandle);
  }
}

// ============================================================================
// 10. STRUCTURED 5-MINUTE SERIAL REPORT & SIMPLE COMMAND PARSER
// ============================================================================
void printStructuredReport(const char* triggerLabel) {
  unsigned long sec = millis() / 1000UL;
  unsigned long hh = sec / 3600UL;
  unsigned long mm = (sec % 3600UL) / 60UL;
  unsigned long ss = sec % 60UL;

  char ipCopy[20] = "";
  if (g_wifiMutex != nullptr && xSemaphoreTake(g_wifiMutex, 0) == pdTRUE) {
    snprintf(ipCopy, sizeof(ipCopy), "%s", g_wifiIp);
    xSemaphoreGive(g_wifiMutex);
  }

  Serial.println();
  Serial.println("==========================================================================");
  Serial.printf(" CONVEYORGUARD AI | %s | Uptime: %02lu:%02lu:%02lu\n",
                triggerLabel, hh, mm, ss);
  Serial.println("==========================================================================");
  Serial.printf(" WORKFLOW STATE : %-16s | FAULT REASON : %s\n",
                workflowStateStr(g_workflowState), g_faultReason.c_str());
  Serial.printf(" MOTOR CONTROL  : CmdRPM=%5.1f     | ActRPM=%5.1f | PWM=%d%% (%lu Hz)\n",
                g_commandedRpm, g_sensors.actualRpm, g_pins.pwmDutyPct, (unsigned long)g_pins.ledcFreqHz);
  Serial.println("--------------------------------------------------------------------------");
  Serial.println(" PIN STATES (HIGH / LOW):");
  Serial.printf("   BTS7960 (Motor) : R_EN(GPIO%d)=%-4s  L_EN(GPIO%d)=%-4s  LPWM(GPIO%d)=%-4s  RPWM(GPIO%d)=%d%%\n",
                PIN_BTS_R_EN, g_pins.rEnHigh ? "HIGH" : "LOW",
                PIN_BTS_L_EN, g_pins.lEnHigh ? "HIGH" : "LOW",
                PIN_BTS_LPWM, g_pins.lpwmHigh ? "HIGH" : "LOW",
                PIN_BTS_RPWM, g_pins.pwmDutyPct);
  Serial.printf("   LEDs & BUZZER   : GREEN(GPIO%d)=%-4s RED(GPIO%d)=%-4s YELLOW(GPIO%d)=%-4s BUZZER(GPIO%d)=%-4s\n",
                PIN_LED_GREEN_RUN, g_pins.greenHigh ? "HIGH" : "LOW",
                PIN_LED_RED_STOP, g_pins.redHigh ? "HIGH" : "LOW",
                PIN_LED_YELLOW_ALERT, g_pins.yellowHigh ? "HIGH" : "LOW",
                PIN_BUZZER_CTRL, g_pins.buzzerHigh ? "HIGH" : "LOW");
  Serial.println("--------------------------------------------------------------------------");
  Serial.println(" SENSORS:");
  Serial.printf("   DS18B20 #1 (GPIO%d): %6.2f C  [%-12s]  ROM=%s\n",
                PIN_DS18B20_DATA, g_sensors.temp1C, sensorHealthStr(g_sensors.temp1Health), g_sensors.rom1Hex);
  Serial.printf("   DS18B20 #2 (GPIO%d): %6.2f C  [%-12s]  ROM=%s\n",
                PIN_DS18B20_DATA, g_sensors.temp2C, sensorHealthStr(g_sensors.temp2Health), g_sensors.rom2Hex);
  Serial.printf("   TEMP AVG / DIFF   : %6.2f C  (diff %.2f C)\n",
                g_sensors.tempAvgC, g_sensors.tempDiffC);
  Serial.printf("   MPU6500 (I2C %d/%d): WHO=0x%02X VibRMS=%.3f m/s2 [%-12s] AccelZ=%.2f\n",
                PIN_I2C_SDA, PIN_I2C_SCL, g_sensors.mpuWhoAmI, g_sensors.vibrationRms,
                sensorHealthStr(g_sensors.mpuHealth), g_sensors.accelZ);
  Serial.printf("   A3144 HALL(GPIO%d): RPM=%.1f  Pulses=%lu  Magnet=%s  [%s]\n",
                PIN_HALL_SENSOR, g_sensors.actualRpm, (unsigned long)g_sensors.hallPulses,
                g_sensors.hallPinActive ? "YES" : "NO", sensorHealthStr(g_sensors.hallHealth));
  Serial.println("--------------------------------------------------------------------------");
  Serial.println(" WI-FI & RENDER CLOUD (Uploads every 10s -> MongoDB Atlas):");
  Serial.printf("   NETWORK : Enabled=%s | Connected=%s | IP=%s | RSSI=%d dBm\n",
                g_wifiEnabled ? "YES" : "NO",
                g_wifiConnected ? "YES" : "NO",
                strlen(ipCopy) > 0 ? ipCopy : "0.0.0.0",
                g_wifiConnected ? WiFi.RSSI() : 0);
  Serial.printf("   CLOUD   : Stage=%-14s | Auth=%-3s | HTTP=%d | Posts=%lu\n",
                g_wifiStage, g_wifiAuthOk ? "OK" : "NO", g_wifiHttpCode, (unsigned long)g_wifiPosts);
  Serial.println("--------------------------------------------------------------------------");
  Serial.println(" COMMANDS: Type STATUS | START [rpm] | SPEED <rpm> | STOP | RESET");
  Serial.println("==========================================================================");
}

void handleSerialLine(String line) {
  line.trim();
  if (line.length() == 0) return;
  String upper = line;
  upper.toUpperCase();

  if (upper == "STATUS" || upper == "HELP") {
    printStructuredReport("ON-DEMAND STATUS");
  } else if (upper == "STOP") {
    g_commandedRpm = 0.0f;
    g_shutdownReason = "OPERATOR_STOP";
    applyWorkflowOutputs();
    printStructuredReport("CMD: STOP");
  } else if (upper == "RESET") {
    if (!sensorsReadyForRun()) {
      Serial.println("[CMD RESET REJECTED] Wait until DS18B20, MPU6500 (calibrated) & Hall are HEALTHY.");
      return;
    }
    g_faultLatched = false;
    g_faultReason = "NONE";
    g_shutdownReason = "FAULT_RESET_READY";
    applyWorkflowOutputs();
    printStructuredReport("CMD: RESET OK");
  } else if (upper.startsWith("START")) {
    float rpm = DEFAULT_TARGET_RPM;
    int sp = line.indexOf(' ');
    if (sp > 0) rpm = line.substring(sp + 1).toFloat();
    if (g_faultLatched) {
      Serial.println("[CMD START REJECTED] Fault latched. Fix issue & send RESET first.");
      return;
    }
    if (!sensorsReadyForRun()) {
      Serial.println("[CMD START REJECTED] Sensors not ready/healthy yet.");
      return;
    }
    if (rpm < MIN_MOTOR_RPM || rpm > MAX_MOTOR_RPM) {
      Serial.printf("[CMD START REJECTED] RPM must be between %.0f and %.0f.\n", MIN_MOTOR_RPM, MAX_MOTOR_RPM);
      return;
    }
    g_commandedRpm = rpm;
    g_motorStartMs = millis();
    g_kickstartActive = true;
    g_stallStartMs = 0;
    g_shutdownReason = "NONE";
    applyWorkflowOutputs();
    printStructuredReport("CMD: START");
  } else if (upper.startsWith("SPEED ")) {
    float rpm = line.substring(6).toFloat();
    if (g_workflowState != WF_RUNNING) {
      Serial.println("[CMD SPEED REJECTED] Motor is not running.");
      return;
    }
    if (rpm < MIN_MOTOR_RPM || rpm > MAX_MOTOR_RPM) {
      Serial.printf("[CMD SPEED REJECTED] RPM must be between %.0f and %.0f.\n", MIN_MOTOR_RPM, MAX_MOTOR_RPM);
      return;
    }
    g_commandedRpm = rpm;
    applyWorkflowOutputs();
    printStructuredReport("CMD: SPEED UPDATED");
  }
}

void pollSerialInput() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      handleSerialLine(g_serialCmdBuf);
      g_serialCmdBuf = "";
    } else if (g_serialCmdBuf.length() < 128) {
      g_serialCmdBuf += c;
    }
  }
}

// ============================================================================
// 11. ARDUINO SETUP & LOOP
// ============================================================================
void setup() {
  Serial.begin(SERIAL_BAUD_RATE);
  delay(200);

  // Configure actuator & indicator pins SAFE LOW/STOPPED immediately on boot
  pinMode(PIN_BTS_R_EN, OUTPUT);
  pinMode(PIN_BTS_L_EN, OUTPUT);
  pinMode(PIN_BTS_LPWM, OUTPUT);
  pinMode(PIN_LED_GREEN_RUN, OUTPUT);
  pinMode(PIN_LED_RED_STOP, OUTPUT);
  pinMode(PIN_LED_YELLOW_ALERT, OUTPUT);
  pinMode(PIN_BUZZER_CTRL, OUTPUT);

  g_pwmReady = initMotorPwm();
  if (!g_pwmReady) {
    g_faultLatched = true;
    g_faultReason = "PWM_INIT_FAILED";
    g_shutdownReason = "PWM_INIT_FAILED";
  }
  applyWorkflowOutputs();

  // Boot epoch tracking in NVS
  Preferences prefs;
  if (prefs.begin("cg_boot", false)) {
    g_bootEpoch = prefs.getUInt("epoch", 0) + 1;
    prefs.putUInt("epoch", g_bootEpoch);
    prefs.end();
  }

  // Initialize I2C (MPU6500), OneWire (Dual DS18B20), Hall ISR, Wi-Fi Task
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000UL);
  Wire.setTimeOut(50);
  initMPU6500();

  scanDS18B20();
  if (g_hasRom1 || g_hasRom2) {
    g_ds18b20.requestTemperatures();
    g_tempPending = true;
    g_lastTempReqMs = millis();
  }

  pinMode(PIN_HALL_SENSOR, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(PIN_HALL_SENSOR), onHallPulseIsr, FALLING);

  initWifiCloud();

  // Hardware Task Watchdog
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  esp_task_wdt_config_t wdtCfg = {.timeout_ms = WDT_TIMEOUT_SECONDS * 1000, .idle_core_mask = 0, .trigger_panic = true};
  esp_task_wdt_init(&wdtCfg);
  esp_task_wdt_add(NULL);
#else
  esp_task_wdt_init(WDT_TIMEOUT_SECONDS, true);
  esp_task_wdt_add(NULL);
#endif

  Serial.println("\n[ConveyorGuard Single] Booted safely. Waiting 3.5s for initial sensor calibration...");
}

void loop() {
  esp_task_wdt_reset();
  pollSerialInput();

  unsigned long now = millis();

  // 1. Poll MPU6500 @ 50 Hz
  if (now - g_lastFastMpuMs >= SENSOR_FAST_INTERVAL_MS) {
    g_lastFastMpuMs = now;
    updateMPU6500(now, g_workflowState == WF_RUNNING);
  }

  // 2. Poll Dual DS18B20 async @ 1 Hz
  updateDS18B20(now);

  // 3. Poll A3144 Hall RPM
  updateHallRpm(now);

  // 4. Enforce conveyor workflow safety & HIGH/LOW pin states
  evaluateWorkflowSafety(now);

  // 5. Queue live telemetry to Render -> MongoDB every 10 seconds (over Core-0 Wi-Fi)
  queueCloudTelemetryIfDue(now);

  // 6. Print structured Serial Monitor report once at boot warmup (3.5s), then every 5 minutes
  if (!g_bootReportPrinted && now >= INITIAL_WARMUP_REPORT_MS) {
    g_bootReportPrinted = true;
    g_lastReportMs = now;
    printStructuredReport("INITIAL BOOT REPORT");
  } else if (g_bootReportPrinted && (now - g_lastReportMs >= SERIAL_REPORT_INTERVAL_MS)) {
    g_lastReportMs = now;
    printStructuredReport("5-MIN STRUCTURED REPORT");
  }
}
