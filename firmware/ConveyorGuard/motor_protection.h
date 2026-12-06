#ifndef CONVEYORGUARD_MOTOR_PROTECTION_H
#define CONVEYORGUARD_MOTOR_PROTECTION_H

#include <Arduino.h>
#include "config.h"
#include "sensors.h"
#include "incident_recorder.h"

enum OperatingMode {
  OP_MODE_STANDALONE = 0,
  OP_MODE_WEBSITE_CONTROLLED = 1
};

inline const char* operatingModeStr(OperatingMode m) {
  return (m == OP_MODE_STANDALONE) ? "STANDALONE" : "WEBSITE_CONTROLLED";
}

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
  float standaloneTargetRpm = DEFAULT_STANDALONE_TARGET_RPM;
  float maxTempC = DEFAULT_MAX_TEMP_C;
  float maxVibrationRms = DEFAULT_MAX_VIBRATION_RMS;
  uint32_t stallTimeoutMs = DEFAULT_STALL_TIMEOUT_MS;
  uint32_t heartbeatTimeoutMs = HEARTBEAT_TIMEOUT_MS;
  bool buzzerActiveHigh = DEFAULT_BUZZER_ACTIVE_HIGH;
  float demoSpeedReductionFactor = DEFAULT_DEMO_SPEED_REDUCTION;
  int minStartDutyPct = DEFAULT_MIN_START_DUTY_PCT;
  uint32_t kickstartDurationMs = DEFAULT_KICKSTART_DURATION_MS;
  int minRunningDutyPct = DEFAULT_MIN_RUNNING_DUTY_PCT;
  int maxRunningDutyPct = DEFAULT_MAX_RUNNING_DUTY_PCT;
};

struct IndicatorStates {
  bool greenRun = false;
  bool redStop = true;
  bool yellowAlert = false;
  bool buzzerOn = false;
};

enum DriveOutputMode {
  DRIVE_STOPPED = 0,
  DRIVE_PWM = 1,
  DRIVE_DIGITAL_FULL = 2
};

inline const char* driveOutputModeStr(DriveOutputMode d) {
  switch (d) {
    case DRIVE_PWM:          return "PWM";
    case DRIVE_DIGITAL_FULL: return "DIGITAL_FULL";
    default:                 return "STOPPED";
  }
}

class MotorProtectionController {
public:
  bool attachRpwmLedc() {
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    bool rPwmOk = ledcAttach(PIN_BTS_RPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    bool rZeroOk = rPwmOk ? ledcWrite(PIN_BTS_RPWM, 0) : false;
    _ledcReadDutyRaw = rZeroOk ? ledcRead(PIN_BTS_RPWM) : 0;
    // ESP32 Arduino Core 3.x ledcReadFreq() returns 0 whenever duty==0
    _ledcActualFreqHz = (_ledcReadDutyRaw > 0) ? ledcReadFreq(PIN_BTS_RPWM) : ((rPwmOk && rZeroOk) ? PWM_FREQ_HZ : 0);
    _rpwmAttachedLedc = (rPwmOk && rZeroOk);
    return _rpwmAttachedLedc;
#else
    ledcSetup(PWM_CH_RPWM, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    ledcAttachPin(PIN_BTS_RPWM, PWM_CH_RPWM);
    ledcWrite(PWM_CH_RPWM, 0);
    _ledcActualFreqHz = PWM_FREQ_HZ;
    _ledcReadDutyRaw = 0;
    _rpwmAttachedLedc = true;
    return true;
#endif
  }

  void begin() {
    pinMode(PIN_BTS_R_EN, OUTPUT);
    pinMode(PIN_BTS_L_EN, OUTPUT);
    digitalWrite(PIN_BTS_R_EN, LOW);
    digitalWrite(PIN_BTS_L_EN, LOW);

    // Hold LPWM solid LOW digital GPIO (matching proven unidirectional test)
    pinMode(PIN_BTS_LPWM, OUTPUT);
    digitalWrite(PIN_BTS_LPWM, LOW);

    _pwmInitialized = attachRpwmLedc();


    pinMode(PIN_LED_GREEN_RUN, OUTPUT);
    pinMode(PIN_LED_RED_STOP, OUTPUT);
    pinMode(PIN_LED_YELLOW_ALERT, OUTPUT);
    pinMode(PIN_BUZZER_CTRL, OUTPUT);

    _operatingMode = DEFAULT_STANDALONE_MODE ? OP_MODE_STANDALONE : OP_MODE_WEBSITE_CONTROLLED;
    _systemState = _pwmInitialized ? SYS_STOPPED : SYS_FAULT_LATCHED;
    _driveMode = DRIVE_STOPPED;
    _lpwmState = false;
    _hardwareArmed = false;
    _standaloneEnabled = false;
    _heartbeatMonitoringEnabled = false;
    _diagActive = false;
    _diagMode = DRIVE_STOPPED;
    _diagStartMs = 0;
    _diagDurationMs = OUTPUT_DIAG_DEFAULT_MS;
    _runStartHallPulses = 0;
    _lastRunHallDelta = 0;
    _lastRunMaxRpm = 0.0f;
    _lastRunPeakVib = 0.0f;
    _runHallVerified = false;
    _lastDiagConclusion = "NONE";
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _appliedPwmDutyPct = 0;
    _rEnState = false;
    _lEnState = false;
    _motorStartRequested = false;
    _motorStartAccepted = false;
    _heartbeatEstablished = false;
    _kickstartActive = false;
    _faultLatched = !_pwmInitialized;
    _genuineFaultActive = !_pwmInitialized;
    _faultIncidentRecordedForLatch = false;
    _hasSensorSnapshot = false;
    _stoppedConfigFaultLogged = false;
    _stoppedMpuFaultLogged = false;
    _stoppedT1FaultLogged = false;
    _stoppedT2FaultLogged = false;
    _stoppedHallFaultLogged = false;
    _stoppedSensorFaultStartMs = 0;
    _commTimeoutActive = false;
    _demoActive = false;
    _demoStateStr = "IDLE";
    _activeScenario = "NONE";
    _activeSubtype = "NONE";
    _scenarioRunId = "";
    _faultReason = _pwmInitialized ? "NONE" : "PWM_INIT_FAILED";
    _motorShutdownReason = _pwmInitialized ? "INITIAL_BOOT_SAFE_STOP" : "PWM_INIT_FAILED";
    _lastHeartbeatMs = millis();
    applyOutputs();
  }

  void recordHeartbeat() {
    _lastHeartbeatMs = millis();
    _heartbeatEstablished = true;
    // Only enforce remote heartbeat watchdog timeout when WEBSITE_CONTROLLED mode is active
    _heartbeatMonitoringEnabled = (_operatingMode == OP_MODE_WEBSITE_CONTROLLED);
    if (_commTimeoutActive && !_faultLatched) {
      _commTimeoutActive = false;
      if (_systemState == SYS_COMMUNICATION_LOST) {
        _systemState = (_operatingMode == OP_MODE_WEBSITE_CONTROLLED && _hardwareArmed) ? SYS_READY : SYS_STOPPED;
      }
    }
  }

  void setHeartbeatMonitoringEnabled(bool enabled) {
    _heartbeatMonitoringEnabled = enabled && (_operatingMode == OP_MODE_WEBSITE_CONTROLLED);
    _lastHeartbeatMs = millis();
  }

  bool isHeartbeatFresh() const {
    return _heartbeatEstablished && ((millis() - _lastHeartbeatMs) <= _thresholds.heartbeatTimeoutMs);
  }

  bool setOperatingMode(const String& modeStr, String& rejectReason) {
    if (modeStr != "STANDALONE" && modeStr != "WEBSITE_CONTROLLED") {
      rejectReason = "INVALID_OPERATING_MODE: Expected STANDALONE or WEBSITE_CONTROLLED";
      return false;
    }
    if (_demoActive || _diagActive) {
      rejectReason = "RUN_ACTIVE: Stop active demonstration or output diagnostic before switching operating mode";
      return false;
    }
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED: Clear active fault latch before switching operating mode";
      return false;
    }

    OperatingMode nextMode = (modeStr == "STANDALONE") ? OP_MODE_STANDALONE : OP_MODE_WEBSITE_CONTROLLED;
    // Safe stop on every operating mode transition; never energize motor automatically
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _kickstartActive = false;
    _stallStartMs = 0;
    _standaloneEnabled = false;
    _hardwareArmed = false;
    _operatingMode = nextMode;
    _systemState = SYS_STOPPED;
    _activeScenario = "NONE";
    _activeSubtype = "NONE";
    _demoStateStr = "IDLE";
    _commTimeoutActive = false;
    _motorShutdownReason = (nextMode == OP_MODE_STANDALONE)
      ? "SWITCHED_TO_STANDALONE_STOPPED"
      : "SWITCHED_TO_WEBSITE_CONTROLLED_STOPPED";

    if (nextMode == OP_MODE_STANDALONE) {
      _heartbeatMonitoringEnabled = false;
    } else {
      _lastHeartbeatMs = millis();
      _heartbeatEstablished = true;
      _heartbeatMonitoringEnabled = true;
    }
    applyOutputs();
    return true;
  }

  bool setArmed(bool armed, const SensorManager& sensors, String& rejectReason) {
    if (armed) {
      if (_operatingMode != OP_MODE_WEBSITE_CONTROLLED) {
        rejectReason = "STANDALONE_MODE_ACTIVE: Switch to WEBSITE_CONTROLLED mode before arming for remote control";
        return false;
      }
      if (!_pwmInitialized) {
        rejectReason = "PWM_INIT_FAILED: LEDC channel attach failed";
        return false;
      }
      if (_faultLatched || _genuineFaultActive) {
        rejectReason = "FAULT_LATCHED: Clear fault before arming";
        return false;
      }
      if (!isHeartbeatFresh()) {
        rejectReason = "HEARTBEAT_REQUIRED: Valid authenticated heartbeat required before arming";
        return false;
      }
      if (!sensors.hasFreshHealthySensors()) {
        rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Fresh healthy dual-DS18B20, MPU6500 (calibrated 0x1C) & Hall required";
        return false;
      }
      if (sensors.getData().vibrationRms > _thresholds.maxVibrationRms) {
        rejectReason = "STARTUP_BLOCKED_UNSAFE_VIBRATION: Physical vibration exceeds safe threshold";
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
    _motorStartRequested = true;
    _motorStartAccepted = false;

    if (!_pwmInitialized) {
      rejectReason = "PWM_INIT_FAILED: LEDC motor driver not initialized";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED: Authorized RESET_FAULT required before START";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (_operatingMode == OP_MODE_WEBSITE_CONTROLLED) {
      if (!_hardwareArmed) {
        rejectReason = "HARDWARE_NOT_ARMED: Explicit ARM_HARDWARE required before START_MOTOR";
        _motorShutdownReason = rejectReason;
        return false;
      }
      if (_commTimeoutActive || !isHeartbeatFresh()) {
        rejectReason = "HEARTBEAT_REQUIRED: Valid fresh authenticated heartbeat required before START";
        _motorShutdownReason = rejectReason;
        return false;
      }
    }
    if (_demoActive || _diagActive) {
      rejectReason = "RUN_ACTIVE: Stop active demonstration or diagnostic first";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Cannot start motor without calibrated fresh healthy sensors";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (sensors.getData().vibrationRms > _thresholds.maxVibrationRms) {
      rejectReason = "STARTUP_BLOCKED_UNSAFE_VIBRATION: Physical vibration exceeds safe threshold";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (targetRpm < _thresholds.minRpm || targetRpm > _thresholds.maxRpm) {
      rejectReason = "OUT_OF_RANGE: Target RPM outside configured safe envelope";
      _motorShutdownReason = rejectReason;
      return false;
    }

    if (_operatingMode == OP_MODE_STANDALONE) {
      _standaloneEnabled = true;
    }
    _motorStartAccepted = true;
    _motorShutdownReason = "NONE";
    _driveMode = DRIVE_PWM;
    _commandedRpm = targetRpm;
    _pwmDutyPct = rpmToPwmPct(targetRpm);
    _kickstartActive = (sensors.getData().actualRpm < 2.0f) && (_thresholds.kickstartDurationMs > 0);
    _systemState = SYS_NORMAL_RUNNING;
    _activeScenario = "NORMAL";
    _activeSubtype = (_operatingMode == OP_MODE_STANDALONE) ? "standalone_run" : "nominal_run";
    _stallStartMs = 0;
    _vibFaultStartMs = 0;
    _motorStartMs = millis();
    beginRunDiagnostics(sensors);
    applyOutputs();
    emitStartupDiagnostic("START_MOTOR", sensors);
    return true;
  }

  // Explicit bounded output diagnostic (compares pure digital HIGH vs 1 kHz PWM)
  bool startOutputDiagnostic(
    const String& modeStr,
    uint32_t durationMs,
    const SensorManager& sensors,
    String& rejectReason
  ) {
    if (modeStr != "DIGITAL_FULL" && modeStr != "PWM") {
      rejectReason = "INVALID_DIAGNOSTIC_MODE: Expected DIGITAL_FULL or PWM";
      return false;
    }
    uint32_t boundedDuration = (durationMs == 0) ? OUTPUT_DIAG_DEFAULT_MS : durationMs;
    if (boundedDuration < 500UL || boundedDuration > OUTPUT_DIAG_MAX_MS) {
      rejectReason = "INVALID_DIAGNOSTIC_DURATION: Duration must be between 500 and 3000 ms";
      return false;
    }
    if (!_pwmInitialized) {
      rejectReason = "PWM_INIT_FAILED: LEDC motor driver not initialized";
      return false;
    }
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED: Authorized RESET_FAULT required before diagnostic";
      return false;
    }
    if (_operatingMode == OP_MODE_WEBSITE_CONTROLLED) {
      if (!_hardwareArmed) {
        rejectReason = "HARDWARE_NOT_ARMED: Explicit ARM_HARDWARE required before diagnostic";
        return false;
      }
      if (_commTimeoutActive || !isHeartbeatFresh()) {
        rejectReason = "HEARTBEAT_REQUIRED: Valid fresh authenticated heartbeat required";
        return false;
      }
    }
    if (_demoActive || _diagActive || isMotorRunning()) {
      rejectReason = "MOTOR_BUSY: Stop active motor run or demo before output diagnostic";
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Fresh calibrated healthy sensors required";
      return false;
    }
    if (sensors.getData().vibrationRms > _thresholds.maxVibrationRms) {
      rejectReason = "STARTUP_BLOCKED_UNSAFE_VIBRATION: Physical vibration exceeds safe threshold";
      return false;
    }

    _motorStartRequested = true;
    _motorStartAccepted = true;
    _motorShutdownReason = "NONE";
    if (_operatingMode == OP_MODE_STANDALONE) {
      _standaloneEnabled = true;
    }
    _diagActive = true;
    _diagMode = (modeStr == "DIGITAL_FULL") ? DRIVE_DIGITAL_FULL : DRIVE_PWM;
    _driveMode = _diagMode;
    _diagDurationMs = boundedDuration;
    _diagStartMs = millis();

    float targetRpm = constrain(_thresholds.standaloneTargetRpm, _thresholds.minRpm, _thresholds.maxRpm);
    _commandedRpm = targetRpm;
    _pwmDutyPct = (_diagMode == DRIVE_DIGITAL_FULL) ? 100 : rpmToPwmPct(targetRpm);
    _kickstartActive = (_diagMode == DRIVE_PWM) && (_thresholds.kickstartDurationMs > 0);
    _systemState = SYS_NORMAL_RUNNING;
    _activeScenario = "OUTPUT_DIAGNOSTIC";
    _activeSubtype = modeStr;
    _stallStartMs = 0;
    _vibFaultStartMs = 0;
    _motorStartMs = _diagStartMs;
    beginRunDiagnostics(sensors);
    applyOutputs();
    emitStartupDiagnostic("OUTPUT_DIAGNOSTIC", sensors);
    return true;
  }

  bool setSpeed(float targetRpm, String& rejectReason) {
    if (!_pwmInitialized) {
      rejectReason = "PWM_INIT_FAILED";
      return false;
    }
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
    bool wasRunning = (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE);
    bool wasDiag = _diagActive;
    const char* safeReason = reason ? reason : "OPERATOR_STOP";
    if (wasRunning && _hasSensorSnapshot) {
      updateRunDiagnostics(_lastSensorSnapshot);
      emitShutdownDiagnostic(safeReason, _lastSensorSnapshot);
      if (wasDiag) {
        emitOutputDiagnosticReport(safeReason, _lastSensorSnapshot);
      }
    }
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _standaloneEnabled = false;
    _kickstartActive = false;
    _stallStartMs = 0;
    _demoActive = false;
    _diagActive = false;
    _driveMode = DRIVE_STOPPED;
    _motorShutdownReason = String(safeReason);
    if (!_faultLatched) {
      _systemState = (_operatingMode == OP_MODE_WEBSITE_CONTROLLED && _hardwareArmed) ? SYS_READY : SYS_STOPPED;
      _activeScenario = "NONE";
      _activeSubtype = "NONE";
      _demoStateStr = "IDLE";
    }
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
    _motorStartRequested = true;
    _motorStartAccepted = false;

    if (_operatingMode != OP_MODE_WEBSITE_CONTROLLED) {
      rejectReason = "STANDALONE_MODE_ACTIVE: Switch to WEBSITE_CONTROLLED mode before START_DEMO";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (!_pwmInitialized) {
      rejectReason = "PWM_INIT_FAILED";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (_faultLatched || _genuineFaultActive) {
      rejectReason = "FAULT_LATCHED: Authorized recovery required before starting demo";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (_commTimeoutActive || !isHeartbeatFresh()) {
      rejectReason = "HEARTBEAT_REQUIRED: Valid fresh authenticated heartbeat required";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (!_hardwareArmed) {
      rejectReason = "HARDWARE_NOT_ARMED: Explicit ARM_HARDWARE required for HARDWARE_DEMO";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "SENSORS_UNHEALTHY_OR_STALE: Fresh healthy calibrated sensors required";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (sensors.getData().vibrationRms > _thresholds.maxVibrationRms) {
      rejectReason = "STARTUP_BLOCKED_UNSAFE_VIBRATION: Physical vibration exceeds safe threshold";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (_demoActive) {
      rejectReason = "DEMO_ALREADY_ACTIVE: Overlapping demonstrations rejected";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (runId.length() == 0 || runId == _lastDemoRunId) {
      rejectReason = "DUPLICATE_OR_INVALID_RUN_ID: Unique scenario_run_id required";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (scenario != "NORMAL" && durationMs != DEMO_DURATION_MS) {
      rejectReason = "INVALID_DEMO_DURATION: Abnormal hardware demonstration must be 4000 ms";
      _motorShutdownReason = rejectReason;
      return false;
    }
    if (targetRpm < _thresholds.minRpm || targetRpm > _thresholds.maxRpm) {
      rejectReason = "OUT_OF_RANGE: Target RPM outside configured safe envelope";
      _motorShutdownReason = rejectReason;
      return false;
    }

    _motorStartAccepted = true;
    _motorShutdownReason = "NONE";
    _driveMode = DRIVE_PWM;
    _lastDemoRunId = runId;
    _scenarioRunId = runId;
    _activeScenario = scenario;
    _activeSubtype = subtype;
    _demoDurationMs = DEMO_DURATION_MS;
    _demoStartMs = millis();

    if (scenario == "NORMAL") {
      // Continuous safe authorized run (no 4s cutoff)
      _demoActive = false;
      _demoStateStr = "NORMAL_CONTINUOUS";
      _commandedRpm = targetRpm;
      _pwmDutyPct = rpmToPwmPct(targetRpm);
      _kickstartActive = (sensors.getData().actualRpm < 2.0f) && (_thresholds.kickstartDurationMs > 0);
      _systemState = SYS_NORMAL_RUNNING;
      _motorStartMs = millis();
      _stallStartMs = 0;
      _vibFaultStartMs = 0;
      beginRunDiagnostics(sensors);
      applyOutputs();
      emitStartupDiagnostic("START_DEMO_NORMAL", sensors);
      return true;
    }

    // Abnormal bounded 4-second demonstration window
    _demoActive = true;
    _demoStateStr = "DEMO_ACTIVE";
    _systemState = SYS_DEMO_ACTIVE;
    _motorStartMs = millis();
    _stallStartMs = 0;
    _vibFaultStartMs = 0;
    _kickstartActive = (sensors.getData().actualRpm < 2.0f) && (_thresholds.kickstartDurationMs > 0);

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

    beginRunDiagnostics(sensors);
    applyOutputs();
    emitStartupDiagnostic("START_DEMO", sensors);
    return true;
  }

  void stopDemo(const char* reason = "DEMO_STOPPED") {
    _demoActive = false;
    _kickstartActive = false;
    _motorShutdownReason = reason ? String(reason) : String("DEMO_STOPPED");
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

  void attachIncidentRecorder(OfflineIncidentRecorder* recorder) {
    _incidentRecorder = recorder;
  }

  static String classifyFaultClass(const String& reason) {
    if (reason.indexOf("ZERO_HALL_FEEDBACK_OR_NON_ROTATION") >= 0) {
      return "MOTOR_DRIVE_OR_HALL_UNCONFIRMED";
    }
    if (reason.indexOf("HALL_FEEDBACK_MISSING_MOTOR_ACTIVE") >= 0) {
      return "SENSOR_FAULT";
    }
    if (reason.indexOf("CONFIG") >= 0 || reason.indexOf("MPU6500_UNEXPECTED_RESET") >= 0) {
      return "SENSOR_CONFIG_FAULT";
    }
    if (reason.indexOf("SENSOR_FAILURE") >= 0 || reason.indexOf("PWM_") >= 0) {
      return "SENSOR_FAULT";
    }
    if (reason.indexOf("COMM_TIMEOUT") >= 0) {
      return "COMM_FAILURE";
    }
    return "MECHANICAL_FAULT";
  }

  void latchFault(const String& reason, bool isGenuineHardwareFault = true) {
    bool wasRunning = (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE);
    bool wasDiag = _diagActive;
    float preCmdRpm = _commandedRpm;
    int preDuty = _appliedPwmDutyPct;

    if (wasRunning && _hasSensorSnapshot) {
      updateRunDiagnostics(_lastSensorSnapshot);
      emitShutdownDiagnostic(reason.c_str(), _lastSensorSnapshot);
      if (wasDiag) {
        emitOutputDiagnosticReport(reason.c_str(), _lastSensorSnapshot);
      }
    }

    _faultLatched = true;
    _standaloneEnabled = false;
    _kickstartActive = false;
    _diagActive = false;
    _driveMode = DRIVE_STOPPED;
    if (isGenuineHardwareFault) {
      _genuineFaultActive = true;
      _demoActive = false;
      _demoStateStr = "ABORTED_REAL_FAULT";
    } else {
      _demoStateStr = "FAULT_LATCHED";
    }
    _faultReason = reason;
    _motorShutdownReason = reason;
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _stallStartMs = 0;
    _vibFaultStartMs = 0;
    _systemState = SYS_FAULT_LATCHED;

    if (isGenuineHardwareFault && !_faultIncidentRecordedForLatch && _incidentRecorder != nullptr) {
      SensorTelemetry snap = _hasSensorSnapshot ? _lastSensorSnapshot : SensorTelemetry{};
      _lastOfflineIncidentId = _incidentRecorder->recordGenuineFault(
        reason,
        classifyFaultClass(reason),
        operatingModeStr(_operatingMode),
        systemStateStr(_systemState),
        motorStateStr(_systemState, preCmdRpm),
        wasRunning,
        preCmdRpm,
        preDuty,
        _thresholds.maxTempC,
        _thresholds.maxVibrationRms,
        _thresholds.maxRpm,
        _thresholds.minRpm,
        "MOTOR_STOP_LATCHED_BUZZER_ON",
        snap
      );
      _faultIncidentRecordedForLatch = true;
    }

    applyOutputs();
  }

  // Authorized reset clears fault ONLY if genuine hardware sensors are healthy and fresh.
  bool resetFault(const SensorManager& sensors, String& rejectReason) {
    if (!_pwmInitialized) {
      rejectReason = "PWM_INIT_FAILED: Hardware PWM channel failed at boot";
      return false;
    }
    if (_demoActive) {
      rejectReason = "DEMO_STILL_ACTIVE: Stop active demonstration before RESET_FAULT";
      return false;
    }
    if (!sensors.hasFreshHealthySensors()) {
      rejectReason = "GENUINE_FAULT_PRESENT: Sensors unhealthy or stale; cannot clear latch";
      return false;
    }
    const SensorTelemetry& s = sensors.getData();
    bool t1Over = (s.temp1Status == SENSOR_HEALTHY && !isnan(s.temperature1C) && s.temperature1C > _thresholds.maxTempC);
    bool t2Over = (s.temp2Status == SENSOR_HEALTHY && !isnan(s.temperature2C) && s.temperature2C > _thresholds.maxTempC);
    if (t1Over || t2Over || s.vibrationRms > _thresholds.maxVibrationRms) {
      rejectReason = "GENUINE_UNSAFE_CONDITION: Physical temperature probe or vibration still above safe limit";
      return false;
    }

    _faultLatched = false;
    _genuineFaultActive = false;
    _faultIncidentRecordedForLatch = false;
    _commTimeoutActive = false;
    _standaloneEnabled = false;
    _faultReason = "NONE";
    _motorShutdownReason = "FAULT_RESET_READY";
    _activeScenario = "NONE";
    _activeSubtype = "NONE";
    _demoStateStr = "IDLE";
    _commandedRpm = 0.0f;
    _pwmDutyPct = 0;
    _stallStartMs = 0;
    _systemState = (_operatingMode == OP_MODE_WEBSITE_CONTROLLED && _hardwareArmed) ? SYS_READY : SYS_STOPPED;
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
  void evaluateProtection(SensorManager& sensors) {
    const SensorTelemetry& s = sensors.getData();
    _lastSensorSnapshot = s;
    _hasSensorSnapshot = true;
    uint8_t pulsesPerRev = sensors.getPulsesPerRev();
    bool mpuResetEvent = sensors.consumeMpuResetEvent();
    unsigned long now = millis();
    bool isRunning = (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE);

    // If PWM failed at boot before recorder attached, capture offline incident cleanly
    if (_faultLatched && _genuineFaultActive && !_faultIncidentRecordedForLatch && _incidentRecorder != nullptr) {
      _lastOfflineIncidentId = _incidentRecorder->recordGenuineFault(
        _faultReason,
        classifyFaultClass(_faultReason),
        operatingModeStr(_operatingMode),
        systemStateStr(_systemState),
        motorStateStr(_systemState, 0.0f),
        false,
        0.0f,
        0,
        _thresholds.maxTempC,
        _thresholds.maxVibrationRms,
        _thresholds.maxRpm,
        _thresholds.minRpm,
        "MOTOR_DISABLED_INIT_FAULT",
        s
      );
      _faultIncidentRecordedForLatch = true;
    }

    // 1. Communication heartbeat timeout check (ONLY enforced in WEBSITE_CONTROLLED mode)
    if (_operatingMode == OP_MODE_WEBSITE_CONTROLLED && (isRunning || _heartbeatMonitoringEnabled)) {
      if ((now - _lastHeartbeatMs) > _thresholds.heartbeatTimeoutMs) {
        _commTimeoutActive = true;
        _heartbeatEstablished = false;
        if (isRunning || !_faultLatched) {
          latchFault("COMM_TIMEOUT_HEARTBEAT_LOST", true);
          _systemState = SYS_COMMUNICATION_LOST;
          applyOutputs();
        }
        return;
      }
    }

    if (_faultLatched) {
      applyOutputs();
      return;
    }

    // 1b. Unexpected MPU6500 reset or ACCEL_CONFIG 0x1C mismatch:
    //     - If motor is running: immediately latch fault & shut down motor.
    //     - If motor is stopped: keep startup inhibited while MPU6500 reinitializes & recalibrates,
    //       and record a genuine SENSOR_CONFIG_FAULT offline incident once per episode.
    if (mpuResetEvent || !s.mpuConfigValid) {
      if (isRunning) {
        latchFault("MPU6500_UNEXPECTED_RESET_CONFIG_CHANGE", true);
        return;
      }
      _motorShutdownReason = s.mpuConfigMismatch
        ? "MPU6500_CONFIG_MISMATCH_REINIT_INHIBITED"
        : "MPU6500_RESET_REINIT_INHIBITED";
      if (!_stoppedConfigFaultLogged && _incidentRecorder != nullptr && now > 2000UL) {
        _lastOfflineIncidentId = _incidentRecorder->recordGenuineFault(
          s.mpuConfigMismatch ? "MPU6500_CONFIG_MISMATCH_INHIBITED" : "MPU6500_RESET_INHIBITED",
          "SENSOR_CONFIG_FAULT",
          operatingModeStr(_operatingMode),
          systemStateStr(_systemState),
          motorStateStr(_systemState, _commandedRpm),
          false,
          _commandedRpm,
          _appliedPwmDutyPct,
          _thresholds.maxTempC,
          _thresholds.maxVibrationRms,
          _thresholds.maxRpm,
          _thresholds.minRpm,
          "STARTUP_INHIBITED_REINIT_MPU6500",
          s
        );
        _stoppedConfigFaultLogged = true;
      }
    } else if (s.mpuConfigValid && s.mpuCalStatus == MPU_CAL_CALIBRATED && !s.mpuResetDetected) {
      _stoppedConfigFaultLogged = false;
      if (_motorShutdownReason == "MPU6500_RESET_REINIT_INHIBITED" ||
          _motorShutdownReason == "MPU6500_CONFIG_MISMATCH_REINIT_INHIBITED") {
        _motorShutdownReason = "READY_SENSORS_CALIBRATED";
      }
    }

    // Track genuine sensor hardware failures even while motor is STOPPED (edge-triggered after warmup)
    if (!isRunning && now > (STOPPED_SENSOR_FAULT_DEBOUNCE_MS + 1500UL) && _incidentRecorder != nullptr) {
      bool mpuBad = (s.mpu6500Status == SENSOR_DISCONNECTED || s.mpu6500Status == SENSOR_INIT_FAILED || s.mpu6500Status == SENSOR_INVALID_DATA);
      bool t1Bad = (s.temp1Status == SENSOR_DISCONNECTED || s.temp1Status == SENSOR_INIT_FAILED || s.temp1Status == SENSOR_INVALID_DATA);
      bool t2Bad = (s.temp2Status == SENSOR_DISCONNECTED || s.temp2Status == SENSOR_INIT_FAILED || s.temp2Status == SENSOR_INVALID_DATA);
      bool hallBad = (s.hallStatus == SENSOR_STALE || s.hallStatus == SENSOR_INVALID_DATA);

      if (mpuBad || t1Bad || t2Bad || hallBad) {
        if (_stoppedSensorFaultStartMs == 0) _stoppedSensorFaultStartMs = now;
        if (now - _stoppedSensorFaultStartMs >= STOPPED_SENSOR_FAULT_DEBOUNCE_MS) {
          auto logStoppedSensor = [&](const char* reason, bool& loggedFlag) {
            if (!loggedFlag) {
              _lastOfflineIncidentId = _incidentRecorder->recordGenuineFault(
                reason,
                "SENSOR_FAULT",
                operatingModeStr(_operatingMode),
                systemStateStr(_systemState),
                motorStateStr(_systemState, _commandedRpm),
                false,
                _commandedRpm,
                _appliedPwmDutyPct,
                _thresholds.maxTempC,
                _thresholds.maxVibrationRms,
                _thresholds.maxRpm,
                _thresholds.minRpm,
                "STARTUP_INHIBITED_SAFE_STOP",
                s
              );
              loggedFlag = true;
            }
          };
          if (mpuBad) logStoppedSensor("GENUINE_SENSOR_FAILURE_MPU6500", _stoppedMpuFaultLogged);
          if (t1Bad) logStoppedSensor("GENUINE_SENSOR_FAILURE_DS18B20_1", _stoppedT1FaultLogged);
          if (t2Bad) logStoppedSensor("GENUINE_SENSOR_FAILURE_DS18B20_2", _stoppedT2FaultLogged);
          if (hallBad) logStoppedSensor("GENUINE_SENSOR_FAILURE_A3144", _stoppedHallFaultLogged);
        }
      } else {
        _stoppedSensorFaultStartMs = 0;
      }

      if (!mpuBad) _stoppedMpuFaultLogged = false;
      if (!t1Bad) _stoppedT1FaultLogged = false;
      if (!t2Bad) _stoppedT2FaultLogged = false;
      if (!hallBad) _stoppedHallFaultLogged = false;
    }

    // 2. Real hardware sensor faults ALWAYS take priority over any demo
    if (isRunning) {
      if (s.mpu6500Status == SENSOR_DISCONNECTED || s.mpu6500Status == SENSOR_INIT_FAILED || !s.mpuConfigValid) {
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

    // 3. Real physical overtemperature check on BOTH individual DS18B20 probes
    bool t1Over = (s.temp1Status == SENSOR_HEALTHY && !isnan(s.temperature1C) && s.temperature1C > _thresholds.maxTempC);
    bool t2Over = (s.temp2Status == SENSOR_HEALTHY && !isnan(s.temperature2C) && s.temperature2C > _thresholds.maxTempC);
    if (t1Over || t2Over) {
      latchFault(t1Over ? "GENUINE_OVERTEMPERATURE_DS18B20_1" : "GENUINE_OVERTEMPERATURE_DS18B20_2", true);
      return;
    }

    // 4. Genuine operational vibration protection while motor is RUNNING:
    //    - Extreme vibration (>= 1.5x limit) trips immediately at any time.
    //    - Vibration > limit past the brief 350 ms kickstart settle trips immediately.
    //    - While motor is STOPPED, vibration continues to be monitored & blocks unsafe startup
    //      without falsely latching an operational mechanical fault on idle handling.
    if (isRunning && s.mpu6500Status == SENSOR_HEALTHY && s.mpuConfigValid &&
        s.vibrationRms > _thresholds.maxVibrationRms) {
      bool severeShock = (s.vibrationRms >= (_thresholds.maxVibrationRms * 1.5f));
      if (severeShock || (now - _motorStartMs) >= VIBRATION_START_SETTLE_MS) {
        latchFault("GENUINE_EXCESSIVE_VIBRATION", true);
        return;
      }
    }

    // 5. Real physical stall / motion verification check (after startup grace)
    if (isRunning && _commandedRpm > 5.0f && !_diagActive) {
      updateRunDiagnostics(s);
      unsigned long revMs = (unsigned long)(60000.0f / (max(5.0f, _commandedRpm) * (float)max((uint8_t)1, pulsesPerRev)));
      unsigned long stallGraceMs = max(3500UL, revMs * 2UL + 1000UL);
      if (now - _motorStartMs > stallGraceMs) {
        if (s.actualRpm < 5.0f) {
          if (_stallStartMs == 0) _stallStartMs = now;
          if (now - _stallStartMs >= _thresholds.stallTimeoutMs) {
            if (_runHallVerified || s.hallOperationEstablished) {
              latchFault("GENUINE_MOTOR_STALL_PROTECTION", true);
            } else if (_lastRunHallDelta == 0 && _lastRunPeakVib >= MOTION_VERIFY_VIB_RMS) {
              latchFault("HALL_FEEDBACK_MISSING_MOTOR_ACTIVE", true);
            } else {
              latchFault("ZERO_HALL_FEEDBACK_OR_NON_ROTATION", true);
            }
            return;
          }
        } else {
          _stallStartMs = 0;
        }
      }
    } else if (isRunning) {
      updateRunDiagnostics(s);
    }

    // 5b. Bounded Digital vs PWM diagnostic completion timer
    if (_diagActive && (now - _diagStartMs >= _diagDurationMs)) {
      stopMotor("OUTPUT_DIAGNOSTIC_COMPLETE");
      return;
    }

    // Transition kickstart smoothly back to calibrated steady duty
    if (_kickstartActive && (now - _motorStartMs >= _thresholds.kickstartDurationMs)) {
      _kickstartActive = false;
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

  OperatingMode getOperatingMode() const { return _operatingMode; }
  SystemState getSystemState() const { return _systemState; }
  bool isStandaloneEnabled() const { return _standaloneEnabled; }
  bool isMotorRunning() const { return (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE); }
  bool isHardwareArmed() const { return _hardwareArmed; }
  bool isPwmInitialized() const { return _pwmInitialized; }
  bool isMotorStartRequested() const { return _motorStartRequested; }
  bool isMotorStartAccepted() const { return _motorStartAccepted; }
  bool isDemoActive() const { return _demoActive; }
  bool isDiagActive() const { return _diagActive; }
  bool isGenuineFaultActive() const { return _genuineFaultActive; }
  float getCommandedRpm() const { return _commandedRpm; }
  int getPwmDutyPct() const { return _pwmDutyPct; }
  int getAppliedPwmDutyPct() const { return _appliedPwmDutyPct; }
  bool getREnState() const { return _rEnState; }
  bool getLEnState() const { return _lEnState; }
  bool getLpwmState() const { return _lpwmState; }
  DriveOutputMode getDriveMode() const { return _driveMode; }
  uint32_t getLedcActualFreqHz() const { return _ledcActualFreqHz; }
  uint32_t getLedcReadDutyRaw() const { return _ledcReadDutyRaw; }
  uint32_t getLastRunHallDelta() const { return _lastRunHallDelta; }
  float getLastRunMaxRpm() const { return _lastRunMaxRpm; }
  float getLastRunPeakVib() const { return _lastRunPeakVib; }
  const String& getLastDiagConclusion() const { return _lastDiagConclusion; }
  bool isFaultLatched() const { return _faultLatched; }
  const String& getFaultReason() const { return _faultReason; }
  const String& getMotorShutdownReason() const { return _motorShutdownReason; }
  const String& getActiveScenario() const { return _activeScenario; }
  const String& getActiveSubtype() const { return _activeSubtype; }
  const String& getScenarioRunId() const { return _scenarioRunId; }
  const String& getDemoStateStr() const { return _demoStateStr; }
  const String& getLastOfflineIncidentId() const { return _lastOfflineIncidentId; }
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
  OperatingMode _operatingMode = DEFAULT_STANDALONE_MODE ? OP_MODE_STANDALONE : OP_MODE_WEBSITE_CONTROLLED;
  SystemState _systemState = SYS_STOPPED;
  bool _pwmInitialized = false;
  bool _rpwmAttachedLedc = false;
  bool _standaloneEnabled = false;
  bool _hardwareArmed = false;
  bool _diagActive = false;
  DriveOutputMode _diagMode = DRIVE_STOPPED;
  DriveOutputMode _driveMode = DRIVE_STOPPED;
  unsigned long _diagStartMs = 0;
  uint32_t _diagDurationMs = OUTPUT_DIAG_DEFAULT_MS;
  uint32_t _ledcActualFreqHz = 0;
  uint32_t _ledcReadDutyRaw = 0;
  bool _lpwmState = false;
  uint32_t _runStartHallPulses = 0;
  uint32_t _lastRunHallDelta = 0;
  float _lastRunMaxRpm = 0.0f;
  float _lastRunPeakVib = 0.0f;
  bool _runHallVerified = false;
  String _lastDiagConclusion = "NONE";
  bool _motorStartRequested = false;
  bool _motorStartAccepted = false;
  bool _heartbeatEstablished = false;
  bool _kickstartActive = false;
  float _commandedRpm = 0.0f;
  int _pwmDutyPct = 0;
  int _appliedPwmDutyPct = 0;
  bool _rEnState = false;
  bool _lEnState = false;
  bool _faultLatched = false;
  bool _genuineFaultActive = false;
  bool _commTimeoutActive = false;
  bool _heartbeatMonitoringEnabled = false;
  bool _demoActive = false;
  String _faultReason = "NONE";
  String _motorShutdownReason = "INITIAL_BOOT_SAFE_STOP";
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
  unsigned long _vibFaultStartMs = 0;
  unsigned long _demoStartMs = 0;
  uint32_t _demoDurationMs = DEMO_DURATION_MS;

  OfflineIncidentRecorder* _incidentRecorder = nullptr;
  bool _hasSensorSnapshot = false;
  SensorTelemetry _lastSensorSnapshot;
  bool _faultIncidentRecordedForLatch = false;
  bool _stoppedConfigFaultLogged = false;
  bool _stoppedMpuFaultLogged = false;
  bool _stoppedT1FaultLogged = false;
  bool _stoppedT2FaultLogged = false;
  bool _stoppedHallFaultLogged = false;
  unsigned long _stoppedSensorFaultStartMs = 0;
  String _lastOfflineIncidentId = "";

  int rpmToPwmPct(float rpm) const {
    if (rpm <= 0.5f) return 0;
    float clamped = constrain(rpm, _thresholds.minRpm, _thresholds.maxRpm);
    float spanRpm = max(1.0f, _thresholds.maxRpm - _thresholds.minRpm);
    float frac = (clamped - _thresholds.minRpm) / spanRpm;
    float pct = (float)_thresholds.minRunningDutyPct +
                frac * (float)(_thresholds.maxRunningDutyPct - _thresholds.minRunningDutyPct);
    return constrain((int)roundf(pct), _thresholds.minRunningDutyPct, _thresholds.maxRunningDutyPct);
  }

  void beginRunDiagnostics(const SensorManager& sensors) {
    const SensorTelemetry& s = sensors.getData();
    _runStartHallPulses = s.pulseCount;
    _lastRunHallDelta = 0;
    _lastRunMaxRpm = s.actualRpm;
    _lastRunPeakVib = s.vibrationRms;
    _runHallVerified = (s.actualRpm >= 5.0f);
  }

  void updateRunDiagnostics(const SensorTelemetry& s) {
    _lastRunHallDelta = (s.pulseCount >= _runStartHallPulses) ? (s.pulseCount - _runStartHallPulses) : 0;
    if (s.actualRpm > _lastRunMaxRpm) _lastRunMaxRpm = s.actualRpm;
    if (s.vibrationRms > _lastRunPeakVib) _lastRunPeakVib = s.vibrationRms;
    if (s.actualRpm >= 5.0f || _lastRunHallDelta >= 2) {
      _runHallVerified = true;
    }
  }

  String computeDiagConclusion() const {
    if (_runHallVerified || _lastRunHallDelta >= 2 || _lastRunMaxRpm >= 5.0f) {
      return "ROTATION_CONFIRMED_WITH_HALL";
    }
    if (_lastRunPeakVib >= MOTION_VERIFY_VIB_RMS) {
      return "VIBRATION_ACTIVE_HALL_PULSES_ZERO";
    }
    return "NO_ROTATION_AND_ZERO_HALL_PULSES";
  }

  void emitStartupDiagnostic(const char* trigger, const SensorManager& sensors) const {
    const SensorTelemetry& s = sensors.getData();
    Serial.printf(
      "{\"type\":\"startup_diagnostic\",\"phase\":\"START\",\"trigger\":\"%s\",\"operating_mode\":\"%s\",\"drive_output_mode\":\"%s\",\"commanded_rpm\":%.2f,\"requested_pwm_pct\":%d,\"applied_pwm_pct\":%d,\"pwm_freq_hz\":%lu,\"ledc_read_duty_raw\":%lu,\"r_en_state\":%s,\"l_en_state\":%s,\"lpwm_state\":%s,\"hall_pulse_count\":%lu,\"hall_pin_state\":%s,\"vibration_rms\":%.4f,\"uptime_ms\":%lu}\n",
      trigger ? trigger : "START",
      operatingModeStr(_operatingMode),
      driveOutputModeStr(_driveMode),
      _commandedRpm,
      _pwmDutyPct,
      _appliedPwmDutyPct,
      (unsigned long)_ledcActualFreqHz,
      (unsigned long)_ledcReadDutyRaw,
      _rEnState ? "true" : "false",
      _lEnState ? "true" : "false",
      _lpwmState ? "true" : "false",
      (unsigned long)s.pulseCount,
      s.hallPinState ? "true" : "false",
      s.vibrationRms,
      millis()
    );
  }

  void emitShutdownDiagnostic(const char* reason, const SensorTelemetry& s) const {
    unsigned long durMs = (millis() >= _motorStartMs) ? (millis() - _motorStartMs) : 0;
    Serial.printf(
      "{\"type\":\"startup_diagnostic\",\"phase\":\"PRE_SHUTDOWN\",\"reason\":\"%s\",\"drive_output_mode\":\"%s\",\"requested_pwm_pct\":%d,\"applied_pwm_pct\":%d,\"pwm_freq_hz\":%lu,\"ledc_read_duty_raw\":%lu,\"r_en_state\":%s,\"l_en_state\":%s,\"lpwm_state\":%s,\"hall_pulse_count\":%lu,\"hall_delta\":%lu,\"max_rpm_seen\":%.2f,\"peak_vib_rms\":%.4f,\"run_duration_ms\":%lu,\"uptime_ms\":%lu}\n",
      reason ? reason : "STOP",
      driveOutputModeStr(_driveMode),
      _pwmDutyPct,
      _appliedPwmDutyPct,
      (unsigned long)_ledcActualFreqHz,
      (unsigned long)_ledcReadDutyRaw,
      _rEnState ? "true" : "false",
      _lEnState ? "true" : "false",
      _lpwmState ? "true" : "false",
      (unsigned long)s.pulseCount,
      (unsigned long)_lastRunHallDelta,
      _lastRunMaxRpm,
      _lastRunPeakVib,
      durMs,
      millis()
    );
  }

  void emitOutputDiagnosticReport(const char* reason, const SensorTelemetry& s) {
    _lastDiagConclusion = computeDiagConclusion();
    unsigned long elapsedMs = (millis() >= _diagStartMs) ? (millis() - _diagStartMs) : 0;
    Serial.printf(
      "{\"type\":\"diagnostic_report\",\"mode\":\"%s\",\"reason\":\"%s\",\"duration_ms\":%lu,\"hall_pulses\":%lu,\"hall_delta\":%lu,\"max_rpm\":%.2f,\"peak_vib_rms\":%.4f,\"pwm_freq_hz\":%lu,\"applied_pwm_pct\":%d,\"conclusion\":\"%s\",\"uptime_ms\":%lu}\n",
      driveOutputModeStr(_diagMode),
      reason ? reason : "COMPLETE",
      elapsedMs,
      (unsigned long)s.pulseCount,
      (unsigned long)_lastRunHallDelta,
      _lastRunMaxRpm,
      _lastRunPeakVib,
      (unsigned long)_ledcActualFreqHz,
      _appliedPwmDutyPct,
      _lastDiagConclusion.c_str(),
      millis()
    );
  }

  void writeMotorPwm(int dutyPct) {
    bool modeAuthorized = (_operatingMode == OP_MODE_STANDALONE)
                            ? _standaloneEnabled
                            : (_hardwareArmed && !_commTimeoutActive);
    bool allowDrive = _pwmInitialized &&
                      (_systemState == SYS_NORMAL_RUNNING || _systemState == SYS_DEMO_ACTIVE) &&
                      modeAuthorized && !_faultLatched && !_genuineFaultActive;

    // Keep LPWM always solid digital LOW (matching working unidirectional wiring)
    pinMode(PIN_BTS_LPWM, OUTPUT);
    digitalWrite(PIN_BTS_LPWM, LOW);
    _lpwmState = false;

    if (dutyPct <= 0 || !allowDrive) {
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
      _rEnState = false;
      _lEnState = false;
      _appliedPwmDutyPct = 0;
      _driveMode = DRIVE_STOPPED;
      if (!_rpwmAttachedLedc) {
        attachRpwmLedc();
      } else {
        ledcWriteSafe(0);
      }
      return;
    }

    if (_driveMode == DRIVE_DIGITAL_FULL) {
      // Explicit bounded diagnostic: pure digital HIGH matching proven standalone test
      if (_rpwmAttachedLedc) {
        detachRpwmLedc();
      }
      pinMode(PIN_BTS_RPWM, OUTPUT);
      digitalWrite(PIN_BTS_RPWM, HIGH);
      _ledcActualFreqHz = 0;
      _ledcReadDutyRaw = 255;
      _appliedPwmDutyPct = 100;
      digitalWrite(PIN_BTS_R_EN, HIGH);
      digitalWrite(PIN_BTS_L_EN, HIGH);
      _rEnState = true;
      _lEnState = true;
      return;
    }

    // Normal calibrated 1 kHz PWM path
    _driveMode = DRIVE_PWM;
    if (!_rpwmAttachedLedc && !attachRpwmLedc()) {
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
      _rEnState = false;
      _lEnState = false;
      _appliedPwmDutyPct = 0;
      _faultLatched = true;
      _genuineFaultActive = true;
      _faultReason = "PWM_ATTACH_FAILED";
      _motorShutdownReason = "PWM_ATTACH_FAILED";
      return;
    }

    int effectiveDutyPct = dutyPct;
    if (_kickstartActive && (millis() - _motorStartMs < _thresholds.kickstartDurationMs)) {
      effectiveDutyPct = constrain(max(dutyPct, _thresholds.minStartDutyPct), _thresholds.minRunningDutyPct, 100);
    }
    int pwmVal = map(constrain(effectiveDutyPct, 0, 100), 0, 100, 0, 255);
    if (!ledcWriteSafe(pwmVal)) {
      digitalWrite(PIN_BTS_R_EN, LOW);
      digitalWrite(PIN_BTS_L_EN, LOW);
      _rEnState = false;
      _lEnState = false;
      _appliedPwmDutyPct = 0;
      _faultLatched = true;
      _genuineFaultActive = true;
      _faultReason = "PWM_WRITE_FAILED";
      _motorShutdownReason = "PWM_WRITE_FAILED";
      return;
    }
    // Assert enable pins AFTER valid PWM waveform is established on RPWM
    digitalWrite(PIN_BTS_R_EN, HIGH);
    digitalWrite(PIN_BTS_L_EN, HIGH);
    _rEnState = true;
    _lEnState = true;
    _appliedPwmDutyPct = effectiveDutyPct;
  }

  void detachRpwmLedc() {
    if (!_rpwmAttachedLedc) return;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcDetach(PIN_BTS_RPWM);
#else
    ledcDetachPin(PIN_BTS_RPWM);
#endif
    _rpwmAttachedLedc = false;
    pinMode(PIN_BTS_RPWM, OUTPUT);
    digitalWrite(PIN_BTS_RPWM, LOW);
    _ledcReadDutyRaw = 0;
  }

  bool ledcWriteSafe(int pwmVal) {
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    bool ok = ledcWrite(PIN_BTS_RPWM, pwmVal);
    if (ok) {
      _ledcReadDutyRaw = ledcRead(PIN_BTS_RPWM);
      // Core 3.x ledcReadFreq() returns 0 whenever duty==0; reads hardware frequency once duty > 0
      _ledcActualFreqHz = (_ledcReadDutyRaw > 0) ? ledcReadFreq(PIN_BTS_RPWM) : PWM_FREQ_HZ;
    }
    return ok;
#else
    ledcWrite(PWM_CH_RPWM, pwmVal);
    _ledcActualFreqHz = PWM_FREQ_HZ;
    _ledcReadDutyRaw = pwmVal;
    return true;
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
