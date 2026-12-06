#ifndef CONVEYORGUARD_MOTOR_PROTECTION_H
#define CONVEYORGUARD_MOTOR_PROTECTION_H

#include <Arduino.h>
#include "config.h"
#include "sensors.h"

enum MotorState {
  MOTOR_STOPPED = 0,
  MOTOR_RUNNING,
  MOTOR_FAULT_LATCHED
};

inline const char* motorStateStr(MotorState s) {
  switch (s) {
    case MOTOR_STOPPED:       return "STOPPED";
    case MOTOR_RUNNING:       return "RUNNING";
    case MOTOR_FAULT_LATCHED: return "FAULT_LATCHED";
    default:                  return "UNKNOWN";
  }
}

struct ProtectionThresholds {
  float maxRpm = DEFAULT_MAX_MOTOR_RPM;
  float maxCurrentA = DEFAULT_MAX_CURRENT_A;
  float maxVoltageV = DEFAULT_MAX_VOLTAGE_V;
  float minVoltageV = DEFAULT_MIN_VOLTAGE_V;
  float maxTempC = DEFAULT_MAX_TEMP_C;
  float maxVibrationRms = DEFAULT_MAX_VIBRATION_RMS;
  uint32_t stallTimeoutMs = DEFAULT_STALL_TIMEOUT_MS;
  uint32_t heartbeatTimeoutMs = HEARTBEAT_TIMEOUT_MS;
};

struct IndicatorStates {
  bool greenRun = false;
  bool redStop = true;
  bool yellowAlert = false;
  bool buzzerOn = false;
};

class MotorProtectionController {
public:
  void begin() {
    pinMode(PIN_BTS_R_EN, OUTPUT);
    pinMode(PIN_BTS_L_EN, OUTPUT);
    digitalWrite(PIN_BTS_R_EN, LOW);
    digitalWrite(PIN_BTS_L_EN, LOW);

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcAttach(PIN_BTS_RPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    ledcAttach(PIN_BTS_LPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    ledcWrite(PIN_BTS_RPWM, 0);
    ledcWrite(PIN_BTS_LPWM, 0);
#else
    ledcSetup(PWM_CH_RPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    ledcSetup(PWM_CH_LPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    ledcAttachPin(PIN_BTS_RPWM, PWM_CH_RPWM);
    ledcAttachPin(PIN_BTS_LPWM, PWM_CH_LPWM);
    ledcWrite(PWM_CH_RPWM, 0);
    ledcWrite(PWM_CH_LPWM, 0);
#endif

    pinMode(PIN_LED_GREEN_RUN, OUTPUT);
    pinMode(PIN_LED_RED_STOP, OUTPUT);
    pinMode(PIN_LED_YELLOW_ALERT, OUTPUT);
    pinMode(PIN_BUZZER_CTRL, OUTPUT);

    // Safe startup state: motor disabled, Red STOP LED ON
    _motorState = MOTOR_STOPPED;
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _faultLatched = false;
    _faultReason = "NONE";
    _lastHeartbeatMs = millis();
    applyOutputs();
  }

  // Must be called when valid communication/heartbeat is received from host
  void recordHeartbeat() {
    _lastHeartbeatMs = millis();
    if (_commTimeoutActive && !_faultLatched) {
      _commTimeoutActive = false;
    }
  }

  void setHeartbeatMonitoringEnabled(bool enabled) {
    _heartbeatMonitoringEnabled = enabled;
    _lastHeartbeatMs = millis();
  }

  bool startMotor(float targetRpm, String& rejectReason) {
    if (_faultLatched) {
      rejectReason = "FAULT_LATCHED: Authorized RESET required before START";
      return false;
    }
    if (_commTimeoutActive) {
      rejectReason = "COMM_TIMEOUT: Communication heartbeat missing";
      return false;
    }
    if (targetRpm <= 0.0f || targetRpm > _thresholds.maxRpm) {
      rejectReason = "OUT_OF_RANGE: Target RPM exceeds safe limits";
      return false;
    }

    _commandedRpm = targetRpm;
    _pwmDutyPct = rpmToPwmPct(targetRpm);
    _motorState = MOTOR_RUNNING;
    _stallStartMs = 0;
    _overcurrentStartMs = 0;
    _motorStartMs = millis();
    applyOutputs();
    return true;
  }

  bool setSpeed(float targetRpm, String& rejectReason) {
    if (_faultLatched) {
      rejectReason = "FAULT_LATCHED";
      return false;
    }
    if (_motorState != MOTOR_RUNNING) {
      rejectReason = "MOTOR_NOT_RUNNING";
      return false;
    }
    if (targetRpm <= 0.0f || targetRpm > _thresholds.maxRpm) {
      rejectReason = "OUT_OF_RANGE";
      return false;
    }
    _commandedRpm = targetRpm;
    _pwmDutyPct = rpmToPwmPct(targetRpm);
    applyOutputs();
    return true;
  }

  void stopMotor(const char* reason = "OPERATOR_STOP") {
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    if (!_faultLatched) {
      _motorState = MOTOR_STOPPED;
    }
    _stallStartMs = 0;
    _overcurrentStartMs = 0;
    (void)reason;
    applyOutputs();
  }

  void latchFault(const String& reason) {
    _faultLatched = true;
    _faultReason = reason;
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _motorState = MOTOR_FAULT_LATCHED;
    applyOutputs();
  }

  // Authorized reset clears latched fault ONLY; motor remains stopped until separate START command.
  bool resetFault(const SensorTelemetry& sensors, String& rejectReason) {
    // Check if critical hardware sensors are completely failed at startup/reset
    if (sensors.ina226Status == SENSOR_INIT_FAILED &&
        sensors.mpu6050Status == SENSOR_INIT_FAILED) {
      rejectReason = "CRITICAL_SENSORS_UNAVAILABLE";
      return false;
    }
    _faultLatched = false;
    _commTimeoutActive = false;
    _faultReason = "NONE";
    _motorState = MOTOR_STOPPED;
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _lastHeartbeatMs = millis();
    applyOutputs();
    return true;
  }

  void updateThresholds(const ProtectionThresholds& t) {
    _thresholds = t;
  }

  const ProtectionThresholds& getThresholds() const { return _thresholds; }

  // Autonomous local protection loop - independent of backend/ML/frontend
  void evaluateProtection(const SensorTelemetry& s) {
    unsigned long now = millis();

    // 1. Communication heartbeat timeout check (when running or monitoring active)
    if (_heartbeatMonitoringEnabled && _motorState == MOTOR_RUNNING) {
      if ((now - _lastHeartbeatMs) > _thresholds.heartbeatTimeoutMs) {
        _commTimeoutActive = true;
        latchFault("COMM_TIMEOUT_HEARTBEAT_LOST");
        return;
      }
    }

    if (_faultLatched) {
      applyOutputs();
      return;
    }

    // 2. Startup / critical sensor health check when motor is running
    if (_motorState == MOTOR_RUNNING) {
      if (s.ina226Status == SENSOR_DISCONNECTED || s.ina226Status == SENSOR_INIT_FAILED) {
        latchFault("SENSOR_FAILURE_INA226");
        return;
      }
      if (s.ds18b20Status == SENSOR_DISCONNECTED || s.ds18b20Status == SENSOR_INIT_FAILED) {
        latchFault("SENSOR_FAILURE_DS18B20");
        return;
      }
    }

    // 3. Overcurrent check (with transient inrush debounce)
    if (s.ina226Status == SENSOR_HEALTHY) {
      if (s.currentA > _thresholds.maxCurrentA) {
        if (_overcurrentStartMs == 0) _overcurrentStartMs = now;
        if (now - _overcurrentStartMs >= DEFAULT_OVERCURRENT_HOLD_MS) {
          latchFault("LOCAL_OVERCURRENT_PROTECTION");
          return;
        }
      } else {
        _overcurrentStartMs = 0;
      }

      if (s.voltageV > _thresholds.maxVoltageV) {
        latchFault("LOCAL_OVERVOLTAGE_PROTECTION");
        return;
      }
      if (_motorState == MOTOR_RUNNING && (now - _motorStartMs > 1000UL) && s.voltageV < _thresholds.minVoltageV) {
        latchFault("LOCAL_UNDERVOLTAGE_PROTECTION");
        return;
      }
    }

    // 4. Overtemperature check
    if (s.ds18b20Status == SENSOR_HEALTHY && s.temperatureC > _thresholds.maxTempC) {
      latchFault("LOCAL_OVERTEMPERATURE_PROTECTION");
      return;
    }

    // 5. Severe vibration check
    if (s.mpu6050Status == SENSOR_HEALTHY && s.vibrationRms > _thresholds.maxVibrationRms) {
      latchFault("LOCAL_EXCESSIVE_VIBRATION");
      return;
    }

    // 6. Stall check (commanded > 25 RPM, actual < 5 RPM beyond grace window)
    if (_motorState == MOTOR_RUNNING && _commandedRpm > 25.0f && (now - _motorStartMs > 1500UL)) {
      if (s.actualRpm < 5.0f) {
        if (_stallStartMs == 0) _stallStartMs = now;
        if (now - _stallStartMs >= _thresholds.stallTimeoutMs) {
          latchFault("LOCAL_MOTOR_STALL_PROTECTION");
          return;
        }
      } else {
        _stallStartMs = 0;
      }
    }

    applyOutputs();
  }

  MotorState getMotorState() const { return _motorState; }
  float getCommandedRpm() const { return _commandedRpm; }
  int getPwmDutyPct() const { return _pwmDutyPct; }
  bool isFaultLatched() const { return _faultLatched; }
  const String& getFaultReason() const { return _faultReason; }
  const IndicatorStates& getIndicators() const { return _indicators; }
  uint32_t getHeartbeatAgeMs() const { return millis() - _lastHeartbeatMs; }

private:
  MotorState _motorState = MOTOR_STOPPED;
  float _commandedRpm = 0.0f;
  int _pwmDutyPct = 0;
  bool _faultLatched = false;
  bool _commTimeoutActive = false;
  bool _heartbeatMonitoringEnabled = false;
  String _faultReason = "NONE";

  ProtectionThresholds _thresholds;
  IndicatorStates _indicators;

  unsigned long _lastHeartbeatMs = 0;
  unsigned long _motorStartMs = 0;
  unsigned long _stallStartMs = 0;
  unsigned long _overcurrentStartMs = 0;

  int rpmToPwmPct(float rpm) const {
    float pct = (rpm / _thresholds.maxRpm) * 100.0f;
    return constrain((int)roundf(pct), 0, 100);
  }

  void writeMotorPwm(int dutyPct) {
    if (dutyPct <= 0 || _motorState != MOTOR_RUNNING || _faultLatched) {
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
      ledcWrite(PIN_BTS_RPWM, 0);
      ledcWrite(PIN_BTS_LPWM, 0);
#else
      ledcWrite(PWM_CH_RPWM, 0);
      ledcWrite(PWM_CH_LPWM, 0);
#endif
      return;
    }

    int pwmVal = map(constrain(dutyPct, 0, 100), 0, 100, 0, 255);
    digitalWrite(PIN_BTS_R_EN, HIGH);
    digitalWrite(PIN_BTS_L_EN, HIGH);
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcWrite(PIN_BTS_RPWM, pwmVal);
    ledcWrite(PIN_BTS_LPWM, 0);
#else
    ledcWrite(PWM_CH_RPWM, pwmVal);
    ledcWrite(PWM_CH_LPWM, 0);
#endif
  }

  // Enforces Section 11 LED and Buzzer Logic Table:
  // Normal running:   Green=ON,  Red=OFF, Yellow=OFF, Buzzer=OFF
  // Normal stopped:   Green=OFF, Red=ON,  Yellow=OFF, Buzzer=OFF
  // Any fault/comm:   Green=OFF, Red=ON,  Yellow=ON,  Buzzer=ON
  void applyOutputs() {
    if (_faultLatched || _commTimeoutActive) {
      _indicators.greenRun = false;
      _indicators.redStop = true;
      _indicators.yellowAlert = true;
      _indicators.buzzerOn = true;
      writeMotorPwm(0);
    } else if (_motorState == MOTOR_RUNNING) {
      _indicators.greenRun = true;
      _indicators.redStop = false;
      _indicators.yellowAlert = false;
      _indicators.buzzerOn = false;
      writeMotorPwm(_pwmDutyPct);
    } else {
      _indicators.greenRun = false;
      _indicators.redStop = true;
      _indicators.yellowAlert = false;
      _indicators.buzzerOn = false;
      writeMotorPwm(0);
    }

    digitalWrite(PIN_LED_GREEN_RUN, _indicators.greenRun ? HIGH : LOW);
    digitalWrite(PIN_LED_RED_STOP, _indicators.redStop ? HIGH : LOW);
    digitalWrite(PIN_LED_YELLOW_ALERT, _indicators.yellowAlert ? HIGH : LOW);
    digitalWrite(PIN_BUZZER_CTRL, _indicators.buzzerOn ? HIGH : LOW);
  }
};

#endif // CONVEYORGUARD_MOTOR_PROTECTION_H
