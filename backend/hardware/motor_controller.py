import time
from typing import Any, Dict, Optional

from backend.config import settings
from backend.hardware.serial_manager import SerialManager


class MotorController:
    """Safe command gateway for physical ESP32 conveyor motor control.
    Enforces operating limits, latched-fault interlocks, and distinguishes
    stop-command dispatch from physical motor stoppage confirmation (RPM == 0).
    """

    ALLOWLISTED_COMMANDS = {
        "START_MOTOR",
        "STOP_MOTOR",
        "SET_SPEED",
        "RESET_FAULT",
        "EMERGENCY_FAULT",
        "SET_CALIBRATION",
        "SET_OPERATING_MODE",
        "START_OUTPUT_DIAGNOSTIC",
        "HEARTBEAT",
        "ARM_HARDWARE",
        "START_DEMO",
        "STOP_DEMO",
        "QUERY_DEMO_STATE",
        "ACK_OFFLINE_INCIDENT",
        "SYNC_OFFLINE_INCIDENTS",
    }

    def __init__(self, serial_manager: SerialManager):
        self.serial = serial_manager
        self.session_id = "OP-SESSION-LOCAL"
        self.last_ack: Optional[Dict[str, Any]] = None
        self.stop_command_issued_at: Optional[float] = None
        self.physical_stop_confirmed: bool = False
        self.motor_output_disabled: bool = True
        self.zero_measured_rpm: bool = True
        self.hall_operation_established: bool = False
        self.hall_sensor_verified: bool = False
        self.physical_stop_confirmed_at: Optional[float] = None
        self.last_known_fault_latched: bool = False
        self.last_known_actual_rpm: float = 0.0
        self.last_known_system_state: str = "STOPPED"
        self.last_known_armed: bool = False
        self.last_known_operating_mode: str = "STANDALONE"
        self.last_known_standalone_enabled: bool = False
        self.operating_mode_confirmed: bool = False

    def update_observed_state(
        self,
        fault_latched: bool,
        actual_rpm: float,
        motor_status: str,
        system_state: Optional[str] = None,
        hardware_armed: Optional[bool] = None,
        pwm_duty: int = 0,
        commanded_rpm: float = 0.0,
        hall_operation_established: Optional[bool] = None,
        hall_status: str = "HEALTHY",
        hall_pulse_count: int = 0,
        operating_mode: Optional[str] = None,
        standalone_enabled: Optional[bool] = None,
    ) -> None:
        self.last_known_fault_latched = fault_latched
        self.last_known_actual_rpm = actual_rpm
        if system_state is not None:
            self.last_known_system_state = system_state
        if hardware_armed is not None:
            self.last_known_armed = hardware_armed
        if operating_mode is not None:
            self.last_known_operating_mode = str(operating_mode).upper()
            self.operating_mode_confirmed = True
        if standalone_enabled is not None:
            self.last_known_standalone_enabled = bool(standalone_enabled)

        if hall_status != "HEALTHY":
            self.hall_operation_established = False
        elif hall_operation_established is True or hall_pulse_count >= 2 or (actual_rpm > 1.0 and hall_status == "HEALTHY"):
            self.hall_operation_established = True
        elif hall_operation_established is False and hall_pulse_count < 2 and actual_rpm <= 1.0:
            self.hall_operation_established = False

        self.motor_output_disabled = (motor_status in ("STOPPED", "FAULT_LATCHED")) and pwm_duty == 0 and commanded_rpm <= 0.5
        self.zero_measured_rpm = actual_rpm <= 0.5
        self.hall_sensor_verified = self.hall_operation_established and (hall_status == "HEALTHY")

        if motor_status == "RUNNING" and actual_rpm > 1.0:
            self.physical_stop_confirmed = False
        elif self.motor_output_disabled and self.zero_measured_rpm and self.hall_sensor_verified:
            if not self.physical_stop_confirmed:
                self.physical_stop_confirmed = True
                self.physical_stop_confirmed_at = time.time()
        else:
            self.physical_stop_confirmed = False

    def validate_and_execute(
        self,
        cmd: str,
        params: Optional[Dict[str, Any]] = None,
        max_safe_rpm: float = settings.max_safe_rpm,
        min_safe_rpm: float = settings.min_safe_rpm,
        auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        params = params or {}

        if cmd not in self.ALLOWLISTED_COMMANDS:
            return {
                "accepted": False,
                "status": "REJECTED",
                "detail": f"Command '{cmd}' is not in the allowlist",
            }

        if not self.serial.is_connected:
            return {
                "accepted": False,
                "status": "DISCONNECTED",
                "detail": "Cannot execute motor command while ESP32 is disconnected",
            }

        if cmd == "START_DEMO" or (cmd == "ARM_HARDWARE" and bool(params.get("armed", True))):
            if self.operating_mode_confirmed and self.last_known_operating_mode == "STANDALONE":
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "ESP32 is in STANDALONE mode. Switch operating_mode to WEBSITE_CONTROLLED first.",
                }

        if cmd == "SET_OPERATING_MODE":
            op_mode = str(params.get("operating_mode", "")).upper()
            if op_mode not in ("STANDALONE", "WEBSITE_CONTROLLED"):
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": f"Invalid operating_mode '{op_mode}'. Must be STANDALONE or WEBSITE_CONTROLLED.",
                }
            params["operating_mode"] = op_mode

        if cmd == "START_OUTPUT_DIAGNOSTIC":
            if self.last_known_fault_latched:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "Fault is latched. Authorized RESET_FAULT required before running output diagnostic.",
                }
            in_standalone = self.operating_mode_confirmed and self.last_known_operating_mode == "STANDALONE"
            if not in_standalone and not self.last_known_armed:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "Hardware is not armed. Explicit ARM_HARDWARE required before diagnostic in WEBSITE_CONTROLLED mode.",
                }
            diag_mode = str(params.get("mode", "DIGITAL_FULL")).upper()
            if diag_mode not in ("DIGITAL_FULL", "PWM"):
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": f"Invalid diagnostic mode '{diag_mode}'. Expected DIGITAL_FULL or PWM.",
                }
            dur_ms = int(params.get("duration_ms", 2500))
            if dur_ms < 500 or dur_ms > 3000:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": f"Diagnostic duration {dur_ms} ms outside bounded safety limit [500, 3000].",
                }
            params["mode"] = diag_mode
            params["duration_ms"] = dur_ms

        if cmd in ("START_MOTOR", "SET_SPEED"):
            if self.last_known_fault_latched:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "Fault is latched. Authorized RESET_FAULT required before starting motor.",
                }
            in_standalone = self.operating_mode_confirmed and self.last_known_operating_mode == "STANDALONE"
            if cmd == "START_MOTOR" and not in_standalone and not self.last_known_armed:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "Hardware is not armed. Explicit ARM_HARDWARE required before START_MOTOR.",
                }
            target_rpm = float(params.get("target_rpm", 0))
            if target_rpm < min_safe_rpm or target_rpm > max_safe_rpm:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": f"Target RPM {target_rpm} outside safe range [{min_safe_rpm}, {max_safe_rpm}]",
                }

        if cmd in ("STOP_MOTOR", "EMERGENCY_FAULT", "STOP_DEMO"):
            self.stop_command_issued_at = time.time()
            self.physical_stop_confirmed = (
                self.last_known_actual_rpm <= 0.5 and self.hall_sensor_verified
            )

        ack = self.serial.send_command(cmd=cmd, params=params, auth_token=auth_token)
        self.last_ack = ack
        if cmd == "RESET_FAULT" and ack.get("status") == "OK":
            self.last_known_fault_latched = bool(ack.get("fault_latched", False))
        if cmd == "ARM_HARDWARE" and ack.get("status") == "OK":
            self.last_known_armed = bool(params.get("armed", True))
        if cmd == "SET_OPERATING_MODE" and ack.get("status") == "OK":
            self.last_known_operating_mode = str(params.get("operating_mode", "STANDALONE")).upper()
            self.operating_mode_confirmed = True
            self.last_known_armed = False
            self.last_known_standalone_enabled = False
        return {
            "accepted": ack.get("status") == "OK",
            **ack,
            "stop_command_issued_at": self.stop_command_issued_at,
            "physical_stop_confirmed": self.physical_stop_confirmed,
        }
