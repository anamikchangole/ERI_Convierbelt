#ifndef CONVEYORGUARD_MOTOR_PROTECTION_H
#define CONVEYORGUARD_MOTOR_PROTECTION_H

#include <Arduino.h>
#include "config.h"
#include "sensors.h"

enum SystemState {
  SYS_STOPPED = 0,
  SYS_READY,
  SYS_NORMAL_RUNNING,
  SYS_DEMO_ACTIVE,
  SYS_FAULT_LATCHED,
  SYS_RECOVERY_PENDING,
  SYS_COMMUNICATION_LOST
};

inline const char* systemStateStr(SystemState s) {
  switch (s) {
    case SYS_STOPPED:            return "STOPPED";
    case SYS_READY:              return "READY";
    case SYS_NORMAL_RUNNING:     return "NORMAL_RUNNING";
    case SYS_DEMO_ACTIVE:        return "DEMO_ACTIVE";
    case SYS_FAULT_LATCHED:      return "FAULT_LATCHED";
    case SYS_RECOVERY_PENDING:   return "RECOVERY_PENDING";
    case SYS_COMMUNICATION_LOST: return "COMMUNICATION_LOST";
    default:                     return "UNKNOWN";
  }
}

inline const char* motorStateStr(SystemState s, float commandedRpm) {
  if (s == SYS_FAULT_LATCHED || s == SYS_RECOVERY_PENDING || s == SYS_COMMUNICATION_LOST) {
    return "FAULT_LATCHED";
  }
  if ((s == SYS_NORMAL_RUNNING || s == SYS_DEMO_ACTIVE) && commandedRpm > 0.5f) {
    return "RUNNING";
  }
  return "STOPPED";
}

struct ProtectionThresholds {
  float maxRpm = DEFAULT_MAX_MOTOR_RPM;
  float minRpm = DEFAULT_MIN_MOTOR_RPM;
  float maxTempC = DEFAULT_MAX_TEMP_C;
  float maxVibrationRms = DEFAULT_MAX_VIBRATION_RMS;
  uint32_t stallTimeoutMs = DEFAULT_STALL_TIMEOUT_MS;
  uint32_t heartbeatTimeoutMs = HEARTBEAT_TIMEOUT_MS;
  bool buzzerActiveHigh = DEFAULT_BUZZER_ACTIVE_HIGH;
  float demoSpeedReductionFactor = DEFAULT_DEMO_SPEED_REDUCTION;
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

    _systemState = SYS_STOPPED;
    _hardwareArmed = false;
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _faultLatched = false;
    _genuineFaultActive = false;
    _commTimeoutActive = false;
    _demoActive = false;
    _demoStateStr = "IDLE";
    _activeScenario = "NONE";
    _activeSubtype = "NONE";
    _scenarioRunId = "";
    _faultReason = "NONE";
    _lastHeartbeatMs = millis();
    applyOutputs();
  }

  void recordHeartbeat() {
    _lastHeartbeatMs = millis();
    if (_commTimeoutActive && !_faultLatched) {
      _commTimeoutActive = false;
      if (_systemState == SYS_COMMUNICATION_LOST) {
        _systemState = _hardwareArmed ? SYS_READY : SYS_STOPPED;
      }
    }
  }

  void setHeartbeatMonitoringEnabled(bool enabled) {
    _heartbeatMonitoringEnabled = enabled;
    _lastHeartbeatMs = millis();
  }

  bool setArmed(bool armed, const SensorManager& sensors, String& rejectReason) {
    if (armed) {
      if (_faultLatched || _genuineFaultActive) {
        rejectReason = "FAULT_LATCHED: Clear fault before arming";
        return false;
      }
      if (!sensors.hasFreshHealthySensors()) {
        rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Fresh healthy dual-DS18B20, MPU6500 & Hall required";
        return false;
      }
      _hardwareArmed = true;
      if (_systemState == SYS_STOPPED) {
        _systemState = SYS_READY;
      }
    } else {
      _hardwareArmed = false;
      if (!_faultLatched) {
        stopMotor("DISARMED");
        _systemState = SYS_STOPPED;
      }
    }
    applyOutputs();
    return true;
  }

  bool startMotor(float targetRpm, const SensorManager& sensors, String& rejectReason) {
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED: Authorized RESET_FAULT required before START";
      return false;
    }
    if (_commTimeoutActive) {
      rejectReason = "COMM_TIMEOUT: Valid heartbeat required";
      return false;
    }
    if (_demoActive) {
      rejectReason = "DEMO_ACTIVE: Stop active demonstration first";
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Cannot start motor without fresh healthy sensors";
      return false;
    }
    if (targetRpm < _thresholds.minRpm || targetRpm > _thresholds.maxRpm) {
      rejectReason = "OUT_OF_RANGE: Target RPM outside configured safe envelope";
      return false;
    }

    _hardwareArmed = true;
    _commandedRpm = targetRpm;
    _pwmDutyPct = rpmToPwmPct(targetRpm);
    _systemState = SYS_NORMAL_RUNNING;
    _activeScenario = "NORMAL";
    _activeSubtype = "nominal_run";
    _stallStartMs = 0;
    _motorStartMs = millis();
    applyOutputs();
    return true;
  }

  bool setSpeed(float targetRpm, String& rejectReason) {
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED";
      return false;
    }
    if (_systemState != SYS_NORMAL_RUNNING && _systemState != SYS_DEMO_ACTIVE) {
      rejectReason = "MOTOR_NOT_RUNNING";
      return false;
    }
    if (targetRpm < _thresholds.minRpm || targetRpm > _thresholds.maxRpm) {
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
    _stallStartMs = 0;
    _demoActive = false;
    if (!_faultLatched) {
      _systemState = _hardwareArmed ? SYS_READY : SYS_STOPPED;
      _activeScenario = "NONE";
      _activeSubtype = "NONE";
      _demoStateStr = "IDLE";
    }
    (void)reason;
    applyOutputs();
  }

  // Non-blocking 4-second Hardware Demonstration start
  bool startDemo(
    const String& runId,
    const String& scenario,
    const String& subtype,
    float targetRpm,
    uint32_t durationMs,
    const SensorManager& sensors,
    String& rejectReason
  ) {
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED: Authorized recovery required before starting demo";
      return false;
    }
    if (_commTimeoutActive) {
      rejectReason = "COMM_TIMEOUT: Valid heartbeat required";
      return false;
    }
    if (!_hardwareArmed) {
      rejectReason = "HARDWARE_NOT_ARMED: Explicit ARM_HARDWARE required for HARDWARE_DEMO";
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Fresh healthy sensors required";
      return false;
    }
    if (_demoActive) {
      rejectReason = "DEMO_ALREADY_ACTIVE: Overlapping demonstrations rejected";
      return false;
    }
    if (runId.length() == 0 || runId == _lastDemoRunId) {
      rejectReason = "DUPLICATE_OR_INVALID_RUN_ID: Unique scenario_run_id required";
      return false;
    }
    if (targetRpm < _thresholds.minRpm || targetRpm > _thresholds.maxRpm) {
      rejectReason = "OUT_OF_RANGE: Target RPM outside configured safe envelope";
      return false;
    }

    _lastDemoRunId = runId;
    _scenarioRunId = runId;
    _activeScenario = scenario;
    _activeSubtype = subtype;
    _demoDurationMs = (durationMs >= 1000UL && durationMs <= 10000UL) ? durationMs : DEMO_DURATION_MS;
    _demoStartMs = millis();

    if (scenario == "NORMAL") {
      // Continuous safe authorized run (no 4s cutoff)
      _demoActive = false;
      _demoStateStr = "NORMAL_CONTINUOUS";
      _commandedRpm = targetRpm;
      _pwmDutyPct = rpmToPwmPct(targetRpm);
      _systemState = SYS_NORMAL_RUNNING;
      _motorStartMs = millis();
      _stallStartMs = 0;
      applyOutputs();
      return true;
    }

    // Abnormal bounded 4-second demonstration window
    _demoActive = true;
    _demoStateStr = "DEMO_ACTIVE";
    _systemState = SYS_DEMO_ACTIVE;
    _motorStartMs = millis();
    _stallStartMs = 0;

    if (scenario == "MECHANICAL_FAULT") {
      // Bounded safe configurable speed reduction for unloaded prototype
      float factor = constrain(_thresholds.demoSpeedReductionFactor, 0.30f, 0.90f);
      float reducedRpm = constrain(targetRpm * factor, _thresholds.minRpm, _thresholds.maxRpm);
      _commandedRpm = reducedRpm;
      _pwmDutyPct = rpmToPwmPct(reducedRpm);
    } else {
      // SENSOR_FAULT or CYBERATTACK demo keeps safe nominal motor run until 4s latch
      _commandedRpm = targetRpm;
      _pwmDutyPct = rpmToPwmPct(targetRpm);
    }

    applyOutputs();
    return true;
  }

  void stopDemo(const char* reason = "DEMO_STOPPED") {
    _demoActive = false;
    (void)reason;
    if (_faultLatched) {
      _demoStateStr = "STOPPED_PENDING_RESET";
      if (!_genuineFaultActive) {
        _systemState = SYS_RECOVERY_PENDING;
      }
      applyOutputs();
      return;
    }
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _stallStartMs = 0;
    _demoStateStr = "IDLE";
    _activeScenario = "NONE";
    _activeSubtype = "NONE";
    _systemState = _hardwareArmed ? SYS_READY : SYS_STOPPED;
    applyOutputs();
  }

  void latchFault(const String& reason, bool isGenuineHardwareFault = true) {
    _faultLatched = true;
    if (isGenuineHardwareFault) {
      _genuineFaultActive = true;
      _demoActive = false;
      _demoStateStr = "ABORTED_REAL_FAULT";
    } else {
      _demoStateStr = "FAULT_LATCHED";
    }
    _faultReason = reason;
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _stallStartMs = 0;
    _systemState = SYS_FAULT_LATCHED;
    applyOutputs();
  }

  // Authorized reset clears fault ONLY if genuine hardware sensors are healthy and fresh.
  bool resetFault(const SensorManager& sensors, String& rejectReason) {
    if (_demoActive) {
      rejectReason = "DEMO_STILL_ACTIVE: Stop active demonstration before RESET_FAULT";
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "GENUINE_FAULT_PRESENT: Sensors unhealthy or stale; cannot clear latch";
      return false;
    }
    const SensorTelemetry& s = sensors.getData();
    if ((!isnan(s.temperatureC) && s.temperatureC > _thresholds.maxTempC) ||
        s.vibrationRms > _thresholds.maxVibrationRms) {
      rejectReason = "GENUINE_UNSAFE_CONDITION: Physical temperature or vibration still above safe limit";
      return false;
    }

    _faultLatched = false;
    _genuineFaultActive = false;
    _commTimeoutActive = false;
    _faultReason = "NONE";
    _activeScenario = "NONE";
    _activeSubtype = "NONE";
    _demoStateStr = "IDLE";
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _stallStartMs = 0;
    _systemState = _hardwareArmed ? SYS_READY : SYS_STOPPED;
    _lastHeartbeatMs = millis();
    applyOutputs();
    return true;
  }

  void updateThresholds(const ProtectionThresholds& t) {
    _thresholds = t;
    applyOutputs();
  }

  const ProtectionThresholds& getThresholds() const { return _thresholds; }

  // Autonomous local protection + non-blocking 4-second demonstration timer
  void evaluateProtection(const SensorTelemetry& s) {
    unsigned long now = millis();
    bool isRunning = (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE);

    // 1. Communication heartbeat timeout check (real safety priority)
    if (_heartbeatMonitoringEnabled && isRunning) {
      if ((now - _lastHeartbeatMs) > _thresholds.heartbeatTimeoutMs) {
        _commTimeoutActive = true;
        latchFault("COMM_TIMEOUT_HEARTBEAT_LOST", true);
        _systemState = SYS_COMMUNICATION_LOST;
        applyOutputs();
        return;
      }
    }

    if (_faultLatched) {
      applyOutputs();
      return;
    }

    // 2. Real hardware sensor faults ALWAYS take priority over any demo
    if (isRunning) {
      if (s.mpu6500Status == SENSOR_DISCONNECTED || s.mpu6500Status == SENSOR_INIT_FAILED) {
        latchFault("GENUINE_SENSOR_FAILURE_MPU6500", true);
        return;
      }
      if (s.temp1Status == SENSOR_DISCONNECTED || s.temp1Status == SENSOR_INIT_FAILED ||
          s.temp1Status == SENSOR_INVALID_DATA) {
        latchFault("GENUINE_SENSOR_FAILURE_DS18B20_1", true);
        return;
      }
      if (s.temp2Status == SENSOR_DISCONNECTED || s.temp2Status == SENSOR_INIT_FAILED ||
          s.temp2Status == SENSOR_INVALID_DATA) {
        latchFault("GENUINE_SENSOR_FAILURE_DS18B20_2", true);
        return;
      }
      if (s.hallStatus == SENSOR_STALE || s.hallStatus == SENSOR_INVALID_DATA) {
        latchFault("GENUINE_SENSOR_FAILURE_A3144", true);
        return;
      }
    }

    // 3. Real physical overtemperature check
    if (s.ds18b20Status == SENSOR_HEALTHY && !isnan(s.temperatureC) &&
        s.temperatureC > _thresholds.maxTempC) {
      latchFault("GENUINE_OVERTEMPERATURE_PROTECTION", true);
      return;
    }

    // 4. Real physical excessive vibration check
    if (s.mpu6500Status == SENSOR_HEALTHY && s.vibrationRms > _thresholds.maxVibrationRms) {
      latchFault("GENUINE_EXCESSIVE_VIBRATION", true);
      return;
    }

    // 5. Real physical stall check
    if (isRunning && _commandedRpm > 25.0f && (now - _motorStartMs > 1500UL)) {
      if (s.actualRpm < 5.0f) {
        if (_stallStartMs == 0) _stallStartMs = now;
        if (now - _stallStartMs >= _thresholds.stallTimeoutMs) {
          latchFault("GENUINE_MOTOR_STALL_PROTECTION", true);
          return;
        }
      } else {
        _stallStartMs = 0;
      }
    }

    // 6. Non-blocking 4-second local millis() demonstration timer
    if (_demoActive && _systemState == SYS_DEMO_ACTIVE) {
      unsigned long elapsed = now - _demoStartMs;
      if (elapsed >= _demoDurationMs) {
        _demoActive = false;
        String reason = "DEMO_" + _activeScenario + "_4S_LATCH";
        latchFault(reason, false);
        return;
      }
    }

    applyOutputs();
  }

  SystemState getSystemState() const { return _systemState; }
  bool isHardwareArmed() const { return _hardwareArmed; }
  bool isDemoActive() const { return _demoActive; }
  bool isGenuineFaultActive() const { return _genuineFaultActive; }
  float getCommandedRpm() const { return _commandedRpm; }
  int getPwmDutyPct() const { return _pwmDutyPct; }
  bool isFaultLatched() const { return _faultLatched; }
  const String& getFaultReason() const { return _faultReason; }
  const String& getActiveScenario() const { return _activeScenario; }
  const String& getActiveSubtype() const { return _activeSubtype; }
  const String& getScenarioRunId() const { return _scenarioRunId; }
  const String& getDemoStateStr() const { return _demoStateStr; }
  const IndicatorStates& getIndicators() const { return _indicators; }
  uint32_t getHeartbeatAgeMs() const { return millis() - _lastHeartbeatMs; }

  uint32_t getScenarioElapsedMs() const {
    if (!_demoActive) return _faultLatched && _scenarioRunId.length() > 0 ? _demoDurationMs : 0;
    unsigned long elapsed = millis() - _demoStartMs;
    return (uint32_t)min(elapsed, (unsigned long)_demoDurationMs);
  }

  uint32_t getScenarioRemainingMs() const {
    if (!_demoActive) return 0;
    unsigned long elapsed = millis() - _demoStartMs;
    if (elapsed >= _demoDurationMs) return 0;
    return (uint32_t)(_demoDurationMs - elapsed);
  }

private:
  SystemState _systemState = SYS_STOPPED;
  bool _hardwareArmed = false;
  float _commandedRpm = 0.0f;
  int _pwmDutyPct = 0;
  bool _faultLatched = false;
  bool _genuineFaultActive = false;
  bool _commTimeoutActive = false;
  bool _heartbeatMonitoringEnabled = false;
  bool _demoActive = false;
  String _faultReason = "NONE";
  String _activeScenario = "NONE";
  String _activeSubtype = "NONE";
  String _scenarioRunId = "";
  String _lastDemoRunId = "";
  String _demoStateStr = "IDLE";

  ProtectionThresholds _thresholds;
  IndicatorStates _indicators;

  unsigned long _lastHeartbeatMs = 0;
  unsigned long _motorStartMs = 0;
  unsigned long _stallStartMs = 0;
  unsigned long _demoStartMs = 0;
  uint32_t _demoDurationMs = DEMO_DURATION_MS;

  int rpmToPwmPct(float rpm) const {
    float pct = (rpm / _thresholds.maxRpm) * 100.0f;
    return constrain((int)roundf(pct), 0, 100);
  }

  void writeMotorPwm(int dutyPct) {
    bool allowDrive = (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE) &&
                      !_faultLatched && !_genuineFaultActive && !_commTimeoutActive;
    if (dutyPct <= 0 || !allowDrive) {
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

  void applyOutputs() {
    if (_faultLatched || _commTimeoutActive || _systemState == SYS_RECOVERY_PENDING) {
      _indicators.greenRun = false;
      _indicators.redStop = true;
      _indicators.yellowAlert = true;
      _indicators.buzzerOn = true;
      writeMotorPwm(0);
    } else if ((_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE) && _commandedRpm > 0.5f) {
      _indicators.greenRun = true;
      _indicators.redStop = false;
      _indicators.yellowAlert = (_systemState == SYS_DEMO_ACTIVE);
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

    bool buzzerPinLevel = _thresholds.buzzerActiveHigh ? _indicators.buzzerOn : !_indicators.buzzerOn;
    digitalWrite(PIN_BUZZER_CTRL, buzzerPinLevel ? HIGH : LOW);
  }
};

#endif // CONVEYORGUARD_MOTOR_PROTECTION_H
