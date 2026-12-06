from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional


@dataclass
class MechanicalDiagnosis:
    fault_detected: bool
    fault_subtype: str  # e.g. "Motor overload", "Suspected mechanical fault", "Normal"
    affected_component: str
    severity: str  # NONE | LOW | MEDIUM | HIGH | CRITICAL
    corroborating_signals: List[str]
    evidence_summary: str
    recommended_action: str
    requires_shutdown: bool


class MechanicalDiagnostics:
    """Cross-parameter mechanical fault analyzer.
    Requires multi-sensor corroboration before classifying a specific mechanical fault.
    Falls back to 'Suspected mechanical fault' or 'Unknown anomaly' when only one sensor deviates.
    """

    def __init__(self):
        self._temp_history: Deque[float] = deque(maxlen=30)
        self._vib_history: Deque[float] = deque(maxlen=20)
        self._rpm_history: Deque[float] = deque(maxlen=20)
        self._prev_cmd_rpm: float = 0.0
        self._prev_motor_status: str = "STOPPED"
        self._startup_ramp_remaining: int = 0
        self.in_startup_ramp: bool = False

    def reset(self) -> None:
        self._temp_history.clear()
        self._vib_history.clear()
        self._rpm_history.clear()
        self._prev_cmd_rpm = 0.0
        self._prev_motor_status = "STOPPED"
        self._startup_ramp_remaining = 0
        self.in_startup_ramp = False

    def evaluate(
        self,
        telemetry: Dict[str, Any],
        thresholds: Dict[str, float],
        redundant_config: Optional[Dict[str, Any]] = None,
    ) -> MechanicalDiagnosis:
        redundant_config = redundant_config or {}
        has_belt_rpm = bool(redundant_config.get("independent_belt_rpm_sensor", False))

        cmd_rpm = float(telemetry.get("commanded_rpm", 0.0) or 0.0)
        act_rpm = float(telemetry.get("actual_rpm", 0.0) or 0.0)
        temp_avg = float(telemetry.get("temperature", 25.0) or 25.0)
        # Use individual DS18B20 probes for overtemperature protection instead of relying solely on average
        probe_temps = [temp_avg]
        for key in ("temperature_1", "temperature_2"):
            v = telemetry.get(key)
            if v is not None:
                try:
                    probe_temps.append(float(v))
                except (TypeError, ValueError):
                    pass
        temp = max(probe_temps)
        vib = float(telemetry.get("vibration_rms", 0.0) or 0.0)
        ax = float(telemetry.get("acceleration_x", 0.0) or 0.0)
        ay = float(telemetry.get("acceleration_y", 0.0) or 0.0)
        motor_status = str(telemetry.get("motor_status", "STOPPED"))

        self._temp_history.append(temp)
        self._vib_history.append(vib)
        self._rpm_history.append(act_rpm)

        max_temp = float(thresholds.get("max_safe_temp_c", 65.0))
        max_vib = float(thresholds.get("max_safe_vibration_rms", 1.8))

        if motor_status == "STOPPED" and cmd_rpm <= 0.5:
            self._prev_cmd_rpm = cmd_rpm
            self._prev_motor_status = motor_status
            self._startup_ramp_remaining = 0
            self.in_startup_ramp = False
            # Check thermal overheat even while stopped
            if temp >= max_temp:
                return MechanicalDiagnosis(
                    fault_detected=True,
                    fault_subtype="Suspected thermal anomaly",
                    affected_component="12V DC Geared Motor / Winding",
                    severity="HIGH",
                    corroborating_signals=[f"Temperature {temp:.1f}°C >= {max_temp:.1f}°C while stopped"],
                    evidence_summary="Single-parameter high temperature detected while motor is idle.",
                    recommended_action="Inspect motor casing temperature manually and verify DS18B20 probe seating before restart.",
                    requires_shutdown=True,
                )
            return MechanicalDiagnosis(
                fault_detected=False,
                fault_subtype="Normal",
                affected_component="None",
                severity="NONE",
                corroborating_signals=[],
                evidence_summary="Motor stopped within normal idle parameters.",
                recommended_action="None",
                requires_shutdown=False,
            )

        # Compute cross-parameter indicators
        rpm_drop_ratio = (cmd_rpm - act_rpm) / max(cmd_rpm, 1.0) if cmd_rpm > 5.0 else 0.0
        temp_rise = (self._temp_history[-1] - self._temp_history[0]) if len(self._temp_history) >= 10 else 0.0

        rpm_reduced = cmd_rpm > 20.0 and rpm_drop_ratio > 0.18
        rpm_stalled = cmd_rpm > 20.0 and act_rpm < 5.0

        vib_elevated = vib > 0.50
        vib_high = vib >= max_vib * 0.75
        vib_critical = vib >= max_vib

        temp_elevated = temp > (max_temp - 12.0) or temp_rise > 3.0
        temp_critical = temp >= max_temp

        # Allow brief open-loop PWM soft-start ramp from rest without flagging RPM sag
        if cmd_rpm > 5.0 and motor_status == "RUNNING":
            if self._prev_cmd_rpm <= 5.0 or self._prev_motor_status != "RUNNING":
                self._startup_ramp_remaining = 5
            prev_rpm = self._rpm_history[-2] if len(self._rpm_history) >= 2 else 0.0
            ramping_cleanly = (
                self._startup_ramp_remaining > 0
                and act_rpm >= 5.0
                and act_rpm >= prev_rpm - 2.0
                and not vib_elevated
                and not temp_elevated
                and not temp_critical
                and not vib_critical
            )
            if rpm_drop_ratio <= 0.18:
                self._startup_ramp_remaining = 0
                suppress_startup_rpm_sag = False
            elif ramping_cleanly:
                self._startup_ramp_remaining -= 1
                suppress_startup_rpm_sag = True
            else:
                self._startup_ramp_remaining = 0
                suppress_startup_rpm_sag = False
        else:
            self._startup_ramp_remaining = 0
            suppress_startup_rpm_sag = False

        self._prev_cmd_rpm = cmd_rpm
        self._prev_motor_status = motor_status
        self.in_startup_ramp = suppress_startup_rpm_sag

        # Belt slippage (only when independent belt-speed sensor exists)
        if has_belt_rpm and "belt_rpm" in telemetry:
            belt_rpm = float(telemetry.get("belt_rpm", act_rpm) or 0.0)
            if act_rpm > 30.0 and (act_rpm - belt_rpm) / max(act_rpm, 1.0) > 0.20:
                return MechanicalDiagnosis(
                    fault_detected=True,
                    fault_subtype="Belt slippage",
                    affected_component="Conveyor Belt / Drive Roller",
                    severity="HIGH",
                    corroborating_signals=[
                        f"Drive shaft RPM ({act_rpm:.1f}) exceeds independent belt RPM ({belt_rpm:.1f})",
                        f"Dynamic vibration RMS at {vib:.2f} m/s^2",
                    ],
                    evidence_summary="Independent belt-speed sensor confirms belt slipping relative to drive roller.",
                    recommended_action="Stop conveyor, inspect belt tension, drive roller lagging, and belt alignment.",
                    requires_shutdown=True,
                )

        # 1. Conveyor Blockage vs Motor Stall (near-zero RPM + vibration/thermal corroboration)
        if rpm_stalled and (vib_elevated or temp_elevated):
            if vib_high or (abs(ax) + abs(ay) > 0.6):
                return MechanicalDiagnosis(
                    fault_detected=True,
                    fault_subtype="Conveyor blockage",
                    affected_component="Conveyor Belt / Rollers / Drive Train",
                    severity="CRITICAL",
                    corroborating_signals=[
                        f"Actual RPM collapsed to {act_rpm:.1f} vs commanded {cmd_rpm:.1f} RPM",
                        f"Dynamic vibration RMS at {vib:.2f} m/s^2",
                    ],
                    evidence_summary="Simultaneous RPM collapse and high impact/lateral vibration indicate physical belt or roller jam.",
                    recommended_action="Keep motor stopped. Lock out 12V supply, clear obstruction on belt/rollers, and inspect drive train before reset.",
                    requires_shutdown=True,
                )
            return MechanicalDiagnosis(
                fault_detected=True,
                fault_subtype="Motor stall",
                affected_component="12V DC Geared Motor / Gearbox",
                severity="CRITICAL",
                corroborating_signals=[
                    f"Actual RPM {act_rpm:.1f} (<5 RPM) while commanded {cmd_rpm:.1f} RPM",
                    f"Elevated thermal/vibration stress (temp={temp:.1f}°C, vib={vib:.2f} m/s^2)",
                ],
                evidence_summary="Motor shaft stationary despite active PWM command, corroborated by thermal/vibration stress.",
                recommended_action="Disconnect load, inspect gearbox/shaft coupling for binding, and verify motor winding temperature.",
                requires_shutdown=True,
            )

        # 2. Motor Overheating (temperature critical + load/RPM/vibration corroboration)
        if temp_critical and (rpm_reduced or vib_elevated):
            return MechanicalDiagnosis(
                fault_detected=True,
                fault_subtype="Motor overheating",
                affected_component="12V DC Geared Motor",
                severity="CRITICAL",
                corroborating_signals=[
                    f"Motor temperature {temp:.1f}°C exceeded safe limit ({max_temp:.1f}°C)",
                    f"Corroborated by RPM drop={rpm_drop_ratio*100:.0f}% and vibration={vib:.2f} m/s^2",
                ],
                evidence_summary="Thermal overload corroborated by mechanical load stress.",
                recommended_action="Allow motor to cool below 45°C, reduce belt load, and check ventilation/gearbox lubrication.",
                requires_shutdown=True,
            )

        # 3. Motor Overload (reduced RPM + vibration and/or thermal rise)
        if rpm_reduced and vib_elevated and not vib_high:
            signals = [
                f"Actual RPM dropped to {act_rpm:.1f} vs commanded {cmd_rpm:.1f} ({rpm_drop_ratio*100:.1f}% slip/sag)",
                f"Elevated vibration RMS {vib:.2f} m/s^2",
            ]
            if temp_elevated:
                signals.append(f"Rising motor temperature {temp:.1f}°C")
            sev = "CRITICAL" if rpm_drop_ratio > 0.45 else "HIGH"
            return MechanicalDiagnosis(
                fault_detected=True,
                fault_subtype="Motor overload",
                affected_component="12V DC Geared Motor / Drive Roller",
                severity=sev,
                corroborating_signals=signals,
                evidence_summary="Reduced shaft speed combined with elevated vibration indicates excessive mechanical torque load.",
                recommended_action="Reduce payload on conveyor belt, inspect drive roller tension, and clear partial jams.",
                requires_shutdown=True,
            )

        # 4. Suspected Bearing Problems (high vibration + lateral X/Y accel + temp rise)
        lateral_ratio = (abs(ax) + abs(ay)) / max(vib, 0.1)
        if vib_high and (temp_elevated or lateral_ratio > 1.2):
            signals = [
                f"Elevated vibration RMS {vib:.2f} m/s^2",
                f"Lateral acceleration components X={ax:.2f}, Y={ay:.2f} m/s^2",
            ]
            if temp_elevated:
                signals.append(f"Elevated temperature {temp:.1f}°C")
            if len(signals) >= 2 and temp_elevated:
                return MechanicalDiagnosis(
                    fault_detected=True,
                    fault_subtype="Suspected bearing problems",
                    affected_component="Roller Bearings / Motor Shaft Bearing",
                    severity="CRITICAL" if vib_critical else "HIGH",
                    corroborating_signals=signals,
                    evidence_summary="Sustained vibration paired with thermal rise and lateral acceleration suggests bearing wear or misalignment.",
                    recommended_action="Inspect drive and idle roller bearings for play, roughness, or lack of lubrication.",
                    requires_shutdown=vib_critical or temp_critical,
                )

        # 5. Excessive Mechanical Friction (RPM drag + rising temp, low vibration)
        if rpm_reduced and temp_elevated and not vib_high:
            return MechanicalDiagnosis(
                fault_detected=True,
                fault_subtype="Excessive mechanical friction",
                affected_component="Conveyor Belt / Guide Rails / Idle Roller",
                severity="HIGH",
                corroborating_signals=[
                    f"RPM sagged to {act_rpm:.1f} vs commanded {cmd_rpm:.1f} RPM",
                    f"Rising motor temperature {temp:.1f}°C (+{temp_rise:.1f}°C trend)",
                ],
                evidence_summary="Speed drag accompanied by thermal rise without high impact vibration indicates sliding friction.",
                recommended_action="Check belt tracking against side rails, clean belt underside, and lubricate idle roller pivots.",
                requires_shutdown=temp_critical,
            )

        # 6. Suspected Motor Imbalance (high vibration scaling with RPM, nominal temp)
        if vib_high and act_rpm > 40.0 and abs(ax) + abs(ay) > 0.6:
            return MechanicalDiagnosis(
                fault_detected=True,
                fault_subtype="Suspected motor imbalance",
                affected_component="Motor Coupling / Drive Roller",
                severity="CRITICAL" if vib_critical else "MEDIUM",
                corroborating_signals=[
                    f"Vibration RMS {vib:.2f} m/s^2 while rotating at {act_rpm:.1f} RPM",
                    f"Radial acceleration activity X={ax:.2f}, Y={ay:.2f} m/s^2",
                ],
                evidence_summary="Rotational vibration correlated with shaft speed and radial acceleration suggests rotor/coupling imbalance.",
                recommended_action="Inspect motor-to-roller shaft coupler set screws, roller concentricity, and mounting bolts.",
                requires_shutdown=vib_critical,
            )

        # 7. Single-signal safety fallback (NEVER diagnose a specific mechanical fault from 1 sensor alone)
        single_anomalies: List[str] = []
        if temp_critical:
            single_anomalies.append(f"Temperature {temp:.1f}°C >= {max_temp:.1f}°C")
        if vib_critical:
            single_anomalies.append(f"Vibration RMS {vib:.2f} >= {max_vib:.2f} m/s^2")
        if rpm_reduced and not suppress_startup_rpm_sag:
            single_anomalies.append(f"RPM sag ({act_rpm:.1f} vs {cmd_rpm:.1f}) without secondary corroboration")

        if single_anomalies:
            return MechanicalDiagnosis(
                fault_detected=True,
                fault_subtype="Suspected mechanical fault",
                affected_component="Unconfirmed (Single-Sensor Anomaly)",
                severity="HIGH" if (temp_critical or vib_critical) else "MEDIUM",
                corroborating_signals=single_anomalies,
                evidence_summary=(
                    "Only one parameter deviated from nominal limits; hardware evidence is insufficient "
                    "to isolate a specific mechanical subtype without multi-sensor corroboration."
                ),
                recommended_action="Inspect sensor wiring and physically inspect conveyor drive train before resuming.",
                requires_shutdown=(temp_critical or vib_critical),
            )

        return MechanicalDiagnosis(
            fault_detected=False,
            fault_subtype="Normal",
            affected_component="None",
            severity="NONE",
            corroborating_signals=[],
            evidence_summary="All mechanical operating parameters correlated within calibrated limits.",
            recommended_action="None",
            requires_shutdown=False,
        )
