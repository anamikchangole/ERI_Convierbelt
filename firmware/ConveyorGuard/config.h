#ifndef CONVEYORGUARD_CONFIG_H
#define CONVEYORGUARD_CONFIG_H

#include <Arduino.h>

#if defined(__has_include)
  #if __has_include("secrets.h")
    #include "secrets.h"
  #endif
#endif

// ============================================================================
// ConveyorGuard AI - ESP32 Hardware Pinout & Configuration (Final Hardware)
// ============================================================================
// Hardware: ESP32 Dev Module (ESP32-WROOM-32)
// Sensors : 2x DS18B20 (GPIO4 OneWire), MPU6500 (I2C 0x68, WHO_AM_I 0x70),
//           A3144 Digital Hall Sensor (GPIO32 falling-edge ISR, 1 magnet/rev)
// INA226  : Physically removed — not required anywhere.

#define DEVICE_ID                 "CONVEYOR-01"
#define FIRMWARE_VERSION          "2.0.0"
#define SERIAL_BAUD_RATE          115200

// --- Sensor Pins ---
#define PIN_DS18B20_DATA          4     // OneWire bus: DS18B20 Sensor 1 & Sensor 2
#define PIN_I2C_SDA               21    // I2C bus: MPU6500 (0x68, WHO_AM_I 0x70)
#define PIN_I2C_SCL               22    // I2C bus clock
#define PIN_HALL_SENSOR           32    // A3144 digital Hall sensor (falling-edge ISR)

// --- BTS7960 Motor Driver Pins ---
#define PIN_BTS_RPWM              25    // Forward PWM (20 kHz)
#define PIN_BTS_LPWM              26    // Reverse PWM (held 0 for unidirectional safety)
#define PIN_BTS_R_EN              27    // Forward enable
#define PIN_BTS_L_EN              14    // Reverse enable

// --- Status Indicator LEDs & Buzzer ---
#define PIN_LED_GREEN_RUN         18    // Green LED - RUN
#define PIN_LED_RED_STOP          19    // Red LED   - STOP
#define PIN_LED_YELLOW_ALERT      23    // Yellow LED - ALERT
#define PIN_BUZZER_CTRL           13    // Buzzer on GPIO13
#define DEFAULT_BUZZER_ACTIVE_HIGH true // Active-HIGH confirmed (configurable)

// --- I2C Addresses & Chip IDs ---
#define I2C_ADDR_MPU6500          0x68
#define MPU_WHO_AM_I_6500         0x70
#define MPU_WHO_AM_I_6050         0x68
#define MPU_WHO_AM_I_9250         0x71

// --- Hall Effect Sensor Geometry (A3144, 1 magnet/rev) ---
#define DEFAULT_PULSES_PER_REV          1
#define HALL_DEBOUNCE_US                2000UL  // 2 ms hardware noise filter
#define HALL_MIN_ZERO_TIMEOUT_MS        2500UL  // Floor for speed-aware zero-RPM timeout

// --- PWM Configuration & Calibrated BTS7960 Drive ---
// 1 kHz (1 ms period) matches BTS7960/IBT-2 74HC244 switching characteristics without
// 20 kHz dead-time pulse starvation or excessive I2C switching EMI.
// LPWM (GPIO26) stays solid LOW GPIO for strict unidirectional safety.
#define PWM_FREQ_HZ               1000  // 1 kHz (optimal for BTS7960 H-bridge torque)
#define PWM_RESOLUTION_BITS       8     // 0 - 255 duty
#define PWM_CH_RPWM               0
#define PWM_CH_LPWM               1
#define I2C_BUS_CLOCK_HZ          100000UL // 100 kHz standard I2C for high noise immunity
#define DEFAULT_MIN_START_DUTY_PCT      85    // Calibrated breakaway duty (%) to overcome gearbox static friction
#define DEFAULT_KICKSTART_DURATION_MS   600UL // Brief static-friction breakaway window (ms)
#define DEFAULT_MIN_RUNNING_DUTY_PCT    50    // Minimum steady running duty (%) at min RPM
#define DEFAULT_MAX_RUNNING_DUTY_PCT    95    // Maximum running duty (%) at max RPM
#define OUTPUT_DIAG_DEFAULT_MS          2500UL // Safe bounded Digital vs PWM diagnostic duration
#define OUTPUT_DIAG_MAX_MS              3000UL // Hard upper cap (3s) for output diagnostic mode

// --- Default Operating Mode ---
// ESP32 boots in STANDALONE mode by default so normal motor operation is
// independent of website/backend heartbeat, while NEVER auto-starting on boot,
// watchdog reset, or fault recovery without an explicit operator command.
#define DEFAULT_STANDALONE_MODE         true
#define DEFAULT_STANDALONE_TARGET_RPM   120.0f

// --- Timing Intervals (Non-blocking millis) ---
#define TELEMETRY_INTERVAL_MS     200UL   // 5 Hz structured telemetry
#define SENSOR_FAST_INTERVAL_MS   20UL    // 50 Hz MPU6500 sampling
#define TEMP_CONV_INTERVAL_MS     1000UL  // 1 Hz DS18B20 async conversion cycle
#define HEARTBEAT_TIMEOUT_MS      5000UL  // Comm timeout triggers safe stop
#define SENSOR_FRESH_MAX_AGE_MS   4000UL  // Max sensor reading age for motor arm/start
#define DEMO_DURATION_MS          4000UL  // Bounded 4-second hardware demonstration timer
#define WDT_TIMEOUT_SECONDS       8       // ESP32 Task Watchdog timeout

// --- Default Local Autonomous Protection Thresholds ---
// These operate independently of Python backend, AI model, or Frontend.
#define DEFAULT_MAX_MOTOR_RPM           180.0f
#define DEFAULT_MIN_MOTOR_RPM           20.0f
#define DEFAULT_MAX_TEMP_C              65.0f
#define DEFAULT_MAX_VIBRATION_RMS       1.80f   // m/s^2 dynamic RMS
#define IDLE_DISTURBANCE_VIB_RMS        0.45f   // Stationary handling vs calm idle threshold
#define VIBRATION_START_SETTLE_MS       500UL   // Brief kickstart/switch settle (severe >1.5x trips immediately)
#define MOTION_VERIFY_VIB_RMS           0.15f   // Minimum dynamic vibration indicating rotor motion when Hall=0
#define DEFAULT_STALL_TIMEOUT_MS        2500UL  // Commanded > 25 RPM but actual < 5 RPM
#define DEFAULT_DEMO_SPEED_REDUCTION    0.65f   // Safe bounded speed factor during mech demo

// --- MPU6500 Expected Register Config & Stationary Calibration ---
#define MPU_EXPECTED_ACCEL_CONFIG       0x08    // AFS_SEL=1 -> +-4g (8192 LSB/g)
#define MPU_CAL_SAMPLES                 10      // Fast stationary gravity baseline calibration
#define MPU_CAL_MAX_SAMPLE_STEP         0.85f   // Max allowed sample step (m/s^2) while calibrating
#define MPU_CAL_MIN_GRAVITY_MS2         7.50f
#define MPU_CAL_MAX_GRAVITY_MS2         12.20f

// --- Security / Command Validation ---
// Provision real credentials in secrets.h (gitignored).
#ifndef CONVEYORGUARD_AUTH_TOKEN
  #define CONVEYORGUARD_AUTH_TOKEN      "CHANGE_ME_OP_TOKEN"
#endif
#ifndef CONVEYORGUARD_HMAC_SECRET
  #define CONVEYORGUARD_HMAC_SECRET     "CHANGE_ME_HMAC_SECRET"
#endif

#define DEFAULT_AUTH_TOKEN              CONVEYORGUARD_AUTH_TOKEN
#define DEFAULT_HMAC_SECRET             CONVEYORGUARD_HMAC_SECRET
#define MAX_CMD_LINE_LEN                768
#define CMD_REPLAY_CACHE_SIZE           16

// --- Optional Direct ESP32 Wi-Fi -> Render Cloud -> MongoDB Atlas Telemetry ---
// Configure CONVEYORGUARD_WIFI_SSID & CONVEYORGUARD_WIFI_PASSWORD in secrets.h
#ifndef CONVEYORGUARD_WIFI_SSID
  #define CONVEYORGUARD_WIFI_SSID       ""
#endif
#ifndef CONVEYORGUARD_WIFI_PASSWORD
  #define CONVEYORGUARD_WIFI_PASSWORD   ""
#endif
#ifndef CONVEYORGUARD_CLOUD_API_BASE
  #define CONVEYORGUARD_CLOUD_API_BASE  "https://eri-convierbelt.onrender.com/api"
#endif
#ifndef CONVEYORGUARD_API_USERNAME
  #define CONVEYORGUARD_API_USERNAME    "admin"
#endif
#ifndef CONVEYORGUARD_API_PASSWORD
  #define CONVEYORGUARD_API_PASSWORD    ""
#endif
#define WIFI_TELEMETRY_INTERVAL_MS      10000UL // 10-second real-time cloud upload interval

// --- Offline Incident Recorder & Persistent Queue (LittleFS) ---
#define OFFLINE_INCIDENTS_FILE          "/incidents.jsonl"
#define OFFLINE_INCIDENTS_TMP           "/incidents.tmp"
#define OFFLINE_INCIDENT_MAX_QUEUE      24
#define OFFLINE_SYNC_RETRY_INTERVAL_MS  1500UL
#define STOPPED_SENSOR_FAULT_DEBOUNCE_MS 3000UL

#endif // CONVEYORGUARD_CONFIG_H
