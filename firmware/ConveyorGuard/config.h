#ifndef CONVEYORGUARD_CONFIG_H
#define CONVEYORGUARD_CONFIG_H

#include <Arduino.h>

// ============================================================================
// ConveyorGuard AI - ESP32 Hardware Pinout & Configuration
// ============================================================================
// WARNING: Do not modify GPIO assignments without documented hardware revision.
// Hardware: ESP32 DevKit V1 (ESP32-WROOM-32)

#define DEVICE_ID                 "CONVEYOR-01"
#define FIRMWARE_VERSION          "1.0.0"
#define SERIAL_BAUD_RATE          115200

// --- Sensor Pins ---
#define PIN_DS18B20_DATA          4     // OneWire temperature sensor
#define PIN_I2C_SDA               21    // Shared I2C bus: MPU6050 (0x68) + INA226 (0x40)
#define PIN_I2C_SCL               22    // Shared I2C bus clock
#define PIN_HALL_SENSOR           32    // A3144 Hall effect sensor (interrupt-capable)

// --- BTS7960 Motor Driver Pins ---
#define PIN_BTS_RPWM              25    // Forward PWM
#define PIN_BTS_LPWM              26    // Reverse PWM (kept 0 for unidirectional safety)
#define PIN_BTS_R_EN              27    // Forward enable
#define PIN_BTS_L_EN              14    // Reverse enable

// --- Status Indicator LEDs & Buzzer ---
#define PIN_LED_GREEN_RUN         18    // Green LED - RUN
#define PIN_LED_RED_STOP          19    // Red LED   - STOP
#define PIN_LED_YELLOW_ALERT      23    // Yellow LED - ALERT
#define PIN_BUZZER_CTRL           33    // 5V Active Buzzer via BC547 NPN driver

// --- I2C Addresses ---
#define I2C_ADDR_INA226           0x40
#define I2C_ADDR_MPU6050          0x68

// --- Configurable INA226 Shunt Calibration ---
// Adjust these values or update via validated SET_CALIBRATION command.
// Do not assume fixed shunt resistance or motor current rating.
#define DEFAULT_INA226_SHUNT_OHMS       0.100f  // Default 0.1 Ohm (e.g. R100)
#define DEFAULT_INA226_MAX_CURRENT_A    3.200f  // Max expected current (A)

// --- Hall Effect Sensor Geometry ---
#define DEFAULT_PULSES_PER_REV          1       // Number of magnets per shaft revolution
#define HALL_DEBOUNCE_US                2000UL  // 2 ms hardware noise filter
#define HALL_ZERO_RPM_TIMEOUT_MS        1500UL  // Report 0 RPM if no pulse within 1.5s

// --- PWM Configuration ---
#define PWM_FREQ_HZ               20000 // 20 kHz (ultrasonic, quiet motor operation)
#define PWM_RESOLUTION_BITS       8     // 0 - 255 duty
#define PWM_CH_RPWM               0
#define PWM_CH_LPWM               1

// --- Timing Intervals (Non-blocking millis) ---
#define TELEMETRY_INTERVAL_MS     200UL   // 5 Hz structured telemetry
#define SENSOR_FAST_INTERVAL_MS   20UL    // 50 Hz MPU6050 / INA226 sampling
#define TEMP_CONV_INTERVAL_MS     1000UL  // 1 Hz DS18B20 async conversion cycle
#define HEARTBEAT_TIMEOUT_MS      5000UL  // Comm timeout triggers safe stop
#define WDT_TIMEOUT_SECONDS       8       // ESP32 Task Watchdog timeout

// --- Default Local Autonomous Protection Thresholds ---
// These operate independently of Python backend, AI model, or Frontend.
#define DEFAULT_MAX_MOTOR_RPM           180.0f
#define DEFAULT_MAX_CURRENT_A           3.50f
#define DEFAULT_MAX_VOLTAGE_V           14.80f
#define DEFAULT_MIN_VOLTAGE_V           8.50f   // Only checked when motor commanded > 0
#define DEFAULT_MAX_TEMP_C              65.0f
#define DEFAULT_MAX_VIBRATION_RMS       1.80f   // m/s^2 dynamic RMS
#define DEFAULT_STALL_TIMEOUT_MS        2500UL  // Commanded > 20 RPM but actual < 5 RPM
#define DEFAULT_OVERCURRENT_HOLD_MS     600UL   // Debounce transient inrush current

// --- Security / Command Validation ---
// Shared local session token for command authorization (configurable at compile/runtime)
#define DEFAULT_AUTH_TOKEN              "CG-OP-LOCAL-2026"
#define MAX_CMD_LINE_LEN                512

#endif // CONVEYORGUARD_CONFIG_H
