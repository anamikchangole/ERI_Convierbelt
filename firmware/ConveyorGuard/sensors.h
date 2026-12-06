#ifndef CONVEYORGUARD_SENSORS_H
#define CONVEYORGUARD_SENSORS_H

#include <Arduino.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
#include <INA226.h>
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
  // INA226
  float currentA = 0.0f;
  float voltageV = 0.0f;
  float powerW = 0.0f;
  SensorStatus ina226Status = SENSOR_INIT_FAILED;

  // MPU6050
  float accelX = 0.0f;
  float accelY = 0.0f;
  float accelZ = 9.81f;
  float vibrationRms = 0.0f;
  SensorStatus mpu6050Status = SENSOR_INIT_FAILED;

  // DS18B20
  float temperatureC = 0.0f;
  SensorStatus ds18b20Status = SENSOR_INIT_FAILED;

  // A3144 Hall Sensor
  float actualRpm = 0.0f;
  uint32_t pulseCount = 0;
  SensorStatus hallStatus = SENSOR_HEALTHY;
};

class SensorManager {
public:
  SensorManager()
    : _oneWire(PIN_DS18B20_DATA),
      _ds18b20(&_oneWire),
      _ina226(I2C_ADDR_INA226) {}

  void begin(float shuntOhms, float maxExpectedCurrentA, uint8_t pulsesPerRev) {
    _shuntOhms = shuntOhms;
    _maxExpectedCurrentA = maxExpectedCurrentA;
    _pulsesPerRev = max((uint8_t)1, pulsesPerRev);

    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
    Wire.setTimeOut(50); // Prevent I2C lockups

    initINA226();
    initMPU6050();
    initDS18B20();
    initHallSensor();
  }

  bool reconfigureINA226(float shuntOhms, float maxExpectedCurrentA) {
    if (shuntOhms <= 0.0001f || maxExpectedCurrentA <= 0.05f) {
      return false;
    }
    _shuntOhms = shuntOhms;
    _maxExpectedCurrentA = maxExpectedCurrentA;
    return initINA226();
  }

  void setPulsesPerRev(uint8_t ppr) {
    _pulsesPerRev = max((uint8_t)1, ppr);
  }

  float getShuntOhms() const { return _shuntOhms; }
  float getMaxExpectedCurrentA() const { return _maxExpectedCurrentA; }

  // Non-blocking periodic update
  void update(float commandedRpm) {
    unsigned long now = millis();

    // 1. Fast loop: INA226 + MPU6050
    if (now - _lastFastSampleMs >= SENSOR_FAST_INTERVAL_MS) {
      _lastFastSampleMs = now;
      sampleINA226();
      sampleMPU6050();
    }

    // 2. Async DS18B20 loop (never blocks loop)
    updateDS18B20(now);

    // 3. Hall sensor RPM calculation
    updateHallRpm(now, commandedRpm);
  }

  const SensorTelemetry& getData() const { return _data; }

  // ISR static hook
  static void IRAM_ATTR handleHallInterrupt() {
    uint32_t nowUs = micros();
    uint32_t delta = nowUs - _isrLastPulseUs;
    if (delta >= HALL_DEBOUNCE_US) {
      _isrPulseIntervalUs = delta;
      _isrLastPulseUs = nowUs;
      _isrLastPulseMs = millis();
      _isrPulseCount++;
      _isrNewPulse = true;
    }
  }

private:
  OneWire _oneWire;
  DallasTemperature _ds18b20;
  Adafruit_MPU6050 _mpu;
  INA226 _ina226;

  SensorTelemetry _data;

  float _shuntOhms = DEFAULT_INA226_SHUNT_OHMS;
  float _maxExpectedCurrentA = DEFAULT_INA226_MAX_CURRENT_A;
  uint8_t _pulsesPerRev = DEFAULT_PULSES_PER_REV;

  unsigned long _lastFastSampleMs = 0;
  unsigned long _lastTempReqMs = 0;
  bool _tempConversionPending = false;
  uint8_t _inaErrorCount = 0;
  uint8_t _mpuErrorCount = 0;
  uint8_t _dsErrorCount = 0;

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
  static volatile uint32_t _isrLastPulseMs;
  static volatile uint32_t _isrPulseIntervalUs;
  static volatile uint32_t _isrPulseCount;
  static volatile bool _isrNewPulse;

  // Hall stuck check
  unsigned long _hallMissingStartMs = 0;

  bool i2cDevicePresent(uint8_t addr) {
    Wire.beginTransmission(addr);
    return (Wire.endTransmission() == 0);
  }

  bool initINA226() {
    if (!i2cDevicePresent(I2C_ADDR_INA226) || !_ina226.begin()) {
      _data.ina226Status = SENSOR_INIT_FAILED;
      return false;
    }
    // Rob Tillaart INA226 calibration API: setMaxCurrentShunt(maxCurrent, shunt)
    int err = _ina226.setMaxCurrentShunt(_maxExpectedCurrentA, _shuntOhms);
    if (err != 0) {
      _data.ina226Status = SENSOR_INVALID_DATA;
      return false;
    }
    _ina226.setAverage(INA226_16_SAMPLES);
    _ina226.setBusVoltageConversionTime(INA226_1100_us);
    _ina226.setShuntVoltageConversionTime(INA226_1100_us);
    _data.ina226Status = SENSOR_HEALTHY;
    _inaErrorCount = 0;
    return true;
  }

  bool initMPU6050() {
    if (!i2cDevicePresent(I2C_ADDR_MPU6050) || !_mpu.begin(I2C_ADDR_MPU6050, &Wire)) {
      _data.mpu6050Status = SENSOR_INIT_FAILED;
      return false;
    }
    _mpu.setAccelerometerRange(MPU6050_RANGE_4_G);
    _mpu.setGyroRange(MPU6050_RANGE_250_DEG);
    _mpu.setFilterBandwidth(MPU6050_BAND_44_HZ);
    _data.mpu6050Status = SENSOR_HEALTHY;
    _mpuErrorCount = 0;
    return true;
  }

  void initDS18B20() {
    _ds18b20.begin();
    _ds18b20.setResolution(12);
    _ds18b20.setWaitForConversion(false); // Non-blocking async mode
    if (_ds18b20.getDeviceCount() == 0) {
      _data.ds18b20Status = SENSOR_DISCONNECTED;
    } else {
      _data.ds18b20Status = SENSOR_HEALTHY;
      _ds18b20.requestTemperatures();
      _tempConversionPending = true;
      _lastTempReqMs = millis();
    }
  }

  void initHallSensor() {
    pinMode(PIN_HALL_SENSOR, INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(PIN_HALL_SENSOR), handleHallInterrupt, FALLING);
    _data.hallStatus = SENSOR_HEALTHY;
  }

  void sampleINA226() {
    if (!i2cDevicePresent(I2C_ADDR_INA226)) {
      _inaErrorCount++;
      if (_inaErrorCount >= 5) {
        _data.ina226Status = SENSOR_DISCONNECTED;
      }
      return;
    }
    if (_data.ina226Status == SENSOR_INIT_FAILED || _data.ina226Status == SENSOR_DISCONNECTED) {
      initINA226();
      if (_data.ina226Status != SENSOR_HEALTHY) return;
    }

    float v = _ina226.getBusVoltage();
    float c = _ina226.getCurrent();
    float p = _ina226.getPower();

    if (isnan(v) || isnan(c) || isnan(p) || v < -1.0f || v > 36.0f || fabs(c) > 30.0f) {
      _inaErrorCount++;
      if (_inaErrorCount >= 5) {
        _data.ina226Status = SENSOR_INVALID_DATA;
      }
      return;
    }

    _inaErrorCount = 0;
    _data.voltageV = v;
    _data.currentA = fabs(c);
    _data.powerW = fabs(p);
    _data.ina226Status = SENSOR_HEALTHY;
  }

  void sampleMPU6050() {
    if (!i2cDevicePresent(I2C_ADDR_MPU6050)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6050Status = SENSOR_DISCONNECTED;
      }
      return;
    }
    if (_data.mpu6050Status == SENSOR_INIT_FAILED || _data.mpu6050Status == SENSOR_DISCONNECTED) {
      initMPU6050();
      if (_data.mpu6050Status != SENSOR_HEALTHY) return;
    }

    sensors_event_t a, g, temp;
    if (!_mpu.getEvent(&a, &g, &temp)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6050Status = SENSOR_INVALID_DATA;
      }
      return;
    }

    float ax = a.acceleration.x;
    float ay = a.acceleration.y;
    float az = a.acceleration.z;

    if (isnan(ax) || isnan(ay) || isnan(az) ||
        (fabs(ax) < 0.0001f && fabs(ay) < 0.0001f && fabs(az) < 0.0001f)) {
      _mpuErrorCount++;
      if (_mpuErrorCount >= 5) {
        _data.mpu6050Status = SENSOR_INVALID_DATA;
      }
      return;
    }

    _mpuErrorCount = 0;
    _data.accelX = ax;
    _data.accelY = ay;
    _data.accelZ = az;
    _data.mpu6050Status = SENSOR_HEALTHY;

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

    _vibSqBuffer[_vibIdx] = dynMagSq;
    _vibIdx = (_vibIdx + 1) % VIB_WINDOW;
    if (_vibCount < VIB_WINDOW) _vibCount++;

    float sumSq = 0.0f;
    for (int i = 0; i < _vibCount; i++) {
      sumSq += _vibSqBuffer[i];
    }
    _data.vibrationRms = sqrtf(sumSq / max(1, _vibCount));
  }

  void updateDS18B20(unsigned long now) {
    if (_tempConversionPending) {
      // 12-bit DS18B20 conversion takes up to 750 ms
      if (now - _lastTempReqMs >= 780UL) {
        float t = _ds18b20.getTempCByIndex(0);
        if (t == DEVICE_DISCONNECTED_C || isnan(t)) {
          _dsErrorCount++;
          if (_dsErrorCount >= 3) {
            _data.ds18b20Status = SENSOR_DISCONNECTED;
          }
        } else if (t < -55.0f || t > 125.0f || fabs(t - 85.0f) < 0.001f) {
          // 85.0 C is power-on reset value indicating incomplete/failed read
          _dsErrorCount++;
          if (_dsErrorCount >= 3) {
            _data.ds18b20Status = SENSOR_INVALID_DATA;
          }
        } else {
          _dsErrorCount = 0;
          _data.temperatureC = t;
          _data.ds18b20Status = SENSOR_HEALTHY;
        }
        _tempConversionPending = false;
      }
    } else if (now - _lastTempReqMs >= TEMP_CONV_INTERVAL_MS) {
      if (_ds18b20.getDeviceCount() == 0) {
        _ds18b20.begin();
        _ds18b20.setWaitForConversion(false);
        if (_ds18b20.getDeviceCount() == 0) {
          _data.ds18b20Status = SENSOR_DISCONNECTED;
          _lastTempReqMs = now;
          return;
        }
      }
      _ds18b20.requestTemperatures();
      _tempConversionPending = true;
      _lastTempReqMs = now;
    }
  }

  void updateHallRpm(unsigned long now, float commandedRpm) {
    uint32_t intervalUs = 0;
    uint32_t lastPulseMs = 0;
    bool newPulse = false;

    noInterrupts();
    intervalUs = _isrPulseIntervalUs;
    lastPulseMs = _isrLastPulseMs;
    _data.pulseCount = _isrPulseCount;
    newPulse = _isrNewPulse;
    _isrNewPulse = false;
    interrupts();

    if (lastPulseMs == 0 || (now - lastPulseMs) > HALL_ZERO_RPM_TIMEOUT_MS) {
      _data.actualRpm = 0.0f;
      // Note: Do not mark Hall disconnected just because motor is stopped.
      // Only flag STALE if motor is actively commanded and drawing normal current for prolonged duration.
      if (commandedRpm > 25.0f && _data.currentA > 0.25f) {
        if (_hallMissingStartMs == 0) _hallMissingStartMs = now;
        if (now - _hallMissingStartMs > 3000UL) {
          _data.hallStatus = SENSOR_STALE;
        }
      } else {
        _hallMissingStartMs = 0;
        _data.hallStatus = SENSOR_HEALTHY;
      }
    } else if (newPulse && intervalUs > 0) {
      _hallMissingStartMs = 0;
      float instantRpm = (60000000.0f / ((float)intervalUs * (float)_pulsesPerRev));
      // Sanity cap against EMI spikes
      if (instantRpm >= 0.0f && instantRpm <= 600.0f) {
        // Light exponential smoothing for display stability
        if (_data.actualRpm < 1.0f) {
          _data.actualRpm = instantRpm;
        } else {
          _data.actualRpm = 0.65f * _data.actualRpm + 0.35f * instantRpm;
        }
        _data.hallStatus = SENSOR_HEALTHY;
      } else {
        _data.hallStatus = SENSOR_INVALID_DATA;
      }
    }
  }
};

volatile uint32_t SensorManager::_isrLastPulseUs = 0;
volatile uint32_t SensorManager::_isrLastPulseMs = 0;
volatile uint32_t SensorManager::_isrPulseIntervalUs = 0;
volatile uint32_t SensorManager::_isrPulseCount = 0;
volatile bool SensorManager::_isrNewPulse = false;

#endif // CONVEYORGUARD_SENSORS_H
