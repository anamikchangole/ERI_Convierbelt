import math
import random
import threading
import time
from typing import Any, Callable, Dict, Optional

from backend.config import settings


SCENARIO_CATALOG = {
    "NORMAL": {
        "label": "Normal Operation",
        "subtypes": [
            {"id": "nominal_run", "label": "Nominal Conveyor Run"},
            {"id": "idle_stopped", "label": "Normal Stopped (Idle)"},
        ],
    },
    "MECHANICAL_FAULT": {
        "label": "Mechanical Fault",
        "subtypes": [
            {"id": "overspeed_above_50", "label": "Overspeed Fault (Gradual Ramp > 50 RPM)"},
            {"id": "motor_overload", "label": "Motor Overload"},
            {"id": "motor_stall", "label": "Motor Stall"},
            {"id": "conveyor_blockage", "label": "Conveyor Blockage"},
            {"id": "bearing_wear", "label": "Suspected Bearing Problems"},
            {"id": "motor_imbalance", "label": "Suspected Motor Imbalance"},
            {"id": "motor_overheating", "label": "Motor Overheating"},
            {"id": "mechanical_friction", "label": "Excessive Mechanical Friction"},
        ],
    },
    "SENSOR_FAULT": {
        "label": "Sensor Fault",
        "subtypes": [
            {"id": "ds18b20_disconnected", "label": "DS18B20 Disconnected / 85°C Reset"},
            {"id": "mpu6050_disconnected", "label": "MPU6050 Disconnected / Zero Vector"},
            {"id": "a3144_missing_pulses", "label": "A3144 Hall Missing Pulses"},
        ],
    },
    "CYBERATTACK": {
        "label": "Cyberattack",
        "subtypes": [
            {"id": "unauthorized_command", "label": "Unauthorized Control Request"},
            {"id": "command_manipulation", "label": "Command Manipulation (HMAC / Overspeed)"},
            {"id": "false_data_injection", "label": "False Data Injection (FDI)"},
            {"id": "replay_attempt", "label": "Replay Attempt (Stale Sequence)"},
            {"id": "dos_flood", "label": "Abnormal Communication Rate (DoS)"},
            {"id": "heartbeat_loss", "label": "Heartbeat Loss (Comm Failure)"},
        ],
    },
}


class SimulationEngine:
    """Isolated ConveyorGuard Simulation Engine.
    Strictly separated from physical ESP32 hardware mode; never issues physical motor
    commands unless an explicit safe HIL mode is activated (disabled here by design).
    """

    def __init__(self, on_telemetry: Callable[[Dict[str, Any], Optional[str]], None]):
        self.on_telemetry = on_telemetry
        self.active: bool = False
        self.scenario: str = "NORMAL"
        self.subtype: str = "nominal_run"
        self.params: Dict[str, Any] = {
            "commanded_rpm": 100.0,
            "load_factor": 1.0,
            "ambient_temp_c": 30.0,
            "vibration_multiplier": 1.0,
            "fault_latched": False,
        }
        self._motor_running: bool = True
        self._sequence: int = 1000
        self._start_time: float = time.time()
        self._current_temp: float = 31.0
        self._sim_ramp_rpm: float = 35.0
        self._cycle_rpm: float = 35.0
        self._cycle_up: bool = True
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

    def start(self, scenario: Optional[str] = None, subtype: Optional[str] = None, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            if scenario:
                self.scenario = scenario
            if subtype:
                self.subtype = subtype
            if params:
                self.params.update(params)
            self._motor_running = self.subtype != "idle_stopped"
            self.params["fault_latched"] = False
            self._current_temp = float(self.params.get("ambient_temp_c", 30.0)) + 1.0
            self._sim_ramp_rpm = min(max(float(self.params.get("commanded_rpm", 35.0)), 30.0), 42.0)
            self._cycle_rpm = 35.0
            self._cycle_up = True
            if not self.active:
                self.active = True
                self._stop_event.clear()
                self._thread = threading.Thread(target=self._run_loop, name="sim-engine", daemon=True)
                self._thread.start()
        return self.get_status()

    def stop(self) -> Dict[str, Any]:
        self.active = False
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        return self.get_status()

    def update_config(
        self,
        scenario: Optional[str] = None,
        subtype: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if scenario:
                self.scenario = scenario
            if subtype:
                self.subtype = subtype
            if params:
                self.params.update(params)
            if self.scenario == "NORMAL" and self.subtype == "idle_stopped":
                self._motor_running = False
            elif self.scenario == "NORMAL" and self.subtype == "nominal_run":
                self._motor_running = True
                self.params["fault_latched"] = False
                self._cycle_rpm = 35.0
                self._cycle_up = True
            elif self.scenario == "MECHANICAL_FAULT":
                self.params["fault_latched"] = False
                self._motor_running = True
                self._sim_ramp_rpm = min(max(float(self.params.get("commanded_rpm", 35.0)), 30.0), 42.0)
        return self.get_status()

    def mark_fixed(self) -> Dict[str, Any]:
        """Clear latched fault and return simulated conveyor to smooth 30-40 RPM Normal Operation."""
        return self.start(
            scenario="NORMAL",
            subtype="nominal_run",
            params={"commanded_rpm": 35.0, "fault_latched": False},
        )

    def reset_fault(self) -> Dict[str, Any]:
        with self._lock:
            self.scenario = "NORMAL"
            self.subtype = "idle_stopped"
            self.params["fault_latched"] = False
            self._motor_running = False
        return self.get_status()

    def start_motor(self, target_rpm: float = 100.0) -> Dict[str, Any]:
        with self._lock:
            if self.params.get("fault_latched"):
                return {"accepted": False, "detail": "Simulation fault latched; reset required first."}
            self.params["commanded_rpm"] = target_rpm
            self.scenario = "NORMAL"
            self.subtype = "nominal_run"
            self._motor_running = True
        return {"accepted": True, "detail": "Simulated motor started."}

    def stop_motor(self) -> Dict[str, Any]:
        with self._lock:
            self._motor_running = False
            self.scenario = "NORMAL"
            self.subtype = "idle_stopped"
        return {"accepted": True, "detail": "Simulated motor stopped."}

    def get_status(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "scenario": self.scenario,
            "subtype": self.subtype,
            "params": dict(self.params),
            "motor_running": self._motor_running,
            "catalog": SCENARIO_CATALOG,
        }

    def step_once(self) -> Dict[str, Any]:
        """Generate a single simulated telemetry frame and identify any cyber trigger."""
        with self._lock:
            self._sequence += 1
            uptime_ms = int((time.time() - self._start_time) * 1000)
            cmd_rpm = float(self.params.get("commanded_rpm", 100.0)) if self._motor_running else 0.0
            load = float(self.params.get("load_factor", 1.0))
            vib_mult = float(self.params.get("vibration_multiplier", 1.0))
            ambient = float(self.params.get("ambient_temp_c", 30.0))

            sh = {"MPU6500": "HEALTHY", "MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "DS18B20_1": "HEALTHY", "DS18B20_2": "HEALTHY", "A3144": "HEALTHY"}
            t1_status = "HEALTHY"
            t2_status = "HEALTHY"
            temp1_val = self._current_temp
            temp2_val = self._current_temp + random.uniform(-0.25, 0.25)
            cyber_trigger: Optional[str] = None
            hb_age_ms = 220

            genuine_fault = False
            fault_reason = "NONE"

            if not self._motor_running and self.scenario == "NORMAL":
                act_rpm = 0.0
                self._current_temp = max(ambient, self._current_temp - 0.08)
                vib = random.uniform(0.01, 0.03)
                ax, ay, az = random.uniform(-0.02, 0.02), random.uniform(-0.02, 0.02), 9.81
                motor_status = "STOPPED"
            else:
                # Baseline running physics; default nominal run smoothly cycles 30 <-> 40 RPM when <= 45 RPM
                if self.scenario == "NORMAL" and cmd_rpm <= 45.0:
                    if self._cycle_up:
                        self._cycle_rpm = min(40.0, self._cycle_rpm + 1.0)
                        if self._cycle_rpm >= 40.0:
                            self._cycle_up = False
                    else:
                        self._cycle_rpm = max(30.0, self._cycle_rpm - 1.0)
                        if self._cycle_rpm <= 30.0:
                            self._cycle_up = True
                    cmd_rpm = self._cycle_rpm
                act_rpm = cmd_rpm * random.uniform(0.97, 0.995)
                self._current_temp = min(42.0, self._current_temp + 0.03)
                vib = (0.06 + 0.0005 * act_rpm) * vib_mult + random.uniform(0.0, 0.02)
                ax = random.uniform(-0.05, 0.05) * vib_mult
                ay = random.uniform(-0.05, 0.05) * vib_mult
                az = 9.81 + random.uniform(-0.04, 0.04)
                motor_status = "RUNNING"

                if self.scenario == "MECHANICAL_FAULT":
                    if self.subtype == "overspeed_above_50" and not self.params.get("fault_latched"):
                        self._sim_ramp_rpm = round(self._sim_ramp_rpm + 3.0, 1)
                        cmd_rpm = self._sim_ramp_rpm
                        act_rpm = round(self._sim_ramp_rpm + random.uniform(0.15, 0.5), 1)
                        if act_rpm > 50.0:
                            vib = (0.58 + 0.005 * (act_rpm - 50.0)) * vib_mult
                            genuine_fault = True
                            fault_reason = "OVERSPEED - RPM ABOVE 50"
                            self.params["fault_latched"] = True
                            motor_status = "FAULT_LATCHED"
                    elif self.subtype == "motor_overload":
                        act_rpm = cmd_rpm * random.uniform(0.55, 0.68)
                        vib = 0.68 * vib_mult + random.uniform(0.0, 0.08)
                        self._current_temp = min(58.0, self._current_temp + 0.25)
                    elif self.subtype == "motor_stall":
                        act_rpm = random.uniform(0.0, 2.0)
                        vib = 0.56 + random.uniform(0.0, 0.08)
                        self._current_temp = max(55.0, min(64.0, self._current_temp + 0.35))
                    elif self.subtype == "conveyor_blockage":
                        act_rpm = 0.0
                        vib = 1.45 * vib_mult + random.uniform(0.0, 0.15)
                        ax, ay = random.uniform(-0.8, 0.8), random.uniform(-0.8, 0.8)
                    elif self.subtype == "bearing_wear":
                        act_rpm = cmd_rpm * random.uniform(0.88, 0.94)
                        vib = 1.55 * vib_mult + random.uniform(0.0, 0.12)
                        ax = 0.72 * math.sin(self._sequence * 0.7)
                        ay = 0.65 * math.cos(self._sequence * 0.7)
                        self._current_temp = max(55.0, min(58.0, self._current_temp + 0.25))
                    elif self.subtype == "motor_imbalance":
                        act_rpm = cmd_rpm * 0.95
                        vib = 1.42 * vib_mult + random.uniform(0.0, 0.08)
                        ax = 0.85 * math.sin(self._sequence * 0.9)
                        ay = 0.85 * math.cos(self._sequence * 0.9)
                    elif self.subtype == "motor_overheating":
                        act_rpm = cmd_rpm * 0.86
                        self._current_temp = max(67.5, self._current_temp + 0.5)
                        vib = 0.55 + random.uniform(0.0, 0.05)
                    elif self.subtype == "mechanical_friction":
                        act_rpm = cmd_rpm * 0.78
                        self._current_temp = max(55.0, self._current_temp + 0.3)
                        vib = 0.34 + random.uniform(0.0, 0.04)

                elif self.scenario == "SENSOR_FAULT":
                    if self.subtype == "ds18b20_disconnected":
                        sh["DS18B20"] = "DISCONNECTED"
                        sh["DS18B20_2"] = "DISCONNECTED"
                        t2_status = "DISCONNECTED"
                        temp2_val = 85.0
                        self._current_temp = 85.0
                    elif self.subtype == "mpu6050_disconnected":
                        sh["MPU6050"] = "DISCONNECTED"
                        sh["MPU6500"] = "DISCONNECTED"
                        ax, ay, az, vib = 0.0, 0.0, 0.0, 0.0
                    elif self.subtype == "a3144_missing_pulses":
                        sh["A3144"] = "STALE"
                        act_rpm = 0.0

                elif self.scenario == "CYBERATTACK":
                    cyber_trigger = self.subtype
                    if self.subtype == "false_data_injection":
                        cmd_rpm = 0.0
                        act_rpm = 95.0
                        motor_status = "STOPPED"
                    elif self.subtype == "heartbeat_loss":
                        hb_age_ms = 6800

            # Auto-stop simulated motor when latched (preserve overspeed reading on trip frame)
            if self.params.get("fault_latched") and not genuine_fault:
                act_rpm = 0.0
                cmd_rpm = 0.0
                vib = 0.02
                motor_status = "FAULT_LATCHED"
                if self.subtype == "overspeed_above_50":
                    genuine_fault = True
                    fault_reason = "OVERSPEED - RPM ABOVE 50"

            if self.scenario != "SENSOR_FAULT" or self.subtype != "ds18b20_disconnected":
                temp1_val = self._current_temp
                temp2_val = self._current_temp + random.uniform(-0.25, 0.25)

            telemetry = {
                "device_id": settings.device_id,
                "sequence": self._sequence,
                "uptime_ms": uptime_ms,
                "commanded_rpm": round(cmd_rpm, 1),
                "actual_rpm": round(max(0.0, act_rpm), 1),
                "motor_current": None,
                "motor_voltage": None,
                "motor_power": None,
                "temperature": round(self._current_temp, 2),
                "temperature_1": round(temp1_val, 2),
                "temperature_2": round(temp2_val, 2),
                "temperature_difference": round(abs(temp1_val - temp2_val), 2),
                "temperature_1_status": t1_status,
                "temperature_2_status": t2_status,
                "vibration_rms": round(max(0.0, vib), 3),
                "acceleration_x": round(ax, 3),
                "acceleration_y": round(ay, 3),
                "acceleration_z": round(az, 3),
                "mpu_who_am_i": "0x70",
                "pwm_duty": int(min(100, max(0, round((cmd_rpm / settings.max_safe_rpm) * 100)))) if motor_status == "RUNNING" else 0,
                "motor_status": motor_status,
                "system_state": "FAULT_LATCHED" if motor_status == "FAULT_LATCHED" else ("NORMAL_RUNNING" if motor_status == "RUNNING" else "STOPPED"),
                "sensor_health": sh,
                "fault_latched": bool(self.params.get("fault_latched", False)),
                "genuine_fault_active": genuine_fault,
                "fault_reason": fault_reason,
                "heartbeat_age_ms": hb_age_ms,
            }
            return {"telemetry": telemetry, "cyber_trigger": cyber_trigger}

    def _run_loop(self) -> None:
        while not self._stop_event.is_set() and self.active:
            step_data = self.step_once()
            self.on_telemetry(step_data["telemetry"], step_data["cyber_trigger"])
            # Latch simulation motor immediately for instant faults, or once overspeed > 50 trips
            if self.scenario in ("MECHANICAL_FAULT", "SENSOR_FAULT", "CYBERATTACK") and self.subtype not in ("idle_stopped",):
                with self._lock:
                    if self.subtype == "overspeed_above_50":
                        if self.params.get("fault_latched"):
                            self._motor_running = False
                    elif self.scenario != "NORMAL":
                        self.params["fault_latched"] = True
                        self._motor_running = False
            time.sleep(0.5)
