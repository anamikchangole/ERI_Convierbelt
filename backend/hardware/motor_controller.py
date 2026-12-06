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
        "HEARTBEAT",
        "ARM_HARDWARE",
        "START_DEMO",
        "STOP_DEMO",
        "QUERY_DEMO_STATE",
    }

    def __init__(self, serial_manager: SerialManager):
        self.serial = serial_manager
        self.session_id = "OP-SESSION-LOCAL"
        self.last_ack: Optional[Dict[str, Any]] = None
        self.stop_command_issued_at: Optional[float] = None
        self.physical_stop_confirmed: bool = True
        self.physical_stop_confirmed_at: Optional[float] = None
        self.last_known_fault_latched: bool = False
        self.last_known_actual_rpm: float = 0.0
        self.last_known_system_state: str = "STOPPED"
        self.last_known_armed: bool = False

    def update_observed_state(
        self,
        fault_latched: bool,
        actual_rpm: float,
        motor_status: str,
        system_state: Optional[str] = None,
        hardware_armed: Optional[bool] = None,
    ) -> None:
        self.last_known_fault_latched = fault_latched
        self.last_known_actual_rpm = actual_rpm
        if system_state is not None:
            self.last_known_system_state = system_state
        if hardware_armed is not None:
            self.last_known_armed = hardware_armed
        if motor_status == "RUNNING" and actual_rpm > 1.0:
            self.physical_stop_confirmed = False
        elif actual_rpm <= 0.5 and motor_status in ("STOPPED", "FAULT_LATCHED"):
            if not self.physical_stop_confirmed:
                self.physical_stop_confirmed = True
                self.physical_stop_confirmed_at = time.time()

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

        if cmd in ("START_MOTOR", "SET_SPEED"):
            if self.last_known_fault_latched:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "Fault is latched. Authorized RESET_FAULT required before starting motor.",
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
            self.physical_stop_confirmed = self.last_known_actual_rpm <= 0.5

        ack = self.serial.send_command(cmd=cmd, params=params, auth_token=auth_token)
        self.last_ack = ack
        if cmd == "RESET_FAULT" and ack.get("status") == "OK":
            self.last_known_fault_latched = bool(ack.get("fault_latched", False))
        if cmd == "ARM_HARDWARE" and ack.get("status") == "OK":
            self.last_known_armed = bool(params.get("armed", True))
        return {
            "accepted": ack.get("status") == "OK",
            **ack,
            "stop_command_issued_at": self.stop_command_issued_at,
            "physical_stop_confirmed": self.physical_stop_confirmed,
        }
