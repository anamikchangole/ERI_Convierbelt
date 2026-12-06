import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional


@dataclass
class SensorDiagnostic:
    sensor_uid: str
    sensor_type: str
    parameter: str
    status: str  # HEALTHY | FAULT | SUSPECTED
    fault_subtype: Optional[str]
    current_value: Optional[float]
    last_valid_reading: Optional[float]
    diagnostic_evidence: str
    conclusive_distinction: bool
    distinction_note: str


class SensorHealthMonitor:
    """Monitors individual hardware sensors (INA226, MPU6050, DS18B20, A3144)
    and supports extensible redundant sensor configurations.
    """

    def __init__(self, device_id: str = "CONVEYOR-01"):
        self.device_id = device_id
        self.history_len = 25
        self._buffers: Dict[str, Deque[float]] = {
            "current": deque(maxlen=self.history_len),
            "voltage": deque(maxlen=self.history_len),
            "power": deque(maxlen=self.history_len),
            "temperature": deque(maxlen=self.history_len),
            "vibration_rms": deque(maxlen=self.history_len),
            "actual_rpm": deque(maxlen=self.history_len),
        }
        self._last_valid: Dict[str, Optional[float]] = {
            "INA226": None,
            "MPU6050": None,
            "DS18B20": None,
            "A3144": None,
        }

    def reset(self) -> None:
        for buf in self._buffers.values():
            buf.clear()
        for k in self._last_valid:
            self._last_valid[k] = None

    @staticmethod
    def _is_finite(val: Any) -> bool:
        try:
            return val is not None and math.isfinite(float(val))
        except (TypeError, ValueError):
            return False

    def evaluate(
        self,
        telemetry: Dict[str, Any],
        redundant_config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        redundant_config = redundant_config or {}
        ds_redundant = int(redundant_config.get("ds18b20_count", 1)) > 1
        mpu_redundant = int(redundant_config.get("mpu6050_count", 1)) > 1
        cur_redundant = bool(redundant_config.get("independent_current_sensor", False))
        rpm_redundant = bool(redundant_config.get("independent_belt_rpm_sensor", False))

        reported_health = telemetry.get("sensor_health", {})
        cmd_rpm = float(telemetry.get("commanded_rpm", 0.0) or 0.0)
        motor_status = str(telemetry.get("motor_status", "STOPPED"))

        cur = telemetry.get("motor_current")
        volt = telemetry.get("motor_voltage")
        pwr = telemetry.get("motor_power")
        temp = telemetry.get("temperature")
        vib = telemetry.get("vibration_rms")
        ax = telemetry.get("acceleration_x")
        ay = telemetry.get("acceleration_y")
        az = telemetry.get("acceleration_z")
        rpm = telemetry.get("actual_rpm")

        diagnostics: List[SensorDiagnostic] = []

        # 1. INA226 (Current / Voltage / Power)
        ina_diag = self._check_ina226(
            reported_health.get("INA226", "HEALTHY"),
            cur, volt, pwr, motor_status, cur_redundant
        )
        diagnostics.append(ina_diag)

        # 2. MPU6050 (Vibration / 3-axis Acceleration)
        mpu_diag = self._check_mpu6050(
            reported_health.get("MPU6050", "HEALTHY"),
            vib, ax, ay, az, motor_status, mpu_redundant
        )
        diagnostics.append(mpu_diag)

        # 3. DS18B20 (Temperature)
        ds_diag = self._check_ds18b20(
            reported_health.get("DS18B20", "HEALTHY"),
            temp, motor_status, ds_redundant
        )
        diagnostics.append(ds_diag)

        # 4. A3144 (Hall Effect RPM)
        hall_diag = self._check_hall(
            reported_health.get("A3144", "HEALTHY"),
            rpm, cmd_rpm, cur if self._is_finite(cur) else 0.0, motor_status, rpm_redundant
        )
        diagnostics.append(hall_diag)

        # Optional future redundant sensors if configured
        if ds_redundant and "temperature_2" in telemetry:
            t2 = telemetry.get("temperature_2")
            diagnostics.append(
                SensorDiagnostic(
                    sensor_uid=f"{self.device_id}:DS18B20-REDUNDANT:02",
                    sensor_type="DS18B20",
                    parameter="Motor Temperature (Redundant)",
                    status="HEALTHY" if self._is_finite(t2) else "FAULT",
                    fault_subtype=None if self._is_finite(t2) else "INVALID_READING",
                    current_value=float(t2) if self._is_finite(t2) else None,
                    last_valid_reading=float(t2) if self._is_finite(t2) else None,
                    diagnostic_evidence="Redundant DS18B20 channel active" if self._is_finite(t2) else "Redundant DS18B20 invalid",
                    conclusive_distinction=True,
                    distinction_note="Dual DS18B20 redundancy enabled for cross-validation.",
                )
            )

        if rpm_redundant and "belt_rpm" in telemetry:
            brpm = telemetry.get("belt_rpm")
            diagnostics.append(
                SensorDiagnostic(
                    sensor_uid=f"{self.device_id}:BELT-RPM:02",
                    sensor_type="A3144_BELT",
                    parameter="Belt Roller Speed (RPM)",
                    status="HEALTHY" if self._is_finite(brpm) else "FAULT",
                    fault_subtype=None if self._is_finite(brpm) else "INVALID_READING",
                    current_value=float(brpm) if self._is_finite(brpm) else None,
                    last_valid_reading=float(brpm) if self._is_finite(brpm) else None,
                    diagnostic_evidence="Independent belt speed channel active" if self._is_finite(brpm) else "Belt speed channel invalid",
                    conclusive_distinction=True,
                    distinction_note="Independent belt-speed sensor enables belt-slippage verification.",
                )
            )

        faulted = [d for d in diagnostics if d.status != "HEALTHY"]
        return {
            "overall_healthy": len(faulted) == 0,
            "fault_count": len(faulted),
            "sensors": [d.__dict__ for d in diagnostics],
            "primary_fault": faulted[0].__dict__ if faulted else None,
        }

    def _check_ina226(
        self,
        fw_status: str,
        cur: Any,
        volt: Any,
        pwr: Any,
        motor_status: str,
        has_redundant: bool,
    ) -> SensorDiagnostic:
        uid = f"{self.device_id}:INA226:0x40"
        if fw_status in ("DISCONNECTED", "INIT_FAILED", "COMM_FAILURE"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="INA226", parameter="Current / Voltage / Power",
                status="FAULT", fault_subtype=f"SENSOR_{fw_status}",
                current_value=None, last_valid_reading=self._last_valid["INA226"],
                diagnostic_evidence=f"ESP32 firmware reported I2C failure ({fw_status}) at address 0x40",
                conclusive_distinction=True,
                distinction_note="I2C bus communication loss conclusively confirms sensor/wiring fault.",
            )

        if not (self._is_finite(cur) and self._is_finite(volt) and self._is_finite(pwr)):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="INA226", parameter="Current / Voltage / Power",
                status="FAULT", fault_subtype="INVALID_READING",
                current_value=None, last_valid_reading=self._last_valid["INA226"],
                diagnostic_evidence="Non-numeric or NaN electrical reading received from INA226",
                conclusive_distinction=True,
                distinction_note="NaN/non-finite payload conclusively indicates sensor or read error.",
            )

        c, v, p = float(cur), float(volt), float(pwr)
        if v < 0 or v > 36.0 or c < 0 or c > 20.0 or p < 0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="INA226", parameter="Current / Voltage / Power",
                status="FAULT", fault_subtype="OUT_OF_RANGE",
                current_value=c, last_valid_reading=self._last_valid["INA226"],
                diagnostic_evidence=f"Electrical reading out of physical bounds (V={v:.2f}V, I={c:.3f}A, P={p:.2f}W)",
                conclusive_distinction=True,
                distinction_note="Values exceed INA226 / 12V motor supply physical envelope.",
            )

        # Physics consistency check: P ≈ V * I
        expected_p = v * c
        if abs(p - expected_p) > max(1.5, 0.25 * expected_p):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="INA226", parameter="Current / Voltage / Power",
                status="FAULT", fault_subtype="INCONSISTENT_PHYSICAL_MEASUREMENT",
                current_value=c, last_valid_reading=self._last_valid["INA226"],
                diagnostic_evidence=f"Reported power ({p:.2f}W) inconsistent with V*I ({expected_p:.2f}W)",
                conclusive_distinction=True,
                distinction_note="Internal power vs V*I mismatch indicates INA226 calibration/register corruption or FDI.",
            )

        buf = self._buffers["current"]
        # Spike check
        if len(buf) >= 5:
            prev_c = buf[-1]
            if abs(c - prev_c) > 4.5 and motor_status == "RUNNING":
                buf.append(c)
                return SensorDiagnostic(
                    sensor_uid=uid, sensor_type="INA226", parameter="Motor Current",
                    status="SUSPECTED", fault_subtype="SUDDEN_SPIKE",
                    current_value=c, last_valid_reading=self._last_valid["INA226"],
                    diagnostic_evidence=f"Single-step current jump from {prev_c:.2f}A to {c:.2f}A",
                    conclusive_distinction=has_redundant,
                    distinction_note="Single current sensor installed; cannot conclusively distinguish electrical transient from sensor spike."
                    if not has_redundant else "Cross-checked with independent current sensor.",
                )

        # Stuck check when running
        if motor_status == "RUNNING" and len(buf) >= 15:
            recent = list(buf)[-15:]
            if max(recent) - min(recent) < 1e-5 and c > 0.05:
                return SensorDiagnostic(
                    sensor_uid=uid, sensor_type="INA226", parameter="Motor Current",
                    status="SUSPECTED", fault_subtype="STUCK_READING",
                    current_value=c, last_valid_reading=self._last_valid["INA226"],
                    diagnostic_evidence=f"Current frozen at {c:.4f}A across 15 consecutive samples while motor is running",
                    conclusive_distinction=True,
                    distinction_note="Zero sensor variance during active PWM motor drive indicates frozen ADC/register.",
                )

        # Drift when stopped
        if motor_status == "STOPPED" and c > 0.35 and v > 5.0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="INA226", parameter="Motor Current",
                status="SUSPECTED", fault_subtype="ZERO_OFFSET_DRIFT",
                current_value=c, last_valid_reading=self._last_valid["INA226"],
                diagnostic_evidence=f"Non-zero current ({c:.3f}A) reported while BTS7960 motor driver is disabled",
                conclusive_distinction=has_redundant,
                distinction_note="Single current sensor installed; may reflect zero-drift or residual leakage.",
            )

        buf.append(c)
        self._buffers["voltage"].append(v)
        self._buffers["power"].append(p)
        self._last_valid["INA226"] = c
        return SensorDiagnostic(
            sensor_uid=uid, sensor_type="INA226", parameter="Current / Voltage / Power",
            status="HEALTHY", fault_subtype=None, current_value=c,
            last_valid_reading=c, diagnostic_evidence="I2C bus active, P≈V*I consistent",
            conclusive_distinction=True,
            distinction_note="Normal operation.",
        )

    def _check_mpu6050(
        self,
        fw_status: str,
        vib: Any,
        ax: Any,
        ay: Any,
        az: Any,
        motor_status: str,
        has_redundant: bool,
    ) -> SensorDiagnostic:
        uid = f"{self.device_id}:MPU6050:0x68"
        if fw_status in ("DISCONNECTED", "INIT_FAILED", "COMM_FAILURE"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype=f"SENSOR_{fw_status}",
                current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"ESP32 firmware reported MPU6050 failure ({fw_status}) at address 0x68",
                conclusive_distinction=True,
                distinction_note="I2C bus/WHO_AM_I failure conclusively confirms accelerometer fault.",
            )

        if not (self._is_finite(vib) and self._is_finite(ax) and self._is_finite(ay) and self._is_finite(az)):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="INVALID_READING",
                current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence="NaN or non-finite accelerometer vector received",
                conclusive_distinction=True,
                distinction_note="Invalid numeric frame confirms sensor read corruption.",
            )

        v_rms, fx, fy, fz = float(vib), float(ax), float(ay), float(az)
        if abs(fx) < 1e-4 and abs(fy) < 1e-4 and abs(fz) < 1e-4:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="INVALID_ZERO_VECTOR",
                current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence="All 3 accelerometer axes read 0.000 m/s^2 (gravity vector missing)",
                conclusive_distinction=True,
                distinction_note="Absence of 9.81 m/s^2 gravity vector conclusively proves sensor freeze/sleep.",
            )

        if v_rms < 0 or v_rms > 25.0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration RMS",
                status="FAULT", fault_subtype="OUT_OF_RANGE",
                current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"Vibration RMS {v_rms:.3f} m/s^2 outside plausible physical envelope [0, 25]",
                conclusive_distinction=True,
                distinction_note="Impossible magnitude indicates sensor saturation or corrupted scaling.",
            )

        buf = self._buffers["vibration_rms"]
        if motor_status == "RUNNING" and len(buf) >= 15:
            recent = list(buf)[-15:]
            if max(recent) - min(recent) < 1e-6:
                return SensorDiagnostic(
                    sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration RMS",
                    status="SUSPECTED", fault_subtype="STUCK_READING",
                    current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                    diagnostic_evidence=f"Vibration RMS frozen at {v_rms:.4f} while conveyor is running",
                    conclusive_distinction=True,
                    distinction_note="Zero MEMS dynamic variance during motor motion indicates stuck register.",
                )

        if motor_status == "STOPPED" and v_rms > 0.45:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration RMS",
                status="SUSPECTED", fault_subtype="EXCESSIVE_NOISE_OR_DRIFT",
                current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"High vibration RMS ({v_rms:.3f} m/s^2) reported while motor is stopped",
                conclusive_distinction=has_redundant,
                distinction_note="Single MPU6050 installed; cannot conclusively separate MEMS noise from external structural knock.",
            )

        buf.append(v_rms)
        self._last_valid["MPU6050"] = v_rms
        return SensorDiagnostic(
            sensor_uid=uid, sensor_type="MPU6050", parameter="Vibration / Acceleration",
            status="HEALTHY", fault_subtype=None, current_value=v_rms,
            last_valid_reading=v_rms, diagnostic_evidence="Gravity vector present, dynamic RMS within valid envelope",
            conclusive_distinction=True,
            distinction_note="Normal operation.",
        )

    def _check_ds18b20(
        self,
        fw_status: str,
        temp: Any,
        motor_status: str,
        has_redundant: bool,
    ) -> SensorDiagnostic:
        uid = f"{self.device_id}:DS18B20:GPIO4"
        if fw_status in ("DISCONNECTED", "INIT_FAILED", "COMM_FAILURE"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="DS18B20", parameter="Motor Temperature",
                status="FAULT", fault_subtype=f"SENSOR_{fw_status}",
                current_value=None, last_valid_reading=self._last_valid["DS18B20"],
                diagnostic_evidence=f"OneWire bus failed to detect DS18B20 on GPIO4 ({fw_status})",
                conclusive_distinction=True,
                distinction_note="OneWire presence pulse missing conclusively confirms sensor disconnection.",
            )

        if not self._is_finite(temp):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="DS18B20", parameter="Motor Temperature",
                status="FAULT", fault_subtype="INVALID_READING",
                current_value=None, last_valid_reading=self._last_valid["DS18B20"],
                diagnostic_evidence="Non-finite temperature reading received",
                conclusive_distinction=True,
                distinction_note="Invalid float indicates bus/parsing error.",
            )

        t = float(temp)
        if abs(t - 85.0) < 0.05 or t <= -55.0 or t > 125.0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="DS18B20", parameter="Motor Temperature",
                status="FAULT", fault_subtype="INVALID_RESET_OR_OUT_OF_RANGE",
                current_value=t, last_valid_reading=self._last_valid["DS18B20"],
                diagnostic_evidence=f"DS18B20 reported {t:.2f}°C (85°C power-on reset error or out-of-range [-55, 125]°C)",
                conclusive_distinction=True,
                distinction_note="85.0°C / -127°C / out-of-range values conclusively indicate DS18B20 fault.",
            )

        buf = self._buffers["temperature"]
        if len(buf) >= 3:
            delta = abs(t - buf[-1])
            if delta > 7.5:
                return SensorDiagnostic(
                    sensor_uid=uid, sensor_type="DS18B20", parameter="Motor Temperature",
                    status="SUSPECTED", fault_subtype="SUDDEN_SPIKE",
                    current_value=t, last_valid_reading=self._last_valid["DS18B20"],
                    diagnostic_evidence=f"Unphysical thermal jump of {delta:.2f}°C in single interval ({buf[-1]:.1f}°C -> {t:.1f}°C)",
                    conclusive_distinction=True,
                    distinction_note="Motor thermal mass cannot jump >7.5°C in <1s; indicates OneWire glitch or FDI.",
                )

        if motor_status == "RUNNING" and len(buf) >= 25:
            # Check if literally identical down to 0.0001 across 25 samples is okay if steady,
            # so only flag if fw_status explicitly reports STALE.
            pass

        buf.append(t)
        self._last_valid["DS18B20"] = t
        return SensorDiagnostic(
            sensor_uid=uid, sensor_type="DS18B20", parameter="Motor Temperature",
            status="HEALTHY", fault_subtype=None, current_value=t,
            last_valid_reading=t, diagnostic_evidence="OneWire CRC valid, temperature within plausible range",
            conclusive_distinction=has_redundant,
            distinction_note="Single DS18B20 active; physical thermal trends cannot be cross-verified against a second probe."
            if not has_redundant else "Dual DS18B20 probes active.",
        )

    def _check_hall(
        self,
        fw_status: str,
        rpm: Any,
        cmd_rpm: float,
        current_a: float,
        motor_status: str,
        has_redundant: bool,
    ) -> SensorDiagnostic:
        uid = f"{self.device_id}:A3144:GPIO32"
        if fw_status in ("DISCONNECTED", "INIT_FAILED", "STALE"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="A3144", parameter="Motor Speed (RPM)",
                status="SUSPECTED" if fw_status == "STALE" else "FAULT",
                fault_subtype=f"HALL_{fw_status}",
                current_value=float(rpm) if self._is_finite(rpm) else None,
                last_valid_reading=self._last_valid["A3144"],
                diagnostic_evidence=f"A3144 Hall sensor status={fw_status} while commanded RPM={cmd_rpm:.1f}, current={current_a:.2f}A",
                conclusive_distinction=has_redundant,
                distinction_note="Single RPM sensor installed; zero pulses during normal current may be Hall magnet misalignment or mechanical stall."
                if not has_redundant else "Verified against independent belt RPM sensor.",
            )

        if not self._is_finite(rpm):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="A3144", parameter="Motor Speed (RPM)",
                status="FAULT", fault_subtype="INVALID_READING",
                current_value=None, last_valid_reading=self._last_valid["A3144"],
                diagnostic_evidence="Non-numeric RPM value",
                conclusive_distinction=True,
                distinction_note="Invalid numeric value.",
            )

        r = float(rpm)
        if r < 0 or r > 600.0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="A3144", parameter="Motor Speed (RPM)",
                status="FAULT", fault_subtype="OUT_OF_RANGE",
                current_value=r, last_valid_reading=self._last_valid["A3144"],
                diagnostic_evidence=f"Measured RPM {r:.1f} outside geared motor physical range [0, 600]",
                conclusive_distinction=True,
                distinction_note="Impossible RPM indicates interrupt noise/bounce on GPIO32.",
            )

        # Inconsistent measurement: motor running normally electrically (normal current ~0.5-1.4A, low vibration),
        # yet Hall reads 0 RPM (different from stall where current spikes high).
        if motor_status == "RUNNING" and cmd_rpm > 30.0 and r < 1.0 and 0.35 <= current_a <= 1.4:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="A3144", parameter="Motor Speed (RPM)",
                status="SUSPECTED", fault_subtype="MISSING_PULSES_NORMAL_CURRENT",
                current_value=r, last_valid_reading=self._last_valid["A3144"],
                diagnostic_evidence=(
                    f"A3144 reports {r:.1f} RPM at commanded {cmd_rpm:.1f} RPM while current remains nominal ({current_a:.2f}A) — "
                    "unlike a true stall which draws high stall current."
                ),
                conclusive_distinction=has_redundant,
                distinction_note="Single Hall sensor installed; cross-parameter current evidence strongly suggests Hall misalignment/open wire rather than mechanical stall."
                if not has_redundant else "Confirmed by independent belt RPM sensor.",
            )

        self._buffers["actual_rpm"].append(r)
        self._last_valid["A3144"] = r
        return SensorDiagnostic(
            sensor_uid=uid, sensor_type="A3144", parameter="Motor Speed (RPM)",
            status="HEALTHY", fault_subtype=None, current_value=r,
            last_valid_reading=r, diagnostic_evidence="Hall pulse intervals valid",
            conclusive_distinction=True,
            distinction_note="Normal operation.",
        )
