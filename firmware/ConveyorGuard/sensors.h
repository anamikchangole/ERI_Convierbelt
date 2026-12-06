#ifndef CONVEYORGUARD_SENSORS_H
#define CONVEYORGUARD_SENSORS_H

#include <Arduino.h>
#include <Preferences.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include "config.h"

enum SensorStatus {
  SENSOR_HEALTHY = 0,
  SENSOR_INIT_FAILED,
  SENSOR_DISCONNECTED,
  SENSOR_INVALID_DATA,
  SENSOR_STALE
};

inline const char* sensorStatusStr(SensorStatus s) {
  switch (s) {
    case SENSOR_HEALTHY:      return "HEALTHY";
    case SENSOR_INIT_FAILED:  return "INIT_FAILED";
    case SENSOR_DISCONNECTED: return "DISCONNECTED";
    case SENSOR_INVALID_DATA: return "INVALID_DATA";
    case SENSOR_STALE:        return "STALE";
    default:                  return "UNKNOWN";
  }
}

enum MpuCalStatus {
  MPU_CAL_UNCALIBRATED = 0,
  MPU_CAL_CALIBRATING,
  MPU_CAL_CALIBRATED,
  MPU_CAL_UNSTABLE
};

inline const char* mpuCalStatusStr(MpuCalStatus c) {
  switch (c) {
    case MPU_CAL_UNCALIBRATED: return "UNCALIBRATED";
    case MPU_CAL_CALIBRATING:  return "CALIBRATING";
    case MPU_CAL_CALIBRATED:   return "CALIBRATED";
    case MPU_CAL_UNSTABLE:     return "UNSTABLE";
    default:                   return "UNKNOWN";
  }
}

enum VibrationStatus {
  VIB_CALIBRATING = 0,
  VIB_NORMAL_IDLE,
  VIB_IDLE_DISTURBANCE,
  VIB_UNSAFE_IDLE,
  VIB_OPERATIONAL_NORMAL,
  VIB_OPERATIONAL_EXCESSIVE
};

inline const char* vibrationStatusStr(VibrationStatus v) {
  switch (v) {
    case VIB_CALIBRATING:           return "CALIBRATING";
    case VIB_NORMAL_IDLE:           return "NORMAL_IDLE";
    case VIB_IDLE_DISTURBANCE:      return "IDLE_DISTURBANCE";
    case VIB_UNSAFE_IDLE:           return "UNSAFE_IDLE_VIBRATION";
    case VIB_OPERATIONAL_NORMAL:    return "OPERATIONAL_NORMAL";
    case VIB_OPERATIONAL_EXCESSIVE: return "OPERATIONAL_EXCESSIVE";
    default:                        return "UNKNOWN";
  }
}

struct SensorTelemetry {
  // MPU6500 / MPU6050 (Register-based I2C @ 0x68, WHO_AM_I 0x70 or 0x68)
  int16_t rawAccelX = 0;
  int16_t rawAccelY = 0;
  int16_t rawAccelZ = 0;
  float accelX = 0.0f;
  float accelY = 0.0f;
  float accelZ = 9.81f;
  float accelMagnitude = 9.81f;
  float gravityBaselineMag = 9.81f;
  float vibrationRms = 0.0f;
  uint8_t mpuWhoAmI = 0;
  uint8_t mpuAccelConfigReg = MPU_EXPECTED_ACCEL_CONFIG;
  uint8_t mpuPwrMgmt1Reg = 0x01;
  uint8_t mpuAccelRangeG = 4;
  bool mpuConfigValid = false;
  bool mpuResetDetected = false;
  bool mpuResetEventPending = false;
  bool mpuConfigMismatch = false;
  uint32_t mpuResetCount = 0;
  MpuCalStatus mpuCalStatus = MPU_CAL_UNCALIBRATED;
  VibrationStatus vibrationStatus = VIB_CALIBRATING;
  SensorStatus mpu6500Status = SENSOR_INIT_FAILED;

  // Dual DS18B20 on shared GPIO4 OneWire bus (identified by unique 64-bit ROM)
  float temperature1C = NAN;
  float temperature2C = NAN;
  float temperatureC = NAN;
  float tempDiffC = NAN;
  SensorStatus temp1Status = SENSOR_DISCONNECTED;
  SensorStatus temp2Status = SENSOR_DISCONNECTED;
  SensorStatus ds18b20Status = SENSOR_DISCONNECTED;
  uint8_t dsDeviceCount = 0;
  char rom1Hex[17] = "";
  char rom2Hex[17] = "";

  // A3144 Digital Hall Sensor (GPIO32 falling-edge ISR, 1 pulse/rev)
  float actualRpm = 0.0f;
  uint32_t pulseCount = 0;
  bool hallPinState = false; // Live GPIO32 active-LOW magnet state (true = magnet aligned)
  uint32_t hallLastPulseAgeMs = 0;
  bool hallOperationEstablished = false;
  SensorStatus hallStatus = SENSOR_HEALTHY;

  // Freshness timestamps
  unsigned long lastMpuReadMs = 0;
  unsigned long lastTempReadMs = 0;
};

class SensorManager {
public:
  SensorManager()
    : _oneWire(PIN_DS18B20_DATA),
      _ds18b20(&_oneWire) {}

  void begin(uint8_t pulsesPerRev) {
    _pulsesPerRev = max((uint8_t)1, pulsesPerRev);

    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
    Wire.setClock(I2C_BUS_CLOCK_HZ);
    Wire.setTimeOut(50);

    initMPU6500();
    initDS18B20();
    initHallSensor();
  }

  void setPulsesPerRev(uint8_t ppr) {
    _pulsesPerRev = max((uint8_t)1, ppr);
  }

  uint8_t getPulsesPerRev() const { return _pulsesPerRev; }

  void relearnDS18B20Roms() {
    Preferences prefs;
    prefs.begin("cg_roms", false);
    prefs.clear();
    prefs.end();
    _hasRom1 = false;
    _hasRom2 = false;
    scanDS18B20Addresses();
  }

  // Non-blocking periodic acquisition
  void update(
    float commandedRpm,
    float minRpm = DEFAULT_MIN_MOTOR_RPM,
    bool motorRunning = false,
    float maxVibrationRms = DEFAULT_MAX_VIBRATION_RMS
  ) {
    unsigned long now = millis();

    // 1. Fast loop: MPU6500 50 Hz accelerometer + register verification + RMS vibration
    if (now - _lastFastSampleMs >= SENSOR_FAST_INTERVAL_MS) {
      _lastFastSampleMs = now;
      sampleMPU6500(now, motorRunning, maxVibrationRms);
    }

    // 2. Async dual DS18B20 temperature loop
    updateDS18B20(now);

    // 3. A3144 Hall RPM calculation (speed-aware zero timeout)
    updateHallRpm(now, commandedRpm, minRpm);
  }

  const SensorTelemetry& getData() const { return _data; }

  bool consumeMpuResetEvent() {
    bool pending = _data.mpuResetEventPending;
    _data.mpuResetEventPending = false;
    return pending;
  }

  bool hasFreshHealthySensors(unsigned long maxAgeMs = SENSOR_FRESH_MAX_AGE_MS) const {
    unsigned long now = millis();
    bool mpuFresh = (_data.mpu6500Status == SENSOR_HEALTHY) &&
                    _data.mpuConfigValid &&
                    (_data.mpuCalStatus == MPU_CAL_CALIBRATED) &&
                    !_data.mpuResetDetected &&
                    (_data.lastMpuReadMs > 0) &&
                    ((now - _data.lastMpuReadMs) <= maxAgeMs);
    bool tempFresh = (_data.temp1Status == SENSOR_HEALTHY) &&
                     (_data.temp2Status == SENSOR_HEALTHY) &&
                     (_data.lastTempReadMs > 0) &&
                     ((now - _data.lastTempReadMs) <= maxAgeMs);
    bool hallOk = (_data.hallStatus == SENSOR_HEALTHY);
    return mpuFresh && tempFresh && hallOk;
  }

  // Called from IRAM-safe free ISR in ConveyorGuard.ino
  static void IRAM_ATTR onHallPulseIsr();

private:
  OneWire _oneWire;
  DallasTemperature _ds18b20;
  SensorTelemetry _data;

  DeviceAddress _rom1 = {0};
  DeviceAddress _rom2 = {0};
  bool _hasRom1 = false;
  bool _hasRom2 = false;

  uint8_t _pulsesPerRev = DEFAULT_PULSES_PER_REV;
  unsigned long _lastFastSampleMs = 0;
  unsigned long _lastTempReqMs = 0;
  bool _tempConversionPending = false;
  uint8_t _mpuErrorCount = 0;
  uint8_t _mpuCfgCheckTicks = 0;
  uint8_t _mpuScaleGlitchCount = 0;
  uint8_t _ds1ErrorCount = 0;
  uint8_t _ds2ErrorCount = 0;

  // Stationary calibration & gravity baseline stabilization
  bool _gravityInitialized = false;
  float _gravX = 0.0f;
  float _gravY = 0.0f;
  float _gravZ = 9.81f;
  int _calCount = 0;
  uint8_t _calUnstableCount = 0;
  float _calSumX = 0.0f;
  float _calSumY = 0.0f;
  float _calSumZ = 0.0f;
  float _prevCalX = 0.0f;
  float _prevCalY = 0.0f;
  float _prevCalZ = 0.0f;
  int _idleStillTicks = 0;
  float _prevIdleX = 0.0f;
  float _prevIdleY = 0.0f;
  float _prevIdleZ = 0.0f;

  static float accelLsbPerG(uint8_t accelConfigReg) {
    switch ((accelConfigReg >> 3) & 0x03) {
      case 0:  return 16384.0f; // +-2g
      case 1:  return 8192.0f;  // +-4g
      case 2:  return 4096.0f;  // +-8g
      case 3:  return 2048.0f;  // +-16g
      default: return 8192.0f;
    }
  }

  static uint8_t accelRangeGFromReg(uint8_t accelConfigReg) {
    switch ((accelConfigReg >> 3) & 0x03) {
      case 0:  return 2;
      case 1:  return 4;
      case 2:  return 8;
      case 3:  return 16;
      default: return 4;
    }
  }

  // Dynamic RMS sliding window (25 samples = 500 ms at 50 Hz)
  static const int VIB_WINDOW = 25;
  float _vibSqBuffer[VIB_WINDOW] = {0};
  int _vibIdx = 0;
  int _vibCount = 0;

  // Hall ISR volatile state
  static volatile uint32_t _isrLastPulseUs;
  static volatile uint32_t _isrPulseIntervalUs;
  static volatile uint32_t _isrPulseCount;
  static volatile bool _isrNewPulse;

  unsigned long _lastPulseSeenMs = 0;
  unsigned long _hallMissingStartMs = 0;

  // --- Low-level I2C register helpers for MPU6500 (WHO_AM_I 0x70) / MPU6050 (0x68) ---
  bool i2cDevicePresent(uint8_t addr) {
    Wire.beginTransmission(addr);
    return (Wire.endTransmission() == 0);
  }

  bool writeRegister(uint8_t addr, uint8_t reg, uint8_t val) {
    Wire.beginTransmission(addr);
    Wire.write(reg);
    Wire.write(val);
    return (Wire.endTransmission() == 0);
  }

  bool readRegisters(uint8_t addr, uint8_t startReg, uint8_t count, uint8_t* out) {
    Wire.beginTransmission(addr);
    Wire.write(startReg);
    if (Wire.endTransmission(false) != 0) {
      return false;
    }
    uint8_t got = Wire.requestFrom((int)addr, (int)count, (int)true);
    if (got != count) return false;
    for (uint8_t i = 0; i < count; i++) {
      out[i] = Wire.read();
    }
    return true;
  }

  static void formatRomHex(const DeviceAddress addr, char* outBuf) {
    static const char hex[] = "0123456789ABCDEF";
    for (int i = 0; i < 8; i++) {
      outBuf[i * 2] = hex[(addr[i] >> 4) & 0x0F];
      outBuf[i * 2 + 1] = hex[addr[i] & 0x0F];
    }
    outBuf[16] = '\0';
  }

  bool initMPU6500() {
    _data.mpuConfigValid = false;
    if (!i2cDevicePresent(I2C_ADDR_MPU6500)) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      _data.mpuWhoAmI = 0;
      _data.mpuCalStatus = MPU_CAL_UNCALIBRATED;
      return false;
    }
    uint8_t who = 0;
    if (!readRegisters(I2C_ADDR_MPU6500, 0x75 /* WHO_AM_I */, 1, &who)) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      _data.mpuWhoAmI = 0;
      _data.mpuCalStatus = MPU_CAL_UNCALIBRATED;
      return false;
    }
    _data.mpuWhoAmI = who;
    if (who != MPU_WHO_AM_I_6500 && who != MPU_WHO_AM_I_6050 && who != MPU_WHO_AM_I_9250) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      _data.mpuCalStatus = MPU_CAL_UNCALIBRATED;
      return false;
    }

    bool cfgOk = false;
    uint8_t pwrRead = 0xFF;
    uint8_t cfgRead = 0xFF;
    for (int attempt = 0; attempt < 2 && !cfgOk; attempt++) {
      // Full chip reset ensures clone MPU6500 internal ADC range latches cleanly to +-4g
      writeRegister(I2C_ADDR_MPU6500, 0x6B, 0x80);
      delay(25);
      // Wake device & select PLL X-gyro clock (PWR_MGMT_1 = 0x01)
      if (!writeRegister(I2C_ADDR_MPU6500, 0x6B, 0x01)) {
        continue;
      }
      delay(10);
      // DLPF config: ~41 Hz bandwidth (CONFIG 0x1A = 0x03)
      writeRegister(I2C_ADDR_MPU6500, 0x1A, 0x03);
      // Accel range +-4g (ACCEL_CONFIG 0x1C = 0x08 -> 8192 LSB/g)
      if (!writeRegister(I2C_ADDR_MPU6500, 0x1C, MPU_EXPECTED_ACCEL_CONFIG)) {
        continue;
      }
      // MPU6500 accel DLPF ~44.8 Hz (ACCEL_CONFIG2 0x1D = 0x03)
      writeRegister(I2C_ADDR_MPU6500, 0x1D, 0x03);
      delay(5);

      // Requirement 1: Read back and verify ACCEL_CONFIG (0x1C) and PWR_MGMT_1 (0x6B)
      if (readRegisters(I2C_ADDR_MPU6500, 0x6B, 1, &pwrRead) &&
          readRegisters(I2C_ADDR_MPU6500, 0x1C, 1, &cfgRead)) {
        _data.mpuPwrMgmt1Reg = pwrRead;
        _data.mpuAccelConfigReg = cfgRead;
        _data.mpuAccelRangeG = accelRangeGFromReg(cfgRead);
        if ((pwrRead & 0x40) == 0 && (cfgRead & 0x18) == MPU_EXPECTED_ACCEL_CONFIG) {
          cfgOk = true;
        }
      }
    }

    if (!cfgOk) {
      _data.mpuConfigValid = false;
      _data.mpuConfigMismatch = true;
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      _data.mpuCalStatus = MPU_CAL_UNCALIBRATED;
      return false;
    }

    _data.mpuConfigValid = true;
    _data.mpuConfigMismatch = false;
    _data.mpu6500Status = SENSOR_HEALTHY;
    _mpuErrorCount = 0;
    _mpuCfgCheckTicks = 0;
    _mpuScaleGlitchCount = 0;
    _gravityInitialized = false;
    _calCount = 0;
    _calUnstableCount = 0;
    _calSumX = 0.0f;
    _calSumY = 0.0f;
    _calSumZ = 0.0f;
    _idleStillTicks = 0;
    _vibIdx = 0;
    _vibCount = 0;
    _data.vibrationRms = 0.0f;
    _data.mpuCalStatus = MPU_CAL_CALIBRATING;
    _data.vibrationStatus = VIB_CALIBRATING;
    return true;
  }

  void scanDS18B20Addresses() {
    _ds18b20.begin();
    _ds18b20.setWaitForConversion(false);
    uint8_t count = _ds18b20.getDeviceCount();
    _data.dsDeviceCount = count;

    DeviceAddress found[2] = {{0}, {0}};
    uint8_t validFound = 0;
    for (uint8_t i = 0; i < min((uint8_t)2, count); i++) {
      if (_ds18b20.getAddress(found[validFound], i)) {
        validFound++;
      }
    }

    // Load previously paired canonical 64-bit ROMs from NVS so probe #1 & #2 never swap on partial failure
    DeviceAddress savedRom1 = {0};
    DeviceAddress savedRom2 = {0};
    bool hasSaved1 = false;
    bool hasSaved2 = false;
    Preferences prefs;
    if (prefs.begin("cg_roms", false)) {
      hasSaved1 = (prefs.getBytesLength("rom1") == 8) && (prefs.getBytes("rom1", savedRom1, 8) == 8);
      hasSaved2 = (prefs.getBytesLength("rom2") == 8) && (prefs.getBytes("rom2", savedRom2, 8) == 8);

      // Pair & persist sorted ROMs when both sensors are seen together for the first time
      if ((!hasSaved1 || !hasSaved2) && validFound >= 2) {
        if (memcmp(found[0], found[1], 8) > 0) {
          DeviceAddress tmp;
          memcpy(tmp, found[0], 8);
          memcpy(found[0], found[1], 8);
          memcpy(found[1], tmp, 8);
        }
        memcpy(savedRom1, found[0], 8);
        memcpy(savedRom2, found[1], 8);
        prefs.putBytes("rom1", savedRom1, 8);
        prefs.putBytes("rom2", savedRom2, 8);
        hasSaved1 = true;
        hasSaved2 = true;
      }
      prefs.end();
    }

    _hasRom1 = false;
    _hasRom2 = false;
    if (hasSaved1 && hasSaved2) {
      for (uint8_t i = 0; i < validFound; i++) {
        if (memcmp(found[i], savedRom1, 8) == 0) {
          memcpy(_rom1, found[i], 8);
          _hasRom1 = true;
        } else if (memcmp(found[i], savedRom2, 8) == 0) {
          memcpy(_rom2, found[i], 8);
          _hasRom2 = true;
        }
      }
      if (!_hasRom1) formatRomHex(savedRom1, _data.rom1Hex);
      if (!_hasRom2) formatRomHex(savedRom2, _data.rom2Hex);
    } else {
      if (validFound >= 2 && memcmp(found[0], found[1], 8) > 0) {
        DeviceAddress tmp;
        memcpy(tmp, found[0], 8);
        memcpy(found[0], found[1], 8);
        memcpy(found[1], tmp, 8);
      }
      if (validFound >= 1) { memcpy(_rom1, found[0], 8); _hasRom1 = true; }
      if (validFound >= 2) { memcpy(_rom2, found[1], 8); _hasRom2 = true; }
    }

    if (_hasRom1) {
      _ds18b20.setResolution(_rom1, 12);
      formatRomHex(_rom1, _data.rom1Hex);
    } else {
      _data.temp1Status = SENSOR_DISCONNECTED;
    }

    if (_hasRom2) {
      _ds18b20.setResolution(_rom2, 12);
      formatRomHex(_rom2, _data.rom2Hex);
    } else {
      _data.temp2Status = SENSOR_DISCONNECTED;
    }
  }

  void initDS18B20() {
    scanDS18B20Addresses();
    if (_hasRom1 || _hasRom2) {
      _ds18b20.requestTemperatures();
      _tempConversionPending = true;
      _lastTempReqMs = millis();
    } else {
      _data.ds18b20Status = SENSOR_DISCONNECTED;
    }
  }

  void initHallSensor() {
    pinMode(PIN_HALL_SENSOR, INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(PIN_HALL_SENSOR), onHallPulseIsr, FALLING);
    _data.hallStatus = SENSOR_HEALTHY;
  }

  bool verifyMpuRegisters(bool& resetOrMismatch) {
    resetOrMismatch = false;
    uint8_t pwr = 0xFF;
    uint8_t cfg = 0xFF;
    if (!readRegisters(I2C_ADDR_MPU6500, 0x6B, 1, &pwr) ||
        !readRegisters(I2C_ADDR_MPU6500, 0x1C, 1, &cfg)) {
      _data.mpuConfigValid = false;
      return false;
    }
    if ((pwr & 0x40) != 0 || (cfg & 0x18) != MPU_EXPECTED_ACCEL_CONFIG) {
      // Confirm on immediate 2nd readback to reject single-byte I2C EMI glitches during motor turn-on
      delayMicroseconds(250);
      uint8_t pwr2 = 0xFF, cfg2 = 0xFF;
      if (readRegisters(I2C_ADDR_MPU6500, 0x6B, 1, &pwr2) &&
          readRegisters(I2C_ADDR_MPU6500, 0x1C, 1, &cfg2) &&
          (pwr2 & 0x40) == 0 && (cfg2 & 0x18) == MPU_EXPECTED_ACCEL_CONFIG) {
        _data.mpuPwrMgmt1Reg = pwr2;
        _data.mpuAccelConfigReg = cfg2;
        _data.mpuAccelRangeG = accelRangeGFromReg(cfg2);
        _data.mpuConfigValid = true;
        return true;
      }
      _data.mpuPwrMgmt1Reg = pwr;
      _data.mpuAccelConfigReg = cfg;
      _data.mpuAccelRangeG = accelRangeGFromReg(cfg);
      resetOrMismatch = true;
      _data.mpuConfigValid = false;
      _data.mpuConfigMismatch = ((cfg & 0x18) != MPU_EXPECTED_ACCEL_CONFIG);
      return false;
    }
    _data.mpuPwrMgmt1Reg = pwr;
    _data.mpuAccelConfigReg = cfg;
    _data.mpuAccelRangeG = accelRangeGFromReg(cfg);
    _data.mpuConfigValid = true;
    return true;
  }

  void handleUnexpectedMpuReset(bool wasMismatch) {
    _data.mpuResetDetected = true;
    _data.mpuResetEventPending = true;
    _data.mpuConfigMismatch = wasMismatch;
    _data.mpuResetCount++;
    _data.mpuConfigValid = false;
    _data.mpu6500Status = SENSOR_INIT_FAILED;
    initMPU6500();
  }

  void updateVibrationStatus(bool motorRunning, float maxVibrationRms) {
    if (_data.mpuCalStatus == MPU_CAL_CALIBRATING || _data.mpuCalStatus == MPU_CAL_UNCALIBRATED) {
      _data.vibrationStatus = VIB_CALIBRATING;
      return;
    }
    if (motorRunning) {
      _data.vibrationStatus = (_data.vibrationRms > maxVibrationRms)
        ? VIB_OPERATIONAL_EXCESSIVE
        : VIB_OPERATIONAL_NORMAL;
      return;
    }
    if (_data.vibrationRms > maxVibrationRms || _data.mpuCalStatus == MPU_CAL_UNSTABLE) {
      _data.vibrationStatus = VIB_UNSAFE_IDLE;
    } else if (_data.vibrationRms > IDLE_DISTURBANCE_VIB_RMS) {
      _data.vibrationStatus = VIB_IDLE_DISTURBANCE;
    } else {
      _data.vibrationStatus = VIB_NORMAL_IDLE;
    }
  }

  void sampleMPU6500(unsigned long now, bool motorRunning, float maxVibrationRms) {
    if (!i2cDevicePresent(I2C_ADDR_MPU6500)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6500Status = SENSOR_DISCONNECTED;
        _data.mpuConfigValid = false;
      }
      return;
    }
    if (_data.mpu6500Status == SENSOR_INIT_FAILED || _data.mpu6500Status == SENSOR_DISCONNECTED) {
      initMPU6500();
      if (_data.mpu6500Status != SENSOR_HEALTHY) return;
    }

    // Periodically verify PWR_MGMT_1 (0x6B) and ACCEL_CONFIG (0x1C) range configuration
    _mpuCfgCheckTicks++;
    if (_mpuCfgCheckTicks >= 10) {
      _mpuCfgCheckTicks = 0;
      bool resetOrMismatch = false;
      if (!verifyMpuRegisters(resetOrMismatch)) {
        if (resetOrMismatch) {
          handleUnexpectedMpuReset(_data.mpuConfigMismatch);
          return;
        }
        _mpuErrorCount++;
        if (_mpuErrorCount >= 3) {
          _data.mpu6500Status = SENSOR_INVALID_DATA;
        }
        return;
      }
    }

    uint8_t buf[6] = {0};
    if (!readRegisters(I2C_ADDR_MPU6500, 0x3B /* ACCEL_XOUT_H */, 6, buf)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6500Status = SENSOR_INVALID_DATA;
      }
      return;
    }

    int16_t rx = (int16_t)((buf[0] << 8) | buf[1]);
    int16_t ry = (int16_t)((buf[2] << 8) | buf[3]);
    int16_t rz = (int16_t)((buf[4] << 8) | buf[5]);

    // Scale acceleration using the actual verified ACCEL_CONFIG register range
    const float scale = 9.80665f / accelLsbPerG(_data.mpuAccelConfigReg);
    float ax = (float)rx * scale;
    float ay = (float)ry * scale;
    float az = (float)rz * scale;

    if (isnan(ax) || isnan(ay) || isnan(az) ||
        (rx == 0 && ry == 0 && rz == 0)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6500Status = SENSOR_INVALID_DATA;
      }
      return;
    }

    float accelMag = sqrtf(ax * ax + ay * ay + az * az);

    // If a sudden gravity/scale shift occurs (e.g. 9.3 -> 18.6 m/s^2),
    // immediately verify 0x6B & 0x1C even during calibration, and force chip reset if scale stuck at 2x.
    bool idleScaleImplausible = (!motorRunning && (accelMag > 13.5f || accelMag < 6.0f));
    if ((_gravityInitialized && fabsf(accelMag - _data.gravityBaselineMag) > 3.5f) || idleScaleImplausible) {
      bool resetOrMismatch = false;
      if (!verifyMpuRegisters(resetOrMismatch) && resetOrMismatch) {
        handleUnexpectedMpuReset(_data.mpuConfigMismatch);
        return;
      }
      if (!motorRunning && accelMag > 13.5f) {
        _mpuScaleGlitchCount++;
        if (_mpuScaleGlitchCount >= 3) {
          handleUnexpectedMpuReset(true);
        }
        return;
      }
    } else {
      _mpuScaleGlitchCount = 0;
    }

    _mpuErrorCount = 0;
    _data.rawAccelX = rx;
    _data.rawAccelY = ry;
    _data.rawAccelZ = rz;
    _data.accelX = ax;
    _data.accelY = ay;
    _data.accelZ = az;
    _data.accelMagnitude = accelMag;
    _data.mpu6500Status = SENSOR_HEALTHY;
    _data.lastMpuReadMs = now;

    // Stationary accelerometer calibration & gravity baseline stabilization
    if (_data.mpuCalStatus == MPU_CAL_CALIBRATING || _data.mpuCalStatus == MPU_CAL_UNSTABLE) {
      bool magInGravityWindow = (accelMag >= MPU_CAL_MIN_GRAVITY_MS2 && accelMag <= MPU_CAL_MAX_GRAVITY_MS2);
      float stepMag = 0.0f;
      if (_calCount > 0) {
        float sdx = ax - _prevCalX;
        float sdy = ay - _prevCalY;
        float sdz = az - _prevCalZ;
        stepMag = sqrtf(sdx * sdx + sdy * sdy + sdz * sdz);
      }
      _prevCalX = ax;
      _prevCalY = ay;
      _prevCalZ = az;

      if (!magInGravityWindow || (_calCount > 0 && stepMag > MPU_CAL_MAX_SAMPLE_STEP)) {
        // Sensor disturbed or unplausible gravity during stationary calibration: keep monitoring live RMS
        _calCount = 0;
        _calSumX = 0.0f;
        _calSumY = 0.0f;
        _calSumZ = 0.0f;
        if (_calUnstableCount < 255) _calUnstableCount++;
        _data.mpuCalStatus = (_calUnstableCount >= 2) ? MPU_CAL_UNSTABLE : MPU_CAL_CALIBRATING;
        _vibSqBuffer[_vibIdx] = max(stepMag * stepMag, (accelMag - 9.80665f) * (accelMag - 9.80665f));
        _vibIdx = (_vibIdx + 1) % VIB_WINDOW;
        if (_vibCount < VIB_WINDOW) _vibCount++;
        float sumSq = 0.0f;
        for (int i = 0; i < _vibCount; i++) sumSq += _vibSqBuffer[i];
        _data.vibrationRms = sqrtf(sumSq / max(1, _vibCount));
        updateVibrationStatus(motorRunning, maxVibrationRms);
        return;
      }

      _calSumX += ax;
      _calSumY += ay;
      _calSumZ += az;
      _calCount++;

      if (_calCount >= MPU_CAL_SAMPLES) {
        _gravX = _calSumX / (float)MPU_CAL_SAMPLES;
        _gravY = _calSumY / (float)MPU_CAL_SAMPLES;
        _gravZ = _calSumZ / (float)MPU_CAL_SAMPLES;
        _data.gravityBaselineMag = sqrtf(_gravX * _gravX + _gravY * _gravY + _gravZ * _gravZ);
        _gravityInitialized = true;
        _data.mpuCalStatus = MPU_CAL_CALIBRATED;
        _data.mpuResetDetected = false;
        _data.mpuConfigMismatch = false;
        _vibIdx = 0;
        _vibCount = 0;
        _data.vibrationRms = 0.0f;
        _idleStillTicks = 0;
        _prevIdleX = ax;
        _prevIdleY = ay;
        _prevIdleZ = az;
      }
      updateVibrationStatus(motorRunning, maxVibrationRms);
      return;
    }

    float dx = ax - _gravX;
    float dy = ay - _gravY;
    float dz = az - _gravZ;
    float dynMagSq = dx * dx + dy * dy + dz * dz;

    // Gravity baseline stabilization:
    // Only adapt EMA smoothly when sensor is calm near calibrated gravity; freeze during vibration spikes.
    if (dynMagSq < 0.20f && fabsf(accelMag - _data.gravityBaselineMag) < 0.8f) {
      const float alpha = 0.02f;
      _gravX = (1.0f - alpha) * _gravX + alpha * ax;
      _gravY = (1.0f - alpha) * _gravY + alpha * ay;
      _gravZ = (1.0f - alpha) * _gravZ + alpha * az;
      _data.gravityBaselineMag = sqrtf(_gravX * _gravX + _gravY * _gravY + _gravZ * _gravZ);
      _idleStillTicks = 0;
    } else if (!motorRunning && accelMag >= MPU_CAL_MIN_GRAVITY_MS2 && accelMag <= MPU_CAL_MAX_GRAVITY_MS2) {
      // If sensor was repositioned while motor OFF and has now been stationary for 500 ms,
      // re-anchor gravity baseline instead of treating static tilt as continuous vibration.
      float idDx = ax - _prevIdleX;
      float idDy = ay - _prevIdleY;
      float idDz = az - _prevIdleZ;
      if ((idDx * idDx + idDy * idDy + idDz * idDz) < 0.04f) {
        _idleStillTicks++;
        if (_idleStillTicks >= MPU_CAL_SAMPLES) {
          _gravX = ax;
          _gravY = ay;
          _gravZ = az;
          _data.gravityBaselineMag = accelMag;
          _idleStillTicks = 0;
          _vibIdx = 0;
          _vibCount = 0;
          _data.vibrationRms = 0.0f;
        }
      } else {
        _idleStillTicks = 0;
      }
    } else {
      _idleStillTicks = 0;
    }
    _prevIdleX = ax;
    _prevIdleY = ay;
    _prevIdleZ = az;

    // Recompute delta against stabilized baseline
    dx = ax - _gravX;
    dy = ay - _gravY;
    dz = az - _gravZ;
    dynMagSq = dx * dx + dy * dy + dz * dz;

    _vibSqBuffer[_vibIdx] = dynMagSq;
    _vibIdx = (_vibIdx + 1) % VIB_WINDOW;
    if (_vibCount < VIB_WINDOW) _vibCount++;

    float sumSq = 0.0f;
    for (int i = 0; i < _vibCount; i++) {
      sumSq += _vibSqBuffer[i];
    }
    _data.vibrationRms = sqrtf(sumSq / max(1, _vibCount));
    updateVibrationStatus(motorRunning, maxVibrationRms);
  }

  void evaluateSingleDS18B20(
    bool hasRom,
    const DeviceAddress rom,
    float& outTemp,
    SensorStatus& outStatus,
    uint8_t& errCount
  ) {
    if (!hasRom) {
      outTemp = NAN;
      outStatus = SENSOR_DISCONNECTED;
      return;
    }
    float t = _ds18b20.getTempC(rom);
    if (t == DEVICE_DISCONNECTED_C || isnan(t)) {
      errCount++;
      if (errCount >= 3) {
        outTemp = NAN;
        outStatus = SENSOR_DISCONNECTED;
      }
    } else if (t < -55.0f || t > 125.0f || fabs(t - 85.0f) < 0.001f) {
      errCount++;
      if (errCount >= 3) {
        outStatus = SENSOR_INVALID_DATA;
      }
    } else {
      errCount = 0;
      outTemp = t;
      outStatus = SENSOR_HEALTHY;
    }
  }

  void updateDS18B20(unsigned long now) {
    if (_tempConversionPending) {
      // 12-bit DS18B20 conversion takes up to 750 ms
      if (now - _lastTempReqMs >= 780UL) {
        evaluateSingleDS18B20(_hasRom1, _rom1, _data.temperature1C, _data.temp1Status, _ds1ErrorCount);
        evaluateSingleDS18B20(_hasRom2, _rom2, _data.temperature2C, _data.temp2Status, _ds2ErrorCount);

        bool ok1 = (_data.temp1Status == SENSOR_HEALTHY) && !isnan(_data.temperature1C);
        bool ok2 = (_data.temp2Status == SENSOR_HEALTHY) && !isnan(_data.temperature2C);
        if (ok1 && ok2) {
          _data.temperatureC = 0.5f * (_data.temperature1C + _data.temperature2C);
          _data.tempDiffC = fabsf(_data.temperature1C - _data.temperature2C);
          _data.ds18b20Status = SENSOR_HEALTHY;
          _data.lastTempReadMs = now;
        } else if (ok1) {
          _data.temperatureC = _data.temperature1C;
          _data.tempDiffC = NAN;
          _data.ds18b20Status = (_hasRom2 ? _data.temp2Status : SENSOR_DISCONNECTED);
          _data.lastTempReadMs = now;
        } else if (ok2) {
          _data.temperatureC = _data.temperature2C;
          _data.tempDiffC = NAN;
          _data.ds18b20Status = _data.temp1Status;
          _data.lastTempReadMs = now;
        } else {
          _data.temperatureC = NAN;
          _data.tempDiffC = NAN;
          _data.ds18b20Status = SENSOR_DISCONNECTED;
        }
        _tempConversionPending = false;
      }
    } else if (now - _lastTempReqMs >= TEMP_CONV_INTERVAL_MS) {
      if (!_hasRom1 || !_hasRom2) {
        scanDS18B20Addresses();
      }
      if (!_hasRom1 && !_hasRom2) {
        _data.ds18b20Status = SENSOR_DISCONNECTED;
        _data.temp1Status = SENSOR_DISCONNECTED;
        _data.temp2Status = SENSOR_DISCONNECTED;
        _lastTempReqMs = now;
        return;
      }
      _ds18b20.requestTemperatures();
      _tempConversionPending = true;
      _lastTempReqMs = now;
    }
  }

  static unsigned long computeHallZeroTimeoutMs(float minRpm, uint8_t pulsesPerRev) {
    float effMinRpm = max(5.0f, minRpm);
    uint8_t effPpr = max((uint8_t)1, pulsesPerRev);
    float maxPulsePeriodMs = 60000.0f / (effMinRpm * (float)effPpr);
    return max((unsigned long)HALL_MIN_ZERO_TIMEOUT_MS, (unsigned long)(maxPulsePeriodMs * 1.75f));
  }

  void updateHallRpm(unsigned long now, float commandedRpm, float minRpm) {
    uint32_t intervalUs = 0;
    bool newPulse = false;

    _data.hallPinState = (digitalRead(PIN_HALL_SENSOR) == LOW);

    noInterrupts();
    intervalUs = _isrPulseIntervalUs;
    _data.pulseCount = _isrPulseCount;
    newPulse = _isrNewPulse;
    _isrNewPulse = false;
    interrupts();

    if (newPulse) {
      _lastPulseSeenMs = now;
      _hallMissingStartMs = 0;
    }
    _data.hallLastPulseAgeMs = (_lastPulseSeenMs > 0) ? (uint32_t)(now - _lastPulseSeenMs) : 0;

    unsigned long zeroTimeoutMs = computeHallZeroTimeoutMs(minRpm, _pulsesPerRev);
    if (_lastPulseSeenMs == 0 || (now - _lastPulseSeenMs) > zeroTimeoutMs) {
      _data.actualRpm = 0.0f;
      if (commandedRpm > 25.0f && _data.vibrationRms >= MOTION_VERIFY_VIB_RMS) {
        if (_hallMissingStartMs == 0) _hallMissingStartMs = now;
        if (now - _hallMissingStartMs > (zeroTimeoutMs + 1000UL)) {
          _data.hallStatus = SENSOR_STALE;
          _data.hallOperationEstablished = false;
        }
      } else {
        _hallMissingStartMs = 0;
        _data.hallStatus = SENSOR_HEALTHY;
      }
    } else if (newPulse && _data.pulseCount >= 2 && intervalUs > 0) {
      _hallMissingStartMs = 0;
      float instantRpm = (60000000.0f / ((float)intervalUs * (float)_pulsesPerRev));
      if (instantRpm >= 0.0f && instantRpm <= 600.0f) {
        if (_data.actualRpm < 1.0f) {
          _data.actualRpm = instantRpm;
        } else {
          _data.actualRpm = 0.65f * _data.actualRpm + 0.35f * instantRpm;
        }
        _data.hallStatus = SENSOR_HEALTHY;
        _data.hallOperationEstablished = true;
      } else {
        _data.hallStatus = SENSOR_INVALID_DATA;
        _data.hallOperationEstablished = false;
      }
    } else if (newPulse && _data.pulseCount == 1) {
      // First pulse detected cleanly without fabricating RPM from boot time
      _data.hallStatus = SENSOR_HEALTHY;
    }
  }
};

volatile uint32_t SensorManager::_isrLastPulseUs = 0;
volatile uint32_t SensorManager::_isrPulseIntervalUs = 0;
volatile uint32_t SensorManager::_isrPulseCount = 0;
volatile bool SensorManager::_isrNewPulse = false;

#endif // CONVEYORGUARD_SENSORS_H
