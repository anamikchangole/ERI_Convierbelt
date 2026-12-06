import math
from typing import Any, Dict, List, Tuple

FEATURE_NAMES: List[str] = [
    "commanded_rpm",
    "actual_rpm",
    "rpm_deviation",
    "rpm_ratio",
    "motor_current",
    "motor_voltage",
    "motor_power",
    "power_consistency_err",
    "temperature",
    "temp_rate_of_change",
    "vibration_rms",
    "acceleration_x",
    "acceleration_y",
    "acceleration_z",
    "accel_lateral_mag",
    "pwm_duty",
    "sensor_health_score",
    "comm_verified",
]

FEATURE_DISPLAY_NAMES: Dict[str, str] = {
    "commanded_rpm": "Commanded RPM",
    "actual_rpm": "Actual RPM",
    "rpm_deviation": "RPM Deviation",
    "rpm_ratio": "RPM Efficiency Ratio",
    "motor_current": "Motor Current (A)",
    "motor_voltage": "Motor Voltage (V)",
    "motor_power": "Motor Power (W)",
    "power_consistency_err": "V*I Power Mismatch (W)",
    "temperature": "Motor Temperature (°C)",
    "temp_rate_of_change": "Temperature Rate (°C/s)",
    "vibration_rms": "Vibration RMS (m/s²)",
    "acceleration_x": "Accel X (m/s²)",
    "acceleration_y": "Accel Y (m/s²)",
    "acceleration_z": "Accel Z (m/s²)",
    "accel_lateral_mag": "Lateral Accel Magnitude",
    "pwm_duty": "PWM Duty Cycle (%)",
    "sensor_health_score": "Sensor Health Score",
    "comm_verified": "Comm & Command Verified",
}

EXPECTED_RANGES: Dict[str, Tuple[float, float]] = {
    "commanded_rpm": (0.0, 180.0),
    "actual_rpm": (0.0, 180.0),
    "rpm_deviation": (-8.0, 10.0),
    "rpm_ratio": (0.85, 1.05),
    "motor_current": (0.0, 1.45),
    "motor_voltage": (10.8, 13.2),
    "motor_power": (0.0, 18.0),
    "power_consistency_err": (0.0, 0.8),
    "temperature": (22.0, 52.0),
    "temp_rate_of_change": (-0.2, 0.25),
    "vibration_rms": (0.0, 0.45),
    "acceleration_x": (-0.5, 0.5),
    "acceleration_y": (-0.5, 0.5),
    "acceleration_z": (9.2, 10.4),
    "accel_lateral_mag": (0.0, 0.6),
    "pwm_duty": (0.0, 100.0),
    "sensor_health_score": (1.0, 1.0),
    "comm_verified": (1.0, 1.0),
}

CLASS_TO_CATEGORY: Dict[str, str] = {
    "Normal": "Normal Operation",
    "Mechanical Overload": "Mechanical Fault",
    "Motor Stall": "Mechanical Fault",
    "Bearing / Imbalance Vibration": "Mechanical Fault",
    "Motor Overheating": "Mechanical Fault",
    "Mechanical Friction": "Mechanical Fault",
    "Sensor Fault": "Sensor Fault",
    "Cyberattack": "Cyberattack",
}


def extract_feature_vector(
    telemetry: Dict[str, Any],
    temp_roc: float = 0.0,
    comm_verified: float = 1.0,
) -> Dict[str, float]:
    """Extract leakage-free physical & health features from telemetry."""
    def _safe_float(v: Any, default: float = 0.0) -> float:
        try:
            f = float(v)
            return f if math.isfinite(f) else default
        except (TypeError, ValueError):
            return default

    cmd_rpm = _safe_float(telemetry.get("commanded_rpm"), 0.0)
    act_rpm = _safe_float(telemetry.get("actual_rpm"), 0.0)
    cur = _safe_float(telemetry.get("motor_current"), 0.0)
    volt = _safe_float(telemetry.get("motor_voltage"), 12.0)
    pwr = _safe_float(telemetry.get("motor_power"), 0.0)
    temp = _safe_float(telemetry.get("temperature"), 28.0)
    vib = _safe_float(telemetry.get("vibration_rms"), 0.0)
    ax = _safe_float(telemetry.get("acceleration_x"), 0.0)
    ay = _safe_float(telemetry.get("acceleration_y"), 0.0)
    az = _safe_float(telemetry.get("acceleration_z"), 9.81)
    pwm = _safe_float(telemetry.get("pwm_duty"), 0.0)

    sh = telemetry.get("sensor_health", {}) or {}
    healthy_cnt = sum(1 for k in ("INA226", "MPU6050", "DS18B20", "A3144") if sh.get(k, "HEALTHY") == "HEALTHY")
    sensor_score = healthy_cnt / 4.0

    rpm_dev = cmd_rpm - act_rpm
    rpm_ratio = (act_rpm / cmd_rpm) if cmd_rpm > 5.0 else (1.0 if act_rpm < 2.0 else 0.0)
    pwr_err = abs(pwr - (volt * cur))
    lat_mag = math.sqrt(ax * ax + ay * ay)

    return {
        "commanded_rpm": cmd_rpm,
        "actual_rpm": act_rpm,
        "rpm_deviation": rpm_dev,
        "rpm_ratio": rpm_ratio,
        "motor_current": cur,
        "motor_voltage": volt,
        "motor_power": pwr,
        "power_consistency_err": pwr_err,
        "temperature": temp,
        "temp_rate_of_change": float(temp_roc),
        "vibration_rms": vib,
        "acceleration_x": ax,
        "acceleration_y": ay,
        "acceleration_z": az,
        "accel_lateral_mag": lat_mag,
        "pwm_duty": pwm,
        "sensor_health_score": sensor_score,
        "comm_verified": float(comm_verified),
    }


def vector_to_list(feature_dict: Dict[str, float]) -> List[float]:
    return [float(feature_dict[name]) for name in FEATURE_NAMES]
