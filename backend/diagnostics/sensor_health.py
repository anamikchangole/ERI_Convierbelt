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
    """Monitors individual hardware sensors (MPU6500/MPU6050, dual DS18B20, A3144)
    and supports extensible redundant sensor configurations.
    """

    def __init__(self, device_id: str = "CONVEYOR-01"):
        self.device_id = device_id
        self.history_len = 25
        self._buffers: Dict[str, Deque[float]] = {
            "temperature": deque(maxlen=self.history_len),
            "temperature_1": deque(maxlen=self.history_len),
            "temperature_2": deque(maxlen=self.history_len),
            "vibration_rms": deque(maxlen=self.history_len),
            "actual_rpm": deque(maxlen=self.history_len),
        }
        self._last_valid: Dict[str, Optional[float]] = {
            "MPU6050": None,
            "DS18B20": None,
            "DS18B20_1": None,
            "DS18B20_2": None,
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
        rpm_redundant = bool(redundant_config.get("independent_belt_rpm_sensor", False))

        reported_health = telemetry.get("sensor_health", {})
        cmd_rpm = float(telemetry.get("commanded_rpm", 0.0) or 0.0)
        motor_status = str(telemetry.get("motor_status", "STOPPED"))

        temp = telemetry.get("temperature")
        vib = telemetry.get("vibration_rms")
        ax = telemetry.get("acceleration_x")
        ay = telemetry.get("acceleration_y")
        az = telemetry.get("acceleration_z")
        rpm = telemetry.get("actual_rpm")

        diagnostics: List[SensorDiagnostic] = []

        # 1. MPU6500 / MPU6050 (Vibration / 3-axis Acceleration)
        mpu_fw = reported_health.get("MPU6500") or reported_health.get("MPU6050", "HEALTHY")
        mpu_label = "MPU6500" if str(telemetry.get("mpu_who_am_i", "")).lower() == "0x70" else "MPU6050"
        mpu_diag = self._check_mpu6050(
            mpu_fw,
            vib,
            ax,
            ay,
            az,
            motor_status,
            mpu_redundant,
            sensor_label=mpu_label,
            extra=telemetry,
        )
        diagnostics.append(mpu_diag)

        # 2. DS18B20 Temperature Sensors (dual ROM-addressed sensors 1 & 2, or legacy single)
        has_dual = (
            "temperature_1" in telemetry
            or "temperature_2" in telemetry
            or "temperature_1_status" in telemetry
            or "temperature_2_status" in telemetry
        )
        if has_dual:
            t1 = telemetry.get("temperature_1")
            t2 = telemetry.get("temperature_2")
            s1_fw = str(telemetry.get("temperature_1_status") or reported_health.get("DS18B20_1") or reported_health.get("DS18B20", "HEALTHY"))
            s2_fw = str(telemetry.get("temperature_2_status") or reported_health.get("DS18B20_2") or reported_health.get("DS18B20", "HEALTHY"))
            d1 = self._check_ds18b20_probe(
                s1_fw, t1, motor_status, probe_idx=1, rom_hex=str(telemetry.get("ds18b20_1_rom") or "")
            )
            diagnostics.append(d1)
            if ds_redundant or t2 is not None or s2_fw not in ("UNAVAILABLE", "NOT_FOUND"):
                d2 = self._check_ds18b20_probe(
                    s2_fw, t2, motor_status, probe_idx=2, rom_hex=str(telemetry.get("ds18b20_2_rom") or "")
                )
                # Never claim a mismatch alone proves which of two healthy sensors is wrong
                if d1.status == "HEALTHY" and d2.status == "HEALTHY" and self._is_finite(t1) and self._is_finite(t2):
                    diff = abs(float(t1) - float(t2))
                    if diff > 8.0:
                        d2 = SensorDiagnostic(
                            sensor_uid=d2.sensor_uid,
                            sensor_type=d2.sensor_type,
                            parameter=d2.parameter,
                            status="SUSPECTED",
                            fault_subtype="TEMPERATURE_MISMATCH",
                            current_value=float(t2),
                            last_valid_reading=d2.last_valid_reading,
                            diagnostic_evidence=(
                                f"DS18B20_1={float(t1):.2f}°C vs DS18B20_2={float(t2):.2f}°C (Δ={diff:.2f}°C > 8.0°C)."
                            ),
                            conclusive_distinction=False,
                            distinction_note=(
                                "Temperature mismatch between two valid DS18B20 probes alone does not prove which sensor is defective; inspect probe mounting and thermal contact."
                            ),
                        )
                diagnostics.append(d2)
        else:
            ds_diag = self._check_ds18b20(
                reported_health.get("DS18B20", "HEALTHY"),
                temp, motor_status, ds_redundant
            )
            diagnostics.append(ds_diag)

        # 3. A3144 (Hall Effect RPM)
        hall_diag = self._check_hall(
            reported_health.get("A3144", "HEALTHY"),
            rpm, cmd_rpm, float(vib) if self._is_finite(vib) else 0.0, motor_status, rpm_redundant
        )
        diagnostics.append(hall_diag)

        # Optional future redundant sensors if configured and not already in dual mode
        if ds_redundant and "temperature_2" in telemetry and not has_dual:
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

    def _check_mpu6050(
        self,
        fw_status: str,
        vib: Any,
        ax: Any,
        ay: Any,
        az: Any,
        motor_status: str,
        has_redundant: bool,
        sensor_label: str = "MPU6050",
        extra: Optional[Dict[str, Any]] = None,
    ) -> SensorDiagnostic:
        uid = f"{self.device_id}:{sensor_label}:0x68"
        extra = extra or {}
        if fw_status in ("DISCONNECTED", "INIT_FAILED", "COMM_FAILURE"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype=f"SENSOR_{fw_status}",
                current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"ESP32 firmware reported {sensor_label} failure ({fw_status}) at address 0x68",
                conclusive_distinction=True,
                distinction_note="I2C bus/WHO_AM_I failure conclusively confirms accelerometer fault.",
            )

        cfg_valid = extra.get("mpu_config_valid")
        cfg_reg = extra.get("mpu_accel_config_reg")
        range_g = extra.get("mpu_accel_range_g")
        reset_det = extra.get("mpu_reset_detected")
        cal_status = str(extra.get("mpu_cal_status") or "").upper()
        vib_status = str(extra.get("vibration_status") or "").upper()

        if cfg_valid is False:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="ACCEL_CONFIG_MISMATCH",
                current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=(
                    f"{sensor_label} ACCEL_CONFIG 0x1C readback invalid ({cfg_reg or 'unknown'}, range=±{range_g or '?'}g)"
                ),
                conclusive_distinction=True,
                distinction_note="Register 0x1C mismatch confirms unexpected sensor configuration shift; motor inhibited.",
            )

        if cfg_reg is not None:
            try:
                cfg_val = int(str(cfg_reg), 16)
                if (cfg_val & 0x18) != 0x08:
                    return SensorDiagnostic(
                        sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                        status="FAULT", fault_subtype="ACCEL_CONFIG_MISMATCH",
                        current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                        diagnostic_evidence=(
                            f"{sensor_label} ACCEL_CONFIG 0x1C is {cfg_reg} (expected 0x08 ±4g)"
                        ),
                        conclusive_distinction=True,
                        distinction_note="Register 0x1C readback mismatch causes scaling error; reinitialization required.",
                    )
            except ValueError:
                pass

        if reset_det is True:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="UNEXPECTED_SENSOR_RESET",
                current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"Unexpected {sensor_label} power-on or register reset detected; reinitializing",
                conclusive_distinction=True,
                distinction_note="Motor startup/operation inhibited until register 0x1C and stationary gravity baseline stabilize.",
            )

        if not (self._is_finite(vib) and self._is_finite(ax) and self._is_finite(ay) and self._is_finite(az)):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="INVALID_READING",
                current_value=None, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence="NaN or non-finite accelerometer vector received",
                conclusive_distinction=True,
                distinction_note="Invalid numeric frame confirms sensor read corruption.",
            )

        v_rms, fx, fy, fz = float(vib), float(ax), float(ay), float(az)
        if abs(fx) < 1e-4 and abs(fy) < 1e-4 and abs(fz) < 1e-4:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="INVALID_ZERO_VECTOR",
                current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence="All 3 accelerometer axes read 0.000 m/s^2 (gravity vector missing)",
                conclusive_distinction=True,
                distinction_note="Absence of 9.81 m/s^2 gravity vector conclusively proves sensor freeze/sleep.",
            )

        accel_mag = extra.get("accel_magnitude")
        mag_val = float(accel_mag) if self._is_finite(accel_mag) else (fx * fx + fy * fy + fz * fz) ** 0.5
        if motor_status == "STOPPED" and v_rms <= 0.45 and (mag_val < 7.5 or mag_val > 12.2):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
                status="FAULT", fault_subtype="SCALE_OR_RANGE_MISMATCH",
                current_value=mag_val, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=(
                    f"Stationary acceleration magnitude {mag_val:.2f} m/s^2 outside gravity window [7.5, 12.2]"
                ),
                conclusive_distinction=True,
                distinction_note="Doubled or halved static gravity magnitude indicates accelerometer range/scaling mismatch.",
            )

        if v_rms < 0 or v_rms > 25.0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration RMS",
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
                    sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration RMS",
                    status="SUSPECTED", fault_subtype="STUCK_READING",
                    current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                    diagnostic_evidence=f"Vibration RMS frozen at {v_rms:.4f} while conveyor is running",
                    conclusive_distinction=True,
                    distinction_note="Zero MEMS dynamic variance during motor motion indicates stuck register.",
                )

        if cal_status == "UNSTABLE" or (motor_status == "STOPPED" and vib_status == "UNSAFE_IDLE_VIBRATION"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration RMS",
                status="SUSPECTED", fault_subtype="UNSAFE_IDLE_VIBRATION",
                current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"Unsafe vibration ({v_rms:.3f} m/s^2) or unstable calibration while motor stopped — startup blocked",
                conclusive_distinction=True,
                distinction_note="Distinguished from running mechanical fault; motor startup remains blocked until stationary and stable.",
            )

        if motor_status == "STOPPED" and v_rms > 0.45 and vib_status != "IDLE_DISTURBANCE":
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration RMS",
                status="SUSPECTED", fault_subtype="EXCESSIVE_NOISE_OR_DRIFT",
                current_value=v_rms, last_valid_reading=self._last_valid["MPU6050"],
                diagnostic_evidence=f"High vibration RMS ({v_rms:.3f} m/s^2) reported while motor is stopped",
                conclusive_distinction=has_redundant,
                distinction_note=f"Single {sensor_label} installed; cannot conclusively separate MEMS noise from external structural knock.",
            )

        buf.append(v_rms)
        self._last_valid["MPU6050"] = v_rms
        cal_note = f", cal={cal_status}" if cal_status else ""
        reg_note = f", reg 0x1C={cfg_reg} (±{range_g}g)" if cfg_reg else ""
        dist_suffix = " Idle handling disturbance within safe limit." if vib_status == "IDLE_DISTURBANCE" else "Normal operation."
        return SensorDiagnostic(
            sensor_uid=uid, sensor_type=sensor_label, parameter="Vibration / Acceleration",
            status="HEALTHY", fault_subtype=None, current_value=v_rms,
            last_valid_reading=v_rms,
            diagnostic_evidence=f"Gravity |g|={mag_val:.2f} m/s^2, RMS={v_rms:.3f} m/s^2{reg_note}{cal_note}",
            conclusive_distinction=True,
            distinction_note=dist_suffix,
        )

    def _check_ds18b20_probe(
        self,
        fw_status: str,
        temp: Any,
        motor_status: str,
        probe_idx: int,
        rom_hex: str = "",
    ) -> SensorDiagnostic:
        sensor_key = f"DS18B20_{probe_idx}"
        rom_suffix = f":{rom_hex[-6:]}" if rom_hex else f":0{probe_idx}"
        uid = f"{self.device_id}:{sensor_key}:GPIO4{rom_suffix}"
        param = f"Motor Temperature #{probe_idx}"
        buf = self._buffers[f"temperature_{probe_idx}"]

        if fw_status in ("DISCONNECTED", "INIT_FAILED", "COMM_FAILURE"):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_key, parameter=param,
                status="FAULT", fault_subtype=f"SENSOR_{fw_status}",
                current_value=None, last_valid_reading=self._last_valid.get(sensor_key),
                diagnostic_evidence=f"OneWire ROM probe #{probe_idx} ({rom_hex or 'unassigned'}) reported {fw_status} on GPIO4",
                conclusive_distinction=True,
                distinction_note=f"Unique 64-bit ROM probe #{probe_idx} missing on OneWire bus confirms probe/wiring failure.",
            )

        if not self._is_finite(temp):
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_key, parameter=param,
                status="FAULT", fault_subtype="INVALID_READING",
                current_value=None, last_valid_reading=self._last_valid.get(sensor_key),
                diagnostic_evidence=f"Non-finite temperature reading received from DS18B20 #{probe_idx}",
                conclusive_distinction=True,
                distinction_note="Invalid float indicates bus/CRC error.",
            )

        t = float(temp)
        if abs(t - 85.0) < 0.05 or t <= -55.0 or t > 125.0:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type=sensor_key, parameter=param,
                status="FAULT", fault_subtype="INVALID_RESET_OR_OUT_OF_RANGE",
                current_value=t, last_valid_reading=self._last_valid.get(sensor_key),
                diagnostic_evidence=f"DS18B20 #{probe_idx} reported {t:.2f}°C (85°C power-on reset error or out-of-range [-55, 125]°C)",
                conclusive_distinction=True,
                distinction_note="85.0°C / -127°C / out-of-range values conclusively indicate DS18B20 fault.",
            )

        if len(buf) >= 3:
            delta = abs(t - buf[-1])
            if delta > 7.5:
                return SensorDiagnostic(
                    sensor_uid=uid, sensor_type=sensor_key, parameter=param,
                    status="SUSPECTED", fault_subtype="SUDDEN_SPIKE",
                    current_value=t, last_valid_reading=self._last_valid.get(sensor_key),
                    diagnostic_evidence=f"DS18B20 #{probe_idx} jumped {delta:.2f}°C in single interval ({buf[-1]:.1f}°C -> {t:.1f}°C)",
                    conclusive_distinction=True,
                    distinction_note="Motor thermal mass cannot jump >7.5°C in <1s; indicates OneWire glitch or FDI.",
                )

        buf.append(t)
        self._last_valid[sensor_key] = t
        return SensorDiagnostic(
            sensor_uid=uid, sensor_type=sensor_key, parameter=param,
            status="HEALTHY", fault_subtype=None, current_value=t,
            last_valid_reading=t,
            diagnostic_evidence=f"OneWire ROM {rom_hex or f'#{probe_idx}'} CRC valid",
            conclusive_distinction=True,
            distinction_note="Dual-probe OneWire telemetry nominal.",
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
        vib_rms: float,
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
                diagnostic_evidence=f"A3144 Hall sensor status={fw_status} while commanded RPM={cmd_rpm:.1f}, vibration={vib_rms:.2f} m/s²",
                conclusive_distinction=has_redundant,
                distinction_note="Single RPM sensor installed; zero pulses during vibration may be Hall magnet misalignment or mechanical stall."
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

        # Inconsistent measurement: motor commanded and MPU6050 shows active running vibration,
        # yet Hall reads 0 RPM.
        if motor_status == "RUNNING" and cmd_rpm > 30.0 and r < 1.0 and 0.05 <= vib_rms <= 0.45:
            return SensorDiagnostic(
                sensor_uid=uid, sensor_type="A3144", parameter="Motor Speed (RPM)",
                status="SUSPECTED", fault_subtype="MISSING_PULSES_DURING_MOTION",
                current_value=r, last_valid_reading=self._last_valid["A3144"],
                diagnostic_evidence=(
                    f"A3144 reports {r:.1f} RPM at commanded {cmd_rpm:.1f} RPM while MPU6050 shows normal running vibration ({vib_rms:.2f} m/s²)."
                ),
                conclusive_distinction=has_redundant,
                distinction_note="Single Hall sensor installed; MPU6050 motion evidence suggests Hall misalignment/open wire rather than mechanical jam."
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
