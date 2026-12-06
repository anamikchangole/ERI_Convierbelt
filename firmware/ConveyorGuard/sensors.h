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

struct SensorTelemetry {
  // MPU6500 / MPU6050 (Register-based I2C @ 0x68, WHO_AM_I 0x70 or 0x68)
  float accelX = 0.0f;
  float accelY = 0.0f;
  float accelZ = 9.81f;
  float vibrationRms = 0.0f;
  uint8_t mpuWhoAmI = 0;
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
    Wire.setClock(400000);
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
  void update(float commandedRpm, float minRpm = DEFAULT_MIN_MOTOR_RPM) {
    unsigned long now = millis();

    // 1. Fast loop: MPU6500 50 Hz accelerometer + RMS vibration
    if (now - _lastFastSampleMs >= SENSOR_FAST_INTERVAL_MS) {
      _lastFastSampleMs = now;
      sampleMPU6500(now);
    }

    // 2. Async dual DS18B20 temperature loop
    updateDS18B20(now);

    // 3. A3144 Hall RPM calculation (speed-aware zero timeout)
    updateHallRpm(now, commandedRpm, minRpm);
  }

  const SensorTelemetry& getData() const { return _data; }

  bool hasFreshHealthySensors(unsigned long maxAgeMs = SENSOR_FRESH_MAX_AGE_MS) const {
    unsigned long now = millis();
    bool mpuFresh = (_data.mpu6500Status == SENSOR_HEALTHY) &&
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
  uint8_t _ds1ErrorCount = 0;
  uint8_t _ds2ErrorCount = 0;

  // Static gravity baseline (EMA low-pass filter per axis)
  bool _gravityInitialized = false;
  float _gravX = 0.0f;
  float _gravY = 0.0f;
  float _gravZ = 9.81f;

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
    if (!i2cDevicePresent(I2C_ADDR_MPU6500)) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      _data.mpuWhoAmI = 0;
      return false;
    }
    uint8_t who = 0;
    if (!readRegisters(I2C_ADDR_MPU6500, 0x75 /* WHO_AM_I */, 1, &who)) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      _data.mpuWhoAmI = 0;
      return false;
    }
    _data.mpuWhoAmI = who;
    if (who != MPU_WHO_AM_I_6500 && who != MPU_WHO_AM_I_6050 && who != MPU_WHO_AM_I_9250) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      return false;
    }

    // Wake device & select PLL X-gyro clock (PWR_MGMT_1 = 0x01)
    if (!writeRegister(I2C_ADDR_MPU6500, 0x6B, 0x01)) {
      _data.mpu6500Status = SENSOR_INIT_FAILED;
      return false;
    }
    delay(10);
    // DLPF config: ~41 Hz bandwidth (CONFIG 0x1A = 0x03)
    writeRegister(I2C_ADDR_MPU6500, 0x1A, 0x03);
    // Accel range +-4g (ACCEL_CONFIG 0x1C = 0x08 -> 8192 LSB/g)
    writeRegister(I2C_ADDR_MPU6500, 0x1C, 0x08);
    // MPU6500 accel DLPF ~44.8 Hz (ACCEL_CONFIG2 0x1D = 0x03)
    writeRegister(I2C_ADDR_MPU6500, 0x1D, 0x03);

    _data.mpu6500Status = SENSOR_HEALTHY;
    _mpuErrorCount = 0;
    _mpuCfgCheckTicks = 0;
    _gravityInitialized = false;
    _vibIdx = 0;
    _vibCount = 0;
    _data.vibrationRms = 0.0f;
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

  void sampleMPU6500(unsigned long now) {
    if (!i2cDevicePresent(I2C_ADDR_MPU6500)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6500Status = SENSOR_DISCONNECTED;
      }
      return;
    }
    if (_data.mpu6500Status == SENSOR_INIT_FAILED || _data.mpu6500Status == SENSOR_DISCONNECTED) {
      initMPU6500();
      if (_data.mpu6500Status != SENSOR_HEALTHY) return;
    }

    // Periodically confirm MPU6500 did not brown-out/reset back to +-2g (ACCEL_CONFIG 0x00) or SLEEP
    _mpuCfgCheckTicks++;
    if (_mpuCfgCheckTicks >= 10) {
      _mpuCfgCheckTicks = 0;
      uint8_t pwr = 0, cfg = 0;
      if (!readRegisters(I2C_ADDR_MPU6500, 0x6B, 1, &pwr) ||
          !readRegisters(I2C_ADDR_MPU6500, 0x1C, 1, &cfg) ||
          (pwr & 0x40) != 0 ||
          (cfg & 0x18) != 0x08) {
        initMPU6500();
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

    const float scale = 9.80665f / 8192.0f; // +-4g
    float ax = (float)rx * scale;
    float ay = (float)ry * scale;
    float az = (float)rz * scale;

    if (isnan(ax) || isnan(ay) || isnan(az) ||
        (fabs(ax) < 0.0001f && fabs(ay) < 0.0001f && fabs(az) < 0.0001f)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6500Status = SENSOR_INVALID_DATA;
      }
      return;
    }

    _mpuErrorCount = 0;
    _data.accelX = ax;
    _data.accelY = ay;
    _data.accelZ = az;
    _data.mpu6500Status = SENSOR_HEALTHY;
    _data.lastMpuReadMs = now;

    // Remove static gravity acceleration via slow EMA baseline (alpha = 0.05)
    if (!_gravityInitialized) {
      _gravX = ax;
      _gravY = ay;
      _gravZ = az;
      _gravityInitialized = true;
    } else {
      const float alpha = 0.05f;
      _gravX = (1.0f - alpha) * _gravX + alpha * ax;
      _gravY = (1.0f - alpha) * _gravY + alpha * ay;
      _gravZ = (1.0f - alpha) * _gravZ + alpha * az;
    }

    float dx = ax - _gravX;
    float dy = ay - _gravY;
    float dz = az - _gravZ;
    float dynMagSq = dx * dx + dy * dy + dz * dz;

    // If a sudden large step occurred, immediately verify ACCEL_CONFIG didn't POR-reset to +-2g (16384 LSB/g)
    if (dynMagSq > 4.0f) {
      uint8_t pwr = 0, cfg = 0;
      if (!readRegisters(I2C_ADDR_MPU6500, 0x6B, 1, &pwr) ||
          !readRegisters(I2C_ADDR_MPU6500, 0x1C, 1, &cfg) ||
          (pwr & 0x40) != 0 ||
          (cfg & 0x18) != 0x08) {
        initMPU6500();
        return;
      }
    }

    _vibSqBuffer[_vibIdx] = dynMagSq;
    _vibIdx = (_vibIdx + 1) % VIB_WINDOW;
    if (_vibCount < VIB_WINDOW) _vibCount++;

    float sumSq = 0.0f;
    for (int i = 0; i < _vibCount; i++) {
      sumSq += _vibSqBuffer[i];
    }
    _data.vibrationRms = sqrtf(sumSq / max(1, _vibCount));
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

    unsigned long zeroTimeoutMs = computeHallZeroTimeoutMs(minRpm, _pulsesPerRev);
    if (_lastPulseSeenMs == 0 || (now - _lastPulseSeenMs) > zeroTimeoutMs) {
      _data.actualRpm = 0.0f;
      if (commandedRpm > 25.0f && _data.vibrationRms > 0.05f) {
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
