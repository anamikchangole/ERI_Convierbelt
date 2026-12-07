import asyncio
import csv
import io
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from backend.config import settings
from backend.cybersecurity.auth import (
    authenticate_credentials,
    create_access_token,
    verify_access_token,
)
from backend.database.models import Incident, coerce_utc, utcnow
from backend.database.session import db_session, get_database, get_db
from backend.diagnostics.safety_engine import SafetyEngine
from backend.hardware.hardware_demo import HardwareDemoCoordinator
from backend.hardware.motor_controller import MotorController
from backend.hardware.mqtt_transport import MqttTlsTransport
from backend.hardware.serial_manager import SerialManager
from backend.ml.dataset_generator import append_hardware_observation
from backend.ml.features import extract_feature_vector
from backend.ml.trainer import train_models
from backend.simulation.simulator import SimulationEngine


# --- Pydantic Request Schemas ---
class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class ConnectRequest(BaseModel):
    port: Optional[str] = "AUTO"
    baud_rate: int = 115200


class HardwareArmRequest(BaseModel):
    armed: bool = True
    auth_token: Optional[str] = None


class OperatingModeRequest(BaseModel):
    operating_mode: str = "STANDALONE"  # STANDALONE | WEBSITE_CONTROLLED
    auth_token: Optional[str] = None


class OutputDiagnosticRequest(BaseModel):
    mode: str = "DIGITAL_FULL"  # DIGITAL_FULL | PWM
    duration_ms: int = Field(default=2500, ge=500, le=3000)
    auth_token: Optional[str] = None


class MotorCommandRequest(BaseModel):
    cmd: str
    target_rpm: Optional[float] = None
    auth_token: Optional[str] = None
    session_id: str = "UI-OPERATOR-01"
    seq: Optional[int] = None
    hmac_signature: Optional[str] = None
    mode: str = "HARDWARE"  # HARDWARE | SIMULATION


class IncidentResolveRequest(BaseModel):
    resolution_status: str = "RESOLVED"  # ACKNOWLEDGED | RESOLVED
    resolution_notes: str = "Operator verified and resolved."


class SimulationRequest(BaseModel):
    scenario: Optional[str] = None
    subtype: Optional[str] = None
    params: Optional[Dict[str, Any]] = None
    mode: str = "SIMULATION"  # SIMULATION | HARDWARE_DEMO
    arm_hardware: bool = False
    scenario_run_id: Optional[str] = None
    auth_token: Optional[str] = None


class CalibrationUpdateRequest(BaseModel):
    hall_pulses_per_rev: int = Field(ge=1, le=64)
    max_safe_rpm: float = Field(ge=20.0, le=500.0)
    min_safe_rpm: float = Field(ge=5.0, le=100.0)
    max_safe_temp_c: float = Field(gt=25.0, le=120.0)
    max_safe_vibration_rms: float = Field(gt=0.1, le=20.0)
    heartbeat_timeout_sec: float = Field(ge=1.0, le=60.0)
    buzzer_active_high: Optional[bool] = None
    demo_speed_reduction_factor: Optional[float] = Field(default=None, ge=0.30, le=0.90)
    min_start_duty_pct: int = Field(default=85, ge=25, le=95)
    kickstart_duration_ms: int = Field(default=600, ge=0, le=1000)
    min_running_duty_pct: int = Field(default=50, ge=20, le=85)
    max_running_duty_pct: int = Field(default=95, ge=40, le=100)
    standalone_target_rpm: float = Field(default=120.0, ge=20.0, le=250.0)
    relearn_roms: bool = False
    redundant_sensors_json: Dict[str, Any] = Field(default_factory=dict)


class LabelObservationRequest(BaseModel):
    reading_id: int
    label: str
    run_id: Optional[str] = None


class SimulatorActionRequest(BaseModel):
    action: str  # NORMAL | MECHANICAL_FAULT | MARK_FIXED
    mode: str = "SIMULATION"  # SIMULATION | HARDWARE_DEMO


class TelemetryIngestRequest(BaseModel):
    device_id: str = settings.device_id
    source_mode: str = "HARDWARE"
    sequence: int = 0
    commanded_rpm: float = 0.0
    actual_rpm: float = 0.0
    temperature: Optional[float] = None
    temperature_1: Optional[float] = None
    temperature_2: Optional[float] = None
    temperature_difference: Optional[float] = None
    temperature_1_status: Optional[str] = None
    temperature_2_status: Optional[str] = None
    motor_current: Optional[float] = None
    motor_voltage: Optional[float] = None
    motor_power: Optional[float] = None
    mpu_who_am_i: Optional[str] = None
    mpu_accel_range_g: Optional[int] = None
    mpu_accel_config_reg: Optional[str] = None
    mpu_pwr_mgmt_1_reg: Optional[str] = None
    mpu_config_valid: Optional[bool] = None
    mpu_reset_detected: Optional[bool] = None
    mpu_reset_count: Optional[int] = None
    mpu_cal_status: Optional[str] = None
    mpu_gravity_baseline: Optional[float] = None
    vibration_rms: float = 0.0
    vibration_status: Optional[str] = None
    acceleration_x: float = 0.0
    acceleration_y: float = 0.0
    acceleration_z: float = 9.81
    accel_magnitude: Optional[float] = None
    raw_accel_x: Optional[int] = None
    raw_accel_y: Optional[int] = None
    raw_accel_z: Optional[int] = None
    pwm_duty: int = 0
    calculated_pwm_duty: Optional[int] = None
    applied_pwm_duty: Optional[int] = None
    pwm_initialized: Optional[bool] = None
    drive_output_mode: Optional[str] = None
    ledc_actual_freq_hz: Optional[int] = None
    ledc_read_duty_raw: Optional[int] = None
    lpwm_state: Optional[bool] = None
    diag_active: Optional[bool] = None
    r_en_state: Optional[bool] = None
    l_en_state: Optional[bool] = None
    motor_start_requested: Optional[bool] = None
    motor_start_accepted: Optional[bool] = None
    motor_shutdown_reason: Optional[str] = None
    last_ack_cmd_id: Optional[str] = None
    last_ack_status: Optional[str] = None
    last_ack_detail: Optional[str] = None
    hall_pulse_count: int = 0
    hall_pin_state: Optional[bool] = None
    hall_last_pulse_age_ms: Optional[int] = None
    last_run_hall_delta: Optional[int] = None
    last_run_max_rpm: Optional[float] = None
    last_run_peak_vib: Optional[float] = None
    last_diag_conclusion: Optional[str] = None
    hall_operation_established: Optional[bool] = None
    motor_status: Optional[str] = None
    system_state: Optional[str] = None
    operating_mode: Optional[str] = None
    standalone_enabled: Optional[bool] = None
    standalone_target_rpm: Optional[float] = None
    armed: Optional[bool] = None
    fault_latched: bool = False
    genuine_fault_active: bool = False
    fault_reason: Optional[str] = None
    sensor_health: Optional[Dict[str, str]] = None
    heartbeat_age_ms: int = 200
    offline_incidents_pending: Optional[int] = None
    offline_incidents_total: Optional[int] = None
    offline_storage_ready: Optional[bool] = None
    auth_token: Optional[str] = None


class WebSocketHub:
    def __init__(self):
        self.clients: Set[WebSocket] = set()
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    def broadcast_threadsafe(self, payload: Dict[str, Any]) -> None:
        if not self.loop or not self.clients:
            return
        asyncio.run_coroutine_threadsafe(self._broadcast(payload), self.loop)

    async def _broadcast(self, payload: Dict[str, Any]) -> None:
        dead: List[WebSocket] = []
        for client in list(self.clients):
            try:
                await client.send_json(payload)
            except Exception:
                dead.append(client)
        for d in dead:
            self.clients.discard(d)


class RuntimeContainer:
    """Holds singleton hardware, diagnostic, simulation, and WS runtime services."""

    def __init__(self):
        self.ws_hub = WebSocketHub()
        self._offline_sync_lock = threading.Lock()
        self.serial_manager = SerialManager(
            on_telemetry=self._handle_hardware_telemetry,
            on_boot=self._handle_esp32_boot,
            on_offline_incident=self._handle_offline_incident,
            on_diagnostic_event=self._handle_diagnostic_event,
        )
        self.motor_controller = MotorController(self.serial_manager)
        self.safety_engine = SafetyEngine(self.motor_controller)
        self.hardware_demo = HardwareDemoCoordinator(
            self.motor_controller, self.safety_engine.ids_monitor
        )
        self.simulator = SimulationEngine(on_telemetry=self._handle_sim_telemetry)
        self.mqtt_transport = MqttTlsTransport(on_telemetry=self._handle_hardware_telemetry)
        self._cmd_seq_counter = 0
        self._wifi_lock = threading.Lock()
        self.last_wifi_telemetry_at: Optional[float] = None
        self.last_wifi_device_id: str = settings.device_id
        self.wifi_scenario: str = "NORMAL"
        self.wifi_pending_command: Optional[Dict[str, Any]] = None
        self.wifi_last_cmd_ack: Optional[Dict[str, Any]] = None

    def record_wifi_heartbeat(
        self,
        device_id: str,
        ack_cmd_id: Optional[str] = None,
        ack_status: Optional[str] = None,
        ack_detail: Optional[str] = None,
    ) -> None:
        with self._wifi_lock:
            self.last_wifi_telemetry_at = time.monotonic()
            self.last_wifi_device_id = device_id or settings.device_id
            if ack_cmd_id and self.wifi_pending_command and self.wifi_pending_command.get("cmd_id") == ack_cmd_id:
                self.wifi_last_cmd_ack = {
                    "cmd_id": ack_cmd_id,
                    "cmd": self.wifi_pending_command.get("cmd"),
                    "status": ack_status or "APPLIED",
                    "detail": ack_detail or "Acknowledged over Wi-Fi",
                    "timestamp": utcnow().isoformat(),
                }
                self.wifi_pending_command = None

    def is_wifi_connected(self, max_age_sec: float = 30.0) -> bool:
        with self._wifi_lock:
            if self.last_wifi_telemetry_at is None:
                return False
            return (time.monotonic() - self.last_wifi_telemetry_at) <= max_age_sec

    def enqueue_wifi_command(
        self,
        cmd: str,
        params: Optional[Dict[str, Any]] = None,
        scenario: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._wifi_lock:
            cmd_obj = {
                "cmd_id": f"WCMD-{uuid.uuid4().hex[:8].upper()}",
                "cmd": cmd,
                "params": params or {},
                "created_at": utcnow().isoformat(),
            }
            self.wifi_pending_command = cmd_obj
            if scenario:
                self.wifi_scenario = scenario
            return dict(cmd_obj)

    def peek_wifi_command(self, device_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._wifi_lock:
            if not self.wifi_pending_command:
                return None
            if device_id and self.last_wifi_device_id and device_id != self.last_wifi_device_id:
                return None
            return dict(self.wifi_pending_command)

    def ack_wifi_command(
        self,
        cmd_id: Optional[str],
        status: str = "APPLIED",
        detail: str = "Acknowledged via command poll",
    ) -> None:
        if not cmd_id:
            return
        with self._wifi_lock:
            if self.wifi_pending_command and self.wifi_pending_command.get("cmd_id") == cmd_id:
                self.wifi_last_cmd_ack = {
                    "cmd_id": cmd_id,
                    "cmd": self.wifi_pending_command.get("cmd"),
                    "status": status,
                    "detail": detail,
                    "timestamp": utcnow().isoformat(),
                }
                self.wifi_pending_command = None

    def next_seq(self) -> int:
        self._cmd_seq_counter += 1
        return self._cmd_seq_counter

    def _handle_esp32_boot(self, boot_packet: Dict[str, Any]) -> None:
        self.motor_controller.update_observed_state(
            fault_latched=bool(boot_packet.get("fault_latched", False)),
            actual_rpm=0.0,
            motor_status="STOPPED",
            system_state=str(boot_packet.get("system_state") or "STOPPED"),
            hardware_armed=bool(boot_packet.get("armed", False)),
            operating_mode=boot_packet.get("operating_mode"),
            standalone_enabled=boot_packet.get("standalone_enabled"),
        )
        try:
            with db_session() as db:
                self.hardware_demo.on_esp32_boot(db=db)
        except Exception:
            self.hardware_demo.on_esp32_boot(db=None)
        if self.safety_engine.latest_state:
            self.safety_engine.latest_state["system_state"] = str(boot_packet.get("system_state") or "STOPPED")
            self.safety_engine.latest_state["operating_mode"] = self.motor_controller.last_known_operating_mode
            self.safety_engine.latest_state["standalone_enabled"] = self.motor_controller.last_known_standalone_enabled
            self.safety_engine.latest_state["hardware_armed"] = bool(boot_packet.get("armed", False))
            self.safety_engine.latest_state["hardware_demo"] = self.hardware_demo.get_status()
            self.ws_hub.broadcast_threadsafe(self.safety_engine.latest_state)

    def _handle_hardware_telemetry(self, telemetry: Dict[str, Any]) -> None:
        # Hardware telemetry always enters as HARDWARE mode
        try:
            with db_session() as db:
                self.hardware_demo.on_hardware_telemetry(telemetry, db=db)
        except Exception:
            self.hardware_demo.on_hardware_telemetry(telemetry, db=None)
        demo_ctx = self.hardware_demo.get_runtime_context()
        state = self.safety_engine.process_telemetry(
            telemetry, source_mode="HARDWARE", hardware_demo_ctx=demo_ctx
        )
        active_inc = state.get("active_incident")
        if active_inc and demo_ctx:
            self.hardware_demo.register_incident(active_inc["incident_id"], demo_ctx.get("scenario_run_id"))
        state["hardware_demo"] = self.hardware_demo.get_status()
        state["command_acknowledgement"] = self.hardware_demo.last_ack or self.serial_manager.last_ack
        self.ws_hub.broadcast_threadsafe(state)

    def _handle_offline_incident(self, packet: Dict[str, Any]) -> None:
        with self._offline_sync_lock:
            result = self.safety_engine.process_offline_incident(packet, source_mode="HARDWARE")
            if result.get("status") in ("synced", "duplicate_acknowledged"):
                self.serial_manager.send_command(
                    "ACK_OFFLINE_INCIDENT",
                    params={"offline_incident_id": result["offline_incident_id"]},
                    wait_for_ack=True,
                )
            if result.get("created") and self.safety_engine.latest_state:
                self.ws_hub.broadcast_threadsafe(self.safety_engine.latest_state)

    def _handle_diagnostic_event(self, packet: Dict[str, Any]) -> None:
        pkt_type = packet.get("type")
        if pkt_type == "startup_diagnostic":
            self.safety_engine.last_startup_diagnostic = packet
        elif pkt_type == "diagnostic_report":
            self.safety_engine.last_output_diagnostic = packet
        if self.safety_engine.latest_state:
            msd = self.safety_engine.latest_state.setdefault("motor_startup_diagnostics", {})
            msd["last_startup_diagnostic"] = self.safety_engine.last_startup_diagnostic
            msd["last_output_diagnostic"] = self.safety_engine.last_output_diagnostic
            self.ws_hub.broadcast_threadsafe(self.safety_engine.latest_state)

    def _handle_sim_telemetry(self, telemetry: Dict[str, Any], cyber_trigger: Optional[str]) -> None:
        state = self.safety_engine.process_telemetry(
            telemetry, source_mode="SIMULATION", simulated_attack=cyber_trigger
        )
        self.ws_hub.broadcast_threadsafe(state)


_PUBLIC_API_PATHS = {"/api/health", "/api/auth/login"}


def _extract_token(auth_header: Optional[str], query_token: Optional[str]) -> Optional[str]:
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header.split(" ", 1)[1].strip()
    return query_token


def require_auth_if_enforced(request: Request) -> None:
    if not settings.auth_enforce_api or request.url.path in _PUBLIC_API_PATHS:
        return
    token = _extract_token(request.headers.get("authorization"), request.query_params.get("token"))
    if not verify_access_token(token):
        raise HTTPException(status_code=401, detail="Authentication required")


runtime = RuntimeContainer()
router = APIRouter(prefix="/api", dependencies=[Depends(require_auth_if_enforced)])
ws_router = APIRouter()


@router.post("/auth/login")
def login(req: LoginRequest):
    if not authenticate_credentials(req.username, req.password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    username = req.username.strip()
    token, expires_at = create_access_token(username)
    return {
        "token": token,
        "username": username,
        "role": "Operator",
        "expires_at": expires_at,
    }


@router.get("/auth/verify")
def verify_session(request: Request):
    token = _extract_token(request.headers.get("authorization"), request.query_params.get("token"))
    claims = verify_access_token(token)
    if not claims:
        raise HTTPException(status_code=401, detail="Session expired or invalid")
    return {
        "authenticated": True,
        "username": claims.get("sub", settings.auth_username),
        "role": claims.get("role", "Operator"),
        "expires_at": claims.get("exp"),
    }


@router.get("/health")
def health_check(db: Database = Depends(get_db)):
    db_ok = False
    try:
        db.command("ping")
        db_ok = True
    except Exception:
        db_ok = False
    return {
        "status": "ok",
        "app": settings.app_name,
        "database": "mongodb",
        "db_name": settings.mongo_db_name,
        "db_connected": db_ok,
        "ml_loaded": runtime.safety_engine.ml_predictor.loaded,
        "serial_connected": runtime.serial_manager.is_connected,
        "simulation_active": runtime.simulator.active,
        "mqtt_enabled": settings.mqtt_enabled,
        "mqtt_connected": runtime.mqtt_transport.connected,
    }


@router.get("/state")
def get_live_state(db: Database = Depends(get_db)):
    state = dict(runtime.safety_engine.sync_from_db(db) or {})
    wifi_conn = runtime.is_wifi_connected()
    hw_status = {
        **runtime.serial_manager.get_status(),
        "wifi_connected": wifi_conn,
        "wifi_scenario": runtime.wifi_scenario,
        "wifi_last_ack": runtime.wifi_last_cmd_ack,
    }
    hw_demo_status = {
        **runtime.hardware_demo.get_status(),
        "wifi_connected": wifi_conn,
        "wifi_scenario": runtime.wifi_scenario,
    }
    last_ack = runtime.wifi_last_cmd_ack or runtime.hardware_demo.last_ack or runtime.serial_manager.last_ack
    if state:
        state["hardware_demo"] = hw_demo_status
        state["hardware_connection"] = hw_status
        state["command_acknowledgement"] = last_ack
    total_incidents = db["incidents"].count_documents({})
    open_incidents = db["incidents"].count_documents({"resolution_status": "OPEN"})
    return {
        "live": state,
        "hardware": hw_status,
        "hardware_demo": hw_demo_status,
        "command_acknowledgement": last_ack,
        "simulation": runtime.simulator.get_status(),
        "ml_metadata": runtime.safety_engine.ml_predictor.metadata,
        "counts": {
            "total_incidents": total_incidents,
            "open_incidents": open_incidents,
            "total_security_events": db["security_events"].count_documents({}),
            "total_reports": db["reports"].count_documents({}),
        },
    }


# --- Hardware Connection Endpoints ---
@router.get("/hardware/ports")
def list_serial_ports():
    return {
        "ports": SerialManager.discover_ports(),
        "status": runtime.serial_manager.get_status(),
    }


@router.post("/hardware/connect")
def connect_serial(req: ConnectRequest):
    if runtime.simulator.active:
        runtime.simulator.stop()
    res = runtime.serial_manager.connect(port=req.port, baud_rate=req.baud_rate)
    return {**res, "status": runtime.serial_manager.get_status()}


@router.post("/hardware/disconnect")
def disconnect_serial():
    runtime.serial_manager.disconnect()
    return {"connected": False, "status": runtime.serial_manager.get_status()}


@router.post("/hardware/arm")
def arm_hardware(req: HardwareArmRequest, request: Request, db: Database = Depends(get_db)):
    # Enforce operator authorization: require valid Bearer JWT OR explicit local session token;
    # unauthorized remote callers (or invalid auth_token) are blocked by IDS and logged.
    client_host = request.client.host if request.client else ""
    is_local_origin = client_host in ("127.0.0.1", "::1", "localhost", "testclient") and not request.headers.get("x-forwarded-for")
    bearer = _extract_token(request.headers.get("authorization"), None)
    has_valid_jwt = bool(bearer and verify_access_token(bearer))

    if req.auth_token is not None:
        token = req.auth_token
    elif has_valid_jwt or is_local_origin:
        token = settings.operator_session_token
    else:
        token = ""  # Unauthorized remote attempt without operator credentials

    cmd_id = f"CMD-{uuid.uuid4().hex[:10].upper()}"
    seq = runtime.next_seq()
    verdict = runtime.safety_engine.ids_monitor.inspect_incoming_command({
        "cmd_id": cmd_id,
        "cmd": "ARM_HARDWARE",
        "auth_token": token,
        "session_id": "REMOTE-ARM" if not is_local_origin else "UI-OPERATOR-01",
        "seq": seq,
        "params": {"armed": req.armed},
    })
    if verdict.detected:
        db["security_events"].insert_one({
            "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
            "device_id": settings.device_id,
            "timestamp": utcnow(),
            "source_mode": "HARDWARE",
            "attack_type": verdict.attack_type,
            "classification": verdict.classification,
            "severity": verdict.severity,
            "blocked": True,
            "source_actor": client_host or "UNKNOWN_REMOTE",
            "description": f"Unauthorized hardware arming rejected: {verdict.description}",
            "evidence_json": verdict.evidence,
        })
        return {
            "accepted": False,
            "blocked_by_ids": True,
            "cmd_id": cmd_id,
            "status": "BLOCKED_BY_IDS",
            "detail": verdict.description,
            "hardware_demo": runtime.hardware_demo.get_status(),
        }

    res = runtime.hardware_demo.arm_hardware(
        armed=req.armed,
        latest_state=runtime.safety_engine.latest_state or None,
        auth_token=token,
    )
    db["command_logs"].insert_one(
        {
            "cmd_id": res.get("cmd_id") or cmd_id,
            "device_id": settings.device_id,
            "session_id": "UI-OPERATOR-01",
            "sequence": seq,
            "command": "ARM_HARDWARE",
            "params_json": {"armed": req.armed},
            "source_mode": "HARDWARE",
            "auth_verified": True,
            "ack_status": res.get("status", "UNKNOWN"),
            "ack_detail": res.get("detail", ""),
            "latency_ms": res.get("latency_ms", 0.0),
            "timestamp": utcnow(),
        }
    )
    if runtime.safety_engine.latest_state:
        runtime.safety_engine.latest_state["hardware_armed"] = runtime.motor_controller.last_known_armed
        runtime.safety_engine.latest_state["command_acknowledgement"] = res
        runtime.safety_engine.latest_state["hardware_demo"] = runtime.hardware_demo.get_status()
        runtime.ws_hub.broadcast_threadsafe(runtime.safety_engine.latest_state)
    return {**res, "hardware_demo": runtime.hardware_demo.get_status()}


@router.post("/hardware/mode")
def set_operating_mode(req: OperatingModeRequest, request: Request, db: Database = Depends(get_db)):
    op_mode = (req.operating_mode or "").upper().strip()
    if op_mode not in ("STANDALONE", "WEBSITE_CONTROLLED"):
        raise HTTPException(status_code=422, detail="operating_mode must be STANDALONE or WEBSITE_CONTROLLED")

    client_host = request.client.host if request.client else ""
    is_local_origin = client_host in ("127.0.0.1", "::1", "localhost", "testclient") and not request.headers.get("x-forwarded-for")
    bearer = _extract_token(request.headers.get("authorization"), None)
    has_valid_jwt = bool(bearer and verify_access_token(bearer))

    if req.auth_token is not None:
        token = req.auth_token
    elif has_valid_jwt or is_local_origin:
        token = settings.operator_session_token
    else:
        token = ""

    cmd_id = f"CMD-{uuid.uuid4().hex[:10].upper()}"
    seq = runtime.next_seq()
    verdict = runtime.safety_engine.ids_monitor.inspect_incoming_command({
        "cmd_id": cmd_id,
        "cmd": "SET_OPERATING_MODE",
        "auth_token": token,
        "session_id": "REMOTE-MODE" if not is_local_origin else "UI-OPERATOR-01",
        "seq": seq,
        "params": {"operating_mode": op_mode},
    })
    if verdict.detected:
        db["security_events"].insert_one({
            "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
            "device_id": settings.device_id,
            "timestamp": utcnow(),
            "source_mode": "HARDWARE",
            "attack_type": verdict.attack_type,
            "classification": verdict.classification,
            "severity": verdict.severity,
            "blocked": True,
            "source_actor": client_host or "UNKNOWN_REMOTE",
            "description": f"Unauthorized operating mode change rejected: {verdict.description}",
            "evidence_json": verdict.evidence,
        })
        return {
            "accepted": False,
            "blocked_by_ids": True,
            "cmd_id": cmd_id,
            "status": "BLOCKED_BY_IDS",
            "detail": verdict.description,
            "operating_mode": runtime.motor_controller.last_known_operating_mode,
        }

    if runtime.hardware_demo.mode == "HARDWARE_DEMO" and runtime.hardware_demo.active:
        return {
            "accepted": False,
            "status": "REJECTED",
            "detail": "Stop active HARDWARE_DEMO before switching operating mode.",
            "operating_mode": runtime.motor_controller.last_known_operating_mode,
        }

    res = runtime.motor_controller.validate_and_execute(
        cmd="SET_OPERATING_MODE",
        params={"operating_mode": op_mode},
        auth_token=token,
    )
    db["command_logs"].insert_one({
        "cmd_id": res.get("cmd_id") or cmd_id,
        "device_id": settings.device_id,
        "session_id": "UI-OPERATOR-01",
        "sequence": seq,
        "command": "SET_OPERATING_MODE",
        "params_json": {"operating_mode": op_mode},
        "source_mode": "HARDWARE",
        "auth_verified": True,
        "ack_status": res.get("status", "UNKNOWN"),
        "ack_detail": res.get("detail", ""),
        "latency_ms": res.get("latency_ms", 0.0),
        "timestamp": utcnow(),
    })
    if runtime.safety_engine.latest_state:
        runtime.safety_engine.latest_state["operating_mode"] = runtime.motor_controller.last_known_operating_mode
        runtime.safety_engine.latest_state["standalone_enabled"] = runtime.motor_controller.last_known_standalone_enabled
        runtime.safety_engine.latest_state["hardware_armed"] = runtime.motor_controller.last_known_armed
        runtime.safety_engine.latest_state["command_acknowledgement"] = res
        runtime.safety_engine.latest_state["hardware_demo"] = runtime.hardware_demo.get_status()
        runtime.ws_hub.broadcast_threadsafe(runtime.safety_engine.latest_state)
    return {
        **res,
        "operating_mode": runtime.motor_controller.last_known_operating_mode,
        "hardware_demo": runtime.hardware_demo.get_status(),
    }


@router.post("/hardware/output-diagnostic")
def run_output_diagnostic(req: OutputDiagnosticRequest, request: Request, db: Database = Depends(get_db)):
    diag_mode = (req.mode or "DIGITAL_FULL").upper().strip()
    if diag_mode not in ("DIGITAL_FULL", "PWM"):
        raise HTTPException(status_code=422, detail="mode must be DIGITAL_FULL or PWM")

    client_host = request.client.host if request.client else ""
    is_local_origin = client_host in ("127.0.0.1", "::1", "localhost", "testclient") and not request.headers.get("x-forwarded-for")
    bearer = _extract_token(request.headers.get("authorization"), None)
    has_valid_jwt = bool(bearer and verify_access_token(bearer))

    if req.auth_token is not None:
        token = req.auth_token
    elif has_valid_jwt or is_local_origin:
        token = settings.operator_session_token
    else:
        token = ""

    cmd_id = f"CMD-{uuid.uuid4().hex[:10].upper()}"
    seq = runtime.next_seq()
    params = {"mode": diag_mode, "duration_ms": req.duration_ms}
    verdict = runtime.safety_engine.ids_monitor.inspect_incoming_command({
        "cmd_id": cmd_id,
        "cmd": "START_OUTPUT_DIAGNOSTIC",
        "auth_token": token,
        "session_id": "REMOTE-DIAG" if not is_local_origin else "UI-OPERATOR-01",
        "seq": seq,
        "params": params,
    })
    if verdict.detected:
        db["security_events"].insert_one({
            "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
            "device_id": settings.device_id,
            "timestamp": utcnow(),
            "source_mode": "HARDWARE",
            "attack_type": verdict.attack_type,
            "classification": verdict.classification,
            "severity": verdict.severity,
            "blocked": True,
            "source_actor": client_host or "UNKNOWN_REMOTE",
            "description": f"Unauthorized output diagnostic rejected: {verdict.description}",
            "evidence_json": verdict.evidence,
        })
        return {
            "accepted": False,
            "blocked_by_ids": True,
            "cmd_id": cmd_id,
            "status": "BLOCKED_BY_IDS",
            "detail": verdict.description,
        }

    res = runtime.motor_controller.validate_and_execute(
        cmd="START_OUTPUT_DIAGNOSTIC",
        params=params,
        auth_token=token,
    )
    db["command_logs"].insert_one({
        "cmd_id": res.get("cmd_id") or cmd_id,
        "device_id": settings.device_id,
        "session_id": "UI-OPERATOR-01",
        "sequence": seq,
        "command": "START_OUTPUT_DIAGNOSTIC",
        "params_json": params,
        "source_mode": "HARDWARE",
        "auth_verified": True,
        "ack_status": res.get("status", "UNKNOWN"),
        "ack_detail": res.get("detail", ""),
        "latency_ms": res.get("latency_ms", 0.0),
        "timestamp": utcnow(),
    })
    return {**res, "mode": diag_mode, "duration_ms": req.duration_ms}


# --- Motor Control & Cybersecurity Verification ---
@router.post("/control/command")
def send_motor_command(req: MotorCommandRequest, db: Database = Depends(get_db)):
    seq = req.seq if req.seq is not None else runtime.next_seq()
    cmd_id = f"CMD-{uuid.uuid4().hex[:10].upper()}"
    token = req.auth_token if req.auth_token is not None else settings.operator_session_token
    now_dt = utcnow()

    params: Dict[str, Any] = {}
    if req.target_rpm is not None:
        params["target_rpm"] = req.target_rpm

    # Always run IDS inspection BEFORE motor dispatch
    verdict = runtime.safety_engine.ids_monitor.inspect_incoming_command({
        "cmd_id": cmd_id,
        "cmd": req.cmd,
        "auth_token": token,
        "session_id": req.session_id,
        "seq": seq,
        "hmac_signature": req.hmac_signature,
        "params": params,
    })

    if verdict.detected:
        db["security_events"].insert_one(
            {
                "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
                "device_id": settings.device_id,
                "timestamp": now_dt,
                "source_mode": req.mode,
                "attack_type": verdict.attack_type,
                "classification": verdict.classification,
                "severity": verdict.severity,
                "blocked": True,
                "source_actor": req.session_id,
                "description": verdict.description,
                "evidence_json": verdict.evidence,
            }
        )
        db["command_logs"].insert_one(
            {
                "cmd_id": cmd_id,
                "device_id": settings.device_id,
                "session_id": req.session_id,
                "sequence": seq,
                "command": req.cmd,
                "params_json": params,
                "source_mode": req.mode,
                "auth_verified": False,
                "ack_status": "REJECTED",
                "ack_detail": verdict.description,
                "latency_ms": 0.0,
                "timestamp": now_dt,
            }
        )
        return {
            "accepted": False,
            "blocked_by_ids": True,
            "cmd_id": cmd_id,
            "status": "BLOCKED_BY_IDS",
            "detail": verdict.description,
            "security_verdict": verdict.__dict__,
        }

    # Strict separation: Simulation mode never issues physical motor commands
    if req.mode == "SIMULATION":
        if req.cmd == "START_MOTOR":
            sim_res = runtime.simulator.start_motor(target_rpm=req.target_rpm or 100.0)
        elif req.cmd == "STOP_MOTOR":
            sim_res = runtime.simulator.stop_motor()
        elif req.cmd == "SET_SPEED":
            runtime.simulator.update_config(params={"commanded_rpm": req.target_rpm or 100.0})
            sim_res = {"accepted": True, "detail": f"Simulated speed set to {req.target_rpm} RPM"}
        elif req.cmd == "RESET_FAULT":
            runtime.simulator.reset_fault()
            sim_res = {"accepted": True, "detail": "Simulation fault cleared. Motor remains stopped."}
        else:
            sim_res = {"accepted": False, "detail": f"Unsupported simulation command {req.cmd}"}

        db["command_logs"].insert_one(
            {
                "cmd_id": cmd_id,
                "device_id": settings.device_id,
                "session_id": req.session_id,
                "sequence": seq,
                "command": req.cmd,
                "params_json": params,
                "source_mode": "SIMULATION",
                "auth_verified": True,
                "ack_status": "OK" if sim_res.get("accepted") else "REJECTED",
                "ack_detail": sim_res.get("detail", ""),
                "latency_ms": 1.0,
                "timestamp": now_dt,
            }
        )
        return {"cmd_id": cmd_id, "mode": "SIMULATION", **sim_res}

    if runtime.simulator.active and req.mode != "SIMULATION":
        return {
            "accepted": False,
            "cmd_id": cmd_id,
            "status": "REJECTED",
            "detail": "Software simulation is active. Stop Simulation before issuing physical hardware commands.",
        }

    # Physical hardware dispatch
    cal = db["calibration_settings"].find_one({"device_id": settings.device_id})
    max_rpm = cal.get("max_safe_rpm", settings.max_safe_rpm) if cal else settings.max_safe_rpm
    min_rpm = cal.get("min_safe_rpm", settings.min_safe_rpm) if cal else settings.min_safe_rpm

    result = runtime.motor_controller.validate_and_execute(
        cmd=req.cmd,
        params=params,
        max_safe_rpm=max_rpm,
        min_safe_rpm=min_rpm,
        auth_token=token,
    )
    db["command_logs"].insert_one(
        {
            "cmd_id": result.get("cmd_id") or cmd_id,
            "device_id": settings.device_id,
            "session_id": req.session_id,
            "sequence": seq,
            "command": req.cmd,
            "params_json": params,
            "source_mode": "HARDWARE",
            "auth_verified": True,
            "ack_status": result.get("status", "UNKNOWN"),
            "ack_detail": result.get("detail", ""),
            "latency_ms": result.get("latency_ms", 0.0),
            "timestamp": now_dt,
        }
    )
    if runtime.safety_engine.latest_state:
        runtime.safety_engine.latest_state["command_acknowledgement"] = result
        runtime.ws_hub.broadcast_threadsafe(runtime.safety_engine.latest_state)
    return result


# --- Telemetry History, Direct Ingest & Export ---
@router.post("/telemetry/ingest")
def ingest_telemetry(req: TelemetryIngestRequest):
    """Receive live sensor telemetry over HTTP (for Wi-Fi ESP32 or remote host bridge),
    process through SafetyEngine + AI + SHAP, store in MongoDB, and push to all browsers via WebSocket.
    """
    token = req.auth_token or settings.operator_session_token
    if token != settings.operator_session_token:
        raise HTTPException(status_code=401, detail="Invalid session/device auth_token")

    motor_status = req.motor_status or ("RUNNING" if req.actual_rpm > 0.5 or req.commanded_rpm > 0.5 else "STOPPED")
    t1 = req.temperature_1 if req.temperature_1 is not None else req.temperature
    t2 = req.temperature_2
    agg_temp = req.temperature
    if agg_temp is None:
        valid_temps = [v for v in (t1, t2) if v is not None]
        agg_temp = round(sum(valid_temps) / len(valid_temps), 2) if valid_temps else 28.0
    t_diff = req.temperature_difference
    if t_diff is None and t1 is not None and t2 is not None:
        t_diff = round(abs(t1 - t2), 2)

    payload: Dict[str, Any] = {
        "device_id": req.device_id,
        "sequence": req.sequence,
        "commanded_rpm": req.commanded_rpm,
        "actual_rpm": req.actual_rpm,
        "temperature": agg_temp,
        "temperature_1": t1,
        "temperature_2": t2,
        "temperature_difference": t_diff,
        "temperature_1_status": req.temperature_1_status or ("HEALTHY" if t1 is not None else "UNAVAILABLE"),
        "temperature_2_status": req.temperature_2_status or ("HEALTHY" if t2 is not None else "UNAVAILABLE"),
        "motor_current": None if req.motor_current is None else req.motor_current,
        "motor_voltage": None if req.motor_voltage is None else req.motor_voltage,
        "motor_power": None if req.motor_power is None else req.motor_power,
        "mpu_who_am_i": req.mpu_who_am_i or "0x70",
        "vibration_rms": req.vibration_rms,
        "acceleration_x": req.acceleration_x,
        "acceleration_y": req.acceleration_y,
        "acceleration_z": req.acceleration_z,
        "pwm_duty": req.pwm_duty,
        "calculated_pwm_duty": req.calculated_pwm_duty if req.calculated_pwm_duty is not None else req.pwm_duty,
        "applied_pwm_duty": req.applied_pwm_duty if req.applied_pwm_duty is not None else req.pwm_duty,
        "pwm_initialized": req.pwm_initialized if req.pwm_initialized is not None else True,
        "drive_output_mode": req.drive_output_mode,
        "ledc_actual_freq_hz": req.ledc_actual_freq_hz,
        "ledc_read_duty_raw": req.ledc_read_duty_raw,
        "lpwm_state": req.lpwm_state,
        "diag_active": req.diag_active,
        "r_en_state": req.r_en_state if req.r_en_state is not None else (motor_status == "RUNNING"),
        "l_en_state": req.l_en_state if req.l_en_state is not None else (motor_status == "RUNNING"),
        "motor_start_requested": req.motor_start_requested,
        "motor_start_accepted": req.motor_start_accepted,
        "motor_shutdown_reason": req.motor_shutdown_reason,
        "last_ack_cmd_id": req.last_ack_cmd_id,
        "last_ack_status": req.last_ack_status,
        "last_ack_detail": req.last_ack_detail,
        "hall_pulse_count": req.hall_pulse_count,
        "hall_pin_state": req.hall_pin_state,
        "hall_last_pulse_age_ms": req.hall_last_pulse_age_ms,
        "last_run_hall_delta": req.last_run_hall_delta,
        "last_run_max_rpm": req.last_run_max_rpm,
        "last_run_peak_vib": req.last_run_peak_vib,
        "last_diag_conclusion": req.last_diag_conclusion,
        "hall_operation_established": req.hall_operation_established,
        "motor_status": motor_status,
        "system_state": req.system_state or ("RUNNING" if motor_status == "RUNNING" else "STOPPED"),
        "operating_mode": req.operating_mode,
        "standalone_enabled": req.standalone_enabled,
        "standalone_target_rpm": req.standalone_target_rpm,
        "armed": req.armed,
        "fault_latched": req.fault_latched,
        "genuine_fault_active": req.genuine_fault_active,
        "fault_reason": req.fault_reason,
        "sensor_health": req.sensor_health
        or {
            "MPU6500": "HEALTHY",
            "DS18B20_1": "HEALTHY" if t1 is not None else "UNAVAILABLE",
            "DS18B20_2": "HEALTHY" if t2 is not None else "UNAVAILABLE",
            "A3144": "HEALTHY",
        },
        "heartbeat_age_ms": req.heartbeat_age_ms,
    }
    demo_ctx = None
    if req.source_mode == "HARDWARE":
        runtime.record_wifi_heartbeat(
            req.device_id,
            ack_cmd_id=req.last_ack_cmd_id,
            ack_status=req.last_ack_status,
            ack_detail=req.last_ack_detail,
        )
        try:
            with db_session() as db:
                runtime.hardware_demo.on_hardware_telemetry(payload, db=db)
        except Exception:
            runtime.hardware_demo.on_hardware_telemetry(payload, db=None)
        demo_ctx = runtime.hardware_demo.get_runtime_context()

    state = runtime.safety_engine.process_telemetry(
        payload, source_mode=req.source_mode, hardware_demo_ctx=demo_ctx
    )
    if demo_ctx and state.get("active_incident"):
        runtime.hardware_demo.register_incident(
            state["active_incident"]["incident_id"], demo_ctx.get("scenario_run_id")
        )
    if req.source_mode == "HARDWARE":
        wifi_conn = runtime.is_wifi_connected()
        state["hardware_connection"] = {
            **(state.get("hardware_connection") or runtime.serial_manager.get_status()),
            "wifi_connected": wifi_conn,
            "wifi_scenario": runtime.wifi_scenario,
            "wifi_last_ack": runtime.wifi_last_cmd_ack,
        }
        state["hardware_demo"] = {
            **runtime.hardware_demo.get_status(),
            "wifi_connected": wifi_conn,
            "wifi_scenario": runtime.wifi_scenario,
        }
        state["command_acknowledgement"] = runtime.wifi_last_cmd_ack or runtime.hardware_demo.last_ack or runtime.serial_manager.last_ack
        state["pending_command"] = runtime.peek_wifi_command(req.device_id)
    runtime.ws_hub.broadcast_threadsafe(state)
    return state


@router.get("/device/command")
def poll_device_command(
    device_id: str = Query(default=settings.device_id),
    ack_cmd_id: Optional[str] = Query(default=None),
    ack_status: Optional[str] = Query(default=None),
):
    """Lightweight Wi-Fi command poll endpoint for the ESP32."""
    runtime.record_wifi_heartbeat(
        device_id,
        ack_cmd_id=ack_cmd_id,
        ack_status=ack_status,
    )
    pending = runtime.peek_wifi_command(device_id)
    return {
        "device_id": device_id,
        "command": pending["cmd"] if pending else None,
        "cmd_id": pending["cmd_id"] if pending else None,
        "params": pending.get("params", {}) if pending else {},
        "wifi_scenario": runtime.wifi_scenario,
    }


@router.get("/telemetry/history")
def get_telemetry_history(
    minutes: int = Query(default=15, ge=1, le=1440),
    limit: int = Query(default=200, ge=10, le=2000),
    source_mode: Optional[str] = None,
    db: Database = Depends(get_db),
):
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    query: Dict[str, Any] = {"$or": [{"timestamp": {"$gte": since}}, {"timestamp": {"$exists": False}}]}
    if source_mode:
        query["source_mode"] = source_mode
    rows = list(db["sensor_readings"].find(query).sort([("_id", DESCENDING)]).limit(limit))
    rows.reverse()
    items = []
    for r in rows:
        ts = coerce_utc(r.get("timestamp")) or (r["_id"].generation_time if hasattr(r.get("_id"), "generation_time") else utcnow())
        cmd_rpm = float(r.get("commanded_rpm", r.get("actual_rpm", 0.0)) or 0.0)
        act_rpm = float(r.get("actual_rpm", 0.0) or 0.0)
        items.append(
            {
                "id": r.get("reading_id", 0),
                "timestamp": ts.isoformat(),
                "source_mode": r.get("source_mode", "HARDWARE"),
                "sequence": int(r.get("sequence", 0) or 0),
                "commanded_rpm": cmd_rpm,
                "actual_rpm": act_rpm,
                "rpm_deviation": float(r.get("rpm_deviation", round(cmd_rpm - act_rpm, 2)) or 0.0),
                "temperature": float(r.get("temperature", 0.0) or 0.0),
                "temperature_1": r.get("temperature_1"),
                "temperature_2": r.get("temperature_2"),
                "temperature_difference": r.get("temperature_difference"),
                "temperature_1_status": r.get("temperature_1_status"),
                "temperature_2_status": r.get("temperature_2_status"),
                "motor_current": r.get("motor_current"),
                "motor_voltage": r.get("motor_voltage"),
                "motor_power": r.get("motor_power"),
                "vibration_rms": float(r.get("vibration_rms", 0.0) or 0.0),
                "acceleration_x": float(r.get("acceleration_x", 0.0) or 0.0),
                "acceleration_y": float(r.get("acceleration_y", 0.0) or 0.0),
                "acceleration_z": float(r.get("acceleration_z", 9.81) or 9.81),
                "pwm_duty": int(r.get("pwm_duty", 0) or 0),
                "motor_status": r.get("motor_status") or ("RUNNING" if act_rpm > 0.5 else "STOPPED"),
                "system_state": r.get("system_state"),
                "fault_latched": bool(r.get("fault_latched", False)),
                "comm_latency_ms": float(r.get("comm_latency_ms", 0.0) or 0.0),
                "human_label": r.get("human_label"),
            }
        )
    return {
        "count": len(items),
        "items": items,
    }


@router.get("/telemetry/export.csv")
def export_telemetry_csv(
    minutes: int = Query(default=60, ge=1, le=1440),
    source_mode: Optional[str] = None,
    db: Database = Depends(get_db),
):
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    query: Dict[str, Any] = {"$or": [{"timestamp": {"$gte": since}}, {"timestamp": {"$exists": False}}]}
    if source_mode:
        query["source_mode"] = source_mode
    rows = list(db["sensor_readings"].find(query).sort("_id", ASCENDING))

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "timestamp", "source_mode", "sequence", "commanded_rpm", "actual_rpm",
        "rpm_deviation",
        "temperature", "temperature_1", "temperature_2", "temperature_difference",
        "motor_current", "motor_voltage", "motor_power",
        "vibration_rms", "acceleration_x", "acceleration_y", "acceleration_z",
        "pwm_duty", "motor_status", "system_state", "comm_latency_ms", "human_label",
    ])
    for r in rows:
        ts = coerce_utc(r.get("timestamp")) or (r["_id"].generation_time if hasattr(r.get("_id"), "generation_time") else utcnow())
        writer.writerow([
            r.get("reading_id", 0), ts.isoformat(), r.get("source_mode", "HARDWARE"), r.get("sequence", 0), r.get("commanded_rpm", 0.0),
            r.get("actual_rpm", 0.0), r.get("rpm_deviation", 0.0),
            r.get("temperature", 0.0), r.get("temperature_1", ""), r.get("temperature_2", ""), r.get("temperature_difference", ""),
            r.get("motor_current", ""), r.get("motor_voltage", ""), r.get("motor_power", ""),
            r.get("vibration_rms", 0.0), r.get("acceleration_x", 0.0), r.get("acceleration_y", 0.0), r.get("acceleration_z", 9.81),
            r.get("pwm_duty", 0), r.get("motor_status", "STOPPED"), r.get("system_state", ""), r.get("comm_latency_ms", 0.0), r.get("human_label") or "",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=conveyorguard_telemetry.csv"},
    )


@router.post("/telemetry/label")
def label_hardware_observation(req: LabelObservationRequest, db: Database = Depends(get_db)):
    row = db["sensor_readings"].find_one({"reading_id": req.reading_id})
    if not row:
        raise HTTPException(status_code=404, detail="Reading not found")
    db["sensor_readings"].update_one(
        {"reading_id": req.reading_id},
        {"$set": {"human_label": req.label}},
    )

    telemetry = {
        "commanded_rpm": row["commanded_rpm"],
        "actual_rpm": row["actual_rpm"],
        "temperature": row["temperature"],
        "vibration_rms": row["vibration_rms"],
        "acceleration_x": row["acceleration_x"],
        "acceleration_y": row["acceleration_y"],
        "acceleration_z": row["acceleration_z"],
        "pwm_duty": row["pwm_duty"],
        "sensor_health": {"MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "A3144": "HEALTHY"},
    }
    feats = extract_feature_vector(telemetry)
    path = append_hardware_observation(feats, label=req.label, run_id=req.run_id or f"HW-{req.reading_id}")
    return {"status": "saved", "dataset_path": str(path), "reading_id": req.reading_id, "label": req.label}


# --- Incidents & Reports ---
@router.get("/incidents")
def list_incidents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    category: Optional[str] = None,
    severity: Optional[str] = None,
    resolution_status: Optional[str] = None,
    source_mode: Optional[str] = None,
    db: Database = Depends(get_db),
):
    query: Dict[str, Any] = {}
    if category:
        query["category"] = category
    if severity:
        query["severity"] = severity
    if resolution_status:
        query["resolution_status"] = resolution_status
    if source_mode:
        query["source_mode"] = source_mode

    total = db["incidents"].count_documents(query)
    items = list(
        db["incidents"]
        .find(query)
        .sort("timestamp", DESCENDING)
        .skip((page - 1) * page_size)
        .limit(page_size)
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "incident_id": i["incident_id"],
                "device_id": i["device_id"],
                "timestamp": coerce_utc(i["timestamp"]).isoformat(),
                "updated_at": coerce_utc(i["updated_at"]).isoformat() if i.get("updated_at") else None,
                "source_mode": i["source_mode"],
                "category": i["category"],
                "probable_subtype": i["probable_subtype"],
                "affected_component": i["affected_component"],
                "severity": i["severity"],
                "is_active": i["is_active"],
                "event_count": i["event_count"],
                "protective_action": i["protective_action"],
                "detection_latency_ms": i["detection_latency_ms"],
                "stop_command_issued": i["stop_command_issued"],
                "motor_stop_confirmed": i["motor_stop_confirmed"],
                "recommended_action": i["recommended_action"],
                "resolution_status": i["resolution_status"],
                "scenario_run_id": i.get("scenario_run_id"),
                "simulated_evidence": i.get("simulated_evidence_json"),
                "ai_prediction": i.get("ai_prediction_json"),
                "shap_explanation": i.get("shap_explanation_json"),
                "deterministic_evidence": i.get("deterministic_evidence_json"),
                "security_evidence": i.get("security_evidence_json"),
                "readings_before": i.get("readings_before_json"),
                "readings_during": i.get("readings_during_json"),
                "offline_recorded": bool(i.get("offline_recorded", False)),
                "offline_incident_id": i.get("offline_incident_id"),
                "synced_at": coerce_utc(i["synced_at"]).isoformat() if i.get("synced_at") else None,
                "recorded_boot_epoch": i.get("recorded_boot_epoch"),
                "recorded_uptime_ms": i.get("recorded_uptime_ms"),
                "timestamp_source": i.get("timestamp_source"),
                "operating_mode": i.get("operating_mode"),
            }
            for i in items
        ],
    }


@router.post("/incidents/sync-offline")
def sync_offline_incident(packet: Dict[str, Any]):
    result = runtime.safety_engine.process_offline_incident(packet, source_mode="HARDWARE")
    if result.get("status") == "rejected":
        raise HTTPException(status_code=400, detail=result.get("detail", "Invalid offline incident packet"))
    ack = None
    if runtime.serial_manager.is_connected and result.get("status") in ("synced", "duplicate_acknowledged"):
        ack = runtime.serial_manager.send_command(
            "ACK_OFFLINE_INCIDENT",
            params={"offline_incident_id": result["offline_incident_id"]},
            wait_for_ack=True,
        )
    if result.get("created") and runtime.safety_engine.latest_state:
        runtime.ws_hub.broadcast_threadsafe(runtime.safety_engine.latest_state)
    return {**result, "serial_ack": ack}


@router.get("/incidents/{incident_id}")
def get_incident(incident_id: str, db: Database = Depends(get_db)):
    i = db["incidents"].find_one({"incident_id": incident_id})
    if not i:
        raise HTTPException(status_code=404, detail="Incident not found")
    return {
        "incident_id": i["incident_id"],
        "device_id": i["device_id"],
        "timestamp": coerce_utc(i["timestamp"]).isoformat(),
        "source_mode": i["source_mode"],
        "category": i["category"],
        "probable_subtype": i["probable_subtype"],
        "affected_component": i["affected_component"],
        "severity": i["severity"],
        "is_active": i["is_active"],
        "event_count": i["event_count"],
        "readings_before": i.get("readings_before_json"),
        "readings_during": i.get("readings_during_json"),
        "trend_history": i.get("trend_history_json"),
        "deterministic_evidence": i.get("deterministic_evidence_json"),
        "security_evidence": i.get("security_evidence_json"),
        "ai_prediction": i.get("ai_prediction_json"),
        "shap_explanation": i.get("shap_explanation_json"),
        "protective_action": i["protective_action"],
        "detection_latency_ms": i["detection_latency_ms"],
        "stop_command_issued": i["stop_command_issued"],
        "motor_stop_confirmed": i["motor_stop_confirmed"],
        "recommended_action": i["recommended_action"],
        "resolution_status": i["resolution_status"],
        "resolution_notes": i.get("resolution_notes"),
        "scenario_run_id": i.get("scenario_run_id"),
        "simulated_evidence": i.get("simulated_evidence_json"),
        "offline_recorded": bool(i.get("offline_recorded", False)),
        "offline_incident_id": i.get("offline_incident_id"),
        "synced_at": coerce_utc(i["synced_at"]).isoformat() if i.get("synced_at") else None,
        "recorded_boot_epoch": i.get("recorded_boot_epoch"),
        "recorded_uptime_ms": i.get("recorded_uptime_ms"),
        "timestamp_source": i.get("timestamp_source"),
        "operating_mode": i.get("operating_mode"),
    }


@router.patch("/incidents/{incident_id}/resolve")
def resolve_incident(incident_id: str, req: IncidentResolveRequest, db: Database = Depends(get_db)):
    i = db["incidents"].find_one({"incident_id": incident_id})
    if not i:
        raise HTTPException(status_code=404, detail="Incident not found")
    updates: Dict[str, Any] = {
        "resolution_status": req.resolution_status,
        "resolution_notes": req.resolution_notes,
        "updated_at": utcnow(),
    }
    new_active = bool(i.get("is_active", True))
    if req.resolution_status == "RESOLVED":
        new_active = False
        updates["is_active"] = False
        updates["resolved_at"] = utcnow()
    db["incidents"].update_one({"incident_id": incident_id}, {"$set": updates})

    demo_recovery: Dict[str, Any] = {"handled": False, "recovered": False}
    if req.resolution_status == "RESOLVED":
        demo_recovery = runtime.hardware_demo.mark_incident_resolved(
            incident_id=incident_id,
            latest_state=runtime.safety_engine.latest_state or None,
            db=db,
        )
        if runtime.safety_engine.latest_state and (demo_recovery.get("recovered") or not db["incidents"].find_one({"is_active": True})):
            st = runtime.safety_engine.latest_state
            st["operational_state"] = "NORMAL"
            st["system_state"] = "READY"
            st["active_incident"] = None
            st["scenario_active"] = False
            st["scenario_name"] = None
            st["simulated_evidence"] = None
            st["genuine_fault_active"] = False
            st["indicators"] = {"green_run": False, "red_stop": True, "yellow_alert": False, "buzzer": False}
            st["hardware_demo"] = runtime.hardware_demo.get_status()
            st["command_acknowledgement"] = runtime.wifi_last_cmd_ack or runtime.hardware_demo.last_ack
            if isinstance(st.get("telemetry"), dict):
                st["telemetry"]["fault_latched"] = False
                st["telemetry"]["system_state"] = "READY"
            runtime.ws_hub.broadcast_threadsafe(st)

    return {
        "incident_id": incident_id,
        "resolution_status": req.resolution_status,
        "is_active": new_active,
        "hardware_demo_recovery": demo_recovery,
    }


@router.post("/reports/generate/{incident_id}")
def generate_report(
    incident_id: str,
    fmt: str = Query(default="PDF", pattern="^(PDF|HTML|JSON|CSV|pdf|html|json|csv)$"),
    db: Database = Depends(get_db),
):
    doc = db["incidents"].find_one({"incident_id": incident_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Incident not found")
    inc = Incident.from_doc(doc)
    result = runtime.safety_engine.report_generator.generate(inc, fmt=fmt.upper())
    db["reports"].insert_one(
        {
            "report_id": result["report_id"],
            "incident_id": inc.incident_id,
            "report_format": result["format"],
            "file_path": result["file_path"],
            "file_size_bytes": result["file_size_bytes"],
            "created_at": utcnow(),
        }
    )
    return result


@router.get("/reports")
def list_reports(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Database = Depends(get_db),
):
    total = db["reports"].count_documents({})
    items = list(
        db["reports"]
        .find({})
        .sort("created_at", DESCENDING)
        .skip((page - 1) * page_size)
        .limit(page_size)
    )
    return {
        "total": total,
        "items": [
            {
                "report_id": r["report_id"],
                "incident_id": r.get("incident_id"),
                "format": r["report_format"],
                "file_name": Path(r["file_path"]).name,
                "file_size_bytes": r["file_size_bytes"],
                "created_at": coerce_utc(r["created_at"]).isoformat(),
            }
            for r in items
        ],
    }


@router.get("/reports/download/{report_id}")
def download_report(report_id: str, db: Database = Depends(get_db)):
    rec = db["reports"].find_one({"report_id": report_id})
    if not rec:
        raise HTTPException(status_code=404, detail="Report file not found")

    file_path = Path(rec["file_path"])
    if not file_path.exists():
        # Ephemeral host disks (e.g., Render) wipe generated_reports/ on redeploy; regenerate from MongoDB incident
        inc_doc = db["incidents"].find_one({"incident_id": rec.get("incident_id")})
        if not inc_doc:
            raise HTTPException(status_code=404, detail="Report file not found")
        fmt = (rec.get("report_format") or "PDF").upper()
        regen = runtime.safety_engine.report_generator.generate(Incident.from_doc(inc_doc), fmt=fmt)
        file_path = Path(regen["file_path"])
        db["reports"].update_one(
            {"report_id": report_id},
            {"$set": {"file_path": str(file_path), "file_size_bytes": regen["file_size_bytes"]}},
        )

    media_types = {
        "PDF": "application/pdf",
        "HTML": "text/html",
        "JSON": "application/json",
        "CSV": "text/csv",
    }
    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type=media_types.get(rec["report_format"], "application/octet-stream"),
    )


# --- Cybersecurity & Command Logs ---
@router.get("/security/events")
def list_security_events(
    limit: int = Query(default=50, ge=1, le=200),
    classification: Optional[str] = None,
    db: Database = Depends(get_db),
):
    query: Dict[str, Any] = {}
    if classification:
        query["classification"] = classification
    rows = list(db["security_events"].find(query).sort("timestamp", DESCENDING).limit(limit))
    return {
        "items": [
            {
                "event_uid": e["event_uid"],
                "timestamp": coerce_utc(e["timestamp"]).isoformat(),
                "source_mode": e["source_mode"],
                "attack_type": e["attack_type"],
                "classification": e["classification"],
                "severity": e["severity"],
                "blocked": e["blocked"],
                "source_actor": e["source_actor"],
                "description": e["description"],
                "evidence": e.get("evidence_json"),
            }
            for e in rows
        ]
    }


@router.get("/commands/logs")
def list_command_logs(limit: int = Query(default=50, ge=1, le=200), db: Database = Depends(get_db)):
    rows = list(db["command_logs"].find({}).sort("timestamp", DESCENDING).limit(limit))
    return {
        "items": [
            {
                "cmd_id": c["cmd_id"],
                "timestamp": coerce_utc(c["timestamp"]).isoformat(),
                "session_id": c["session_id"],
                "sequence": c["sequence"],
                "command": c["command"],
                "params": c.get("params_json"),
                "source_mode": c["source_mode"],
                "auth_verified": c["auth_verified"],
                "ack_status": c["ack_status"],
                "ack_detail": c.get("ack_detail"),
                "latency_ms": c.get("latency_ms"),
            }
            for c in rows
        ]
    }


# --- ML Metrics & Training ---
@router.get("/ml/metrics")
def get_ml_metrics():
    return runtime.safety_engine.ml_predictor.metadata


@router.post("/ml/train")
def retrain_ml_models(force_regenerate: bool = False):
    meta = train_models(force_regenerate=force_regenerate)
    runtime.safety_engine.reload_models()
    return meta


@router.post("/system/reset-all")
def reset_all_readings(db: Database = Depends(get_db)):
    """Stop simulation, clear all telemetry/incident/report/security history,
    and reset in-memory diagnostic state back to zero.
    """
    runtime.simulator.stop()
    runtime.hardware_demo._clear_state_to_idle()
    runtime.safety_engine.reset_runtime()

    for col_name in (
        "xai_explanations",
        "ai_predictions",
        "reports",
        "incidents",
        "scenario_runs",
        "security_events",
        "command_logs",
        "sensor_health",
        "machine_status",
        "sensor_readings",
        "counters",
    ):
        db[col_name].delete_many({})

    for f in settings.generated_reports_dir.glob("*"):
        if f.is_file():
            f.unlink(missing_ok=True)

    runtime.ws_hub.broadcast_threadsafe({"type": "reset"})
    return {"status": "reset", "detail": "All readings, logs, incidents, and reports cleared to zero."}


# --- Calibration & Settings ---
@router.get("/calibration")
def get_calibration(db: Database = Depends(get_db)):
    cal = db["calibration_settings"].find_one({"device_id": settings.device_id})
    if not cal:
        raise HTTPException(status_code=404, detail="Calibration profile not found")
    return {
        "device_id": cal["device_id"],
        "hall_pulses_per_rev": cal["hall_pulses_per_rev"],
        "max_safe_rpm": cal["max_safe_rpm"],
        "min_safe_rpm": cal["min_safe_rpm"],
        "max_safe_temp_c": cal["max_safe_temp_c"],
        "max_safe_vibration_rms": cal["max_safe_vibration_rms"],
        "heartbeat_timeout_sec": cal["heartbeat_timeout_sec"],
        "buzzer_active_high": cal.get("buzzer_active_high", settings.buzzer_active_high),
        "demo_speed_reduction_factor": cal.get("demo_speed_reduction_factor", 0.65),
        "min_start_duty_pct": cal.get("min_start_duty_pct", 85),
        "kickstart_duration_ms": cal.get("kickstart_duration_ms", 600),
        "min_running_duty_pct": cal.get("min_running_duty_pct", 50),
        "max_running_duty_pct": cal.get("max_running_duty_pct", 95),
        "standalone_target_rpm": cal.get("standalone_target_rpm", 120.0),
        "redundant_sensors_json": cal.get("redundant_sensors_json") or {},
    }


@router.put("/calibration")
def update_calibration(req: CalibrationUpdateRequest, db: Database = Depends(get_db)):
    if req.min_safe_rpm >= req.max_safe_rpm:
        raise HTTPException(status_code=422, detail="min_safe_rpm must be less than max_safe_rpm")
    if req.min_running_duty_pct > req.max_running_duty_pct:
        raise HTTPException(status_code=422, detail="min_running_duty_pct must be <= max_running_duty_pct")

    buzzer_high = req.buzzer_active_high if req.buzzer_active_high is not None else settings.buzzer_active_high
    speed_reduction = req.demo_speed_reduction_factor if req.demo_speed_reduction_factor is not None else 0.65
    db["calibration_settings"].update_one(
        {"device_id": settings.device_id},
        {
            "$set": {
                "device_id": settings.device_id,
                "hall_pulses_per_rev": req.hall_pulses_per_rev,
                "max_safe_rpm": req.max_safe_rpm,
                "min_safe_rpm": req.min_safe_rpm,
                "max_safe_temp_c": req.max_safe_temp_c,
                "max_safe_vibration_rms": req.max_safe_vibration_rms,
                "heartbeat_timeout_sec": req.heartbeat_timeout_sec,
                "buzzer_active_high": buzzer_high,
                "demo_speed_reduction_factor": speed_reduction,
                "min_start_duty_pct": req.min_start_duty_pct,
                "kickstart_duration_ms": req.kickstart_duration_ms,
                "min_running_duty_pct": req.min_running_duty_pct,
                "max_running_duty_pct": req.max_running_duty_pct,
                "standalone_target_rpm": req.standalone_target_rpm,
                "redundant_sensors_json": req.redundant_sensors_json,
                "updated_at": utcnow(),
            }
        },
        upsert=True,
    )

    hw_sync = None
    if runtime.serial_manager.is_connected:
        hw_sync = runtime.serial_manager.send_command(
            "SET_CALIBRATION",
            params={
                "pulses_per_rev": req.hall_pulses_per_rev,
                "limit_temp_c": req.max_safe_temp_c,
                "limit_vib_rms": req.max_safe_vibration_rms,
                "limit_max_rpm": req.max_safe_rpm,
                "limit_min_rpm": req.min_safe_rpm,
                "buzzer_active_high": 1 if buzzer_high else 0,
                "demo_speed_reduction_factor": speed_reduction,
                "min_start_duty_pct": req.min_start_duty_pct,
                "kickstart_duration_ms": req.kickstart_duration_ms,
                "min_running_duty_pct": req.min_running_duty_pct,
                "max_running_duty_pct": req.max_running_duty_pct,
                "standalone_target_rpm": req.standalone_target_rpm,
                "relearn_roms": req.relearn_roms,
            },
        )
    return {"status": "updated", "hardware_sync": hw_sync}


# --- Simulation & Hardware Demonstration Endpoints ---
@router.get("/simulation/status")
def simulation_status():
    return {
        **runtime.simulator.get_status(),
        "hardware_demo": {
            **runtime.hardware_demo.get_status(),
            "wifi_connected": runtime.is_wifi_connected(),
            "wifi_scenario": runtime.wifi_scenario,
        },
    }


def _resolve_open_incidents_and_reset_detectors(
    db: Database,
    resolution_notes: str,
    normal_running: bool = False,
) -> List[str]:
    """Resolve active/open incidents, reset detector windows, and clear latched dashboard state."""
    now = utcnow()
    open_docs = list(db["incidents"].find({"$or": [{"is_active": True}, {"resolution_status": "OPEN"}]}))
    resolved_ids = [doc["incident_id"] for doc in open_docs if doc.get("incident_id")]
    if resolved_ids:
        db["incidents"].update_many(
            {"incident_id": {"$in": resolved_ids}},
            {
                "$set": {
                    "resolution_status": "RESOLVED",
                    "is_active": False,
                    "resolved_at": now,
                    "updated_at": now,
                    "resolution_notes": resolution_notes,
                }
            },
        )
        for inc_id in resolved_ids:
            runtime.hardware_demo.mark_incident_resolved(
                incident_id=inc_id,
                latest_state=runtime.safety_engine.latest_state or None,
                db=db,
            )

    runtime.safety_engine.mechanical_diag.reset()
    runtime.safety_engine.sensor_monitor.reset()
    if runtime.safety_engine.latest_state:
        st = runtime.safety_engine.latest_state
        st["operational_state"] = "NORMAL"
        st["system_state"] = "NORMAL_RUNNING" if normal_running else "READY"
        st["active_incident"] = None
        st["scenario_active"] = False
        st["scenario_name"] = None
        st["simulated_evidence"] = None
        st["genuine_fault_active"] = False
        st["indicators"] = {"green_run": normal_running, "red_stop": not normal_running, "yellow_alert": False, "buzzer": False}
        if isinstance(st.get("telemetry"), dict):
            st["telemetry"]["fault_latched"] = False
            st["telemetry"]["genuine_fault_active"] = False
            st["telemetry"]["motor_status"] = "RUNNING" if normal_running else "STOPPED"
            st["telemetry"]["system_state"] = "NORMAL_RUNNING" if normal_running else "STOPPED"
    return resolved_ids


@router.post("/simulator/action")
def simulator_quick_action(req: SimulatorActionRequest, db: Database = Depends(get_db)):
    """Unified 1-click flow for Normal (30-40 RPM), Mechanical Fault (>50 RPM ramp + incident/report),
    and Mark Fixed (resolve open incidents + return hardware/simulator to Normal).
    Works seamlessly across Practice Simulator (SIMULATION) and Wi-Fi / USB Live ESP32 (HARDWARE_DEMO).
    """
    action = (req.action or "").strip().upper()
    mode = (req.mode or "SIMULATION").strip().upper()
    if action not in ("NORMAL", "MECHANICAL_FAULT", "MARK_FIXED"):
        raise HTTPException(status_code=422, detail=f"Unsupported action '{req.action}'")

    wifi_cmd = None
    if action == "NORMAL":
        resolved_ids = _resolve_open_incidents_and_reset_detectors(
            db,
            resolution_notes="Cleared when switching to Normal Operation (30-40 RPM).",
            normal_running=True,
        )
        if mode == "HARDWARE_DEMO":
            if runtime.simulator.active:
                runtime.simulator.stop()
            if runtime.serial_manager.is_connected:
                res = runtime.hardware_demo.start_demo(
                    scenario="NORMAL",
                    subtype="nominal_run",
                    target_rpm=40.0,
                    latest_state=runtime.safety_engine.latest_state or None,
                    db=db,
                    arm_hardware=True,
                )
                return {**res, "action": action, "mode": mode, "resolved_incidents": resolved_ids}
            wifi_cmd = runtime.enqueue_wifi_command("SET_NORMAL", {"min_rpm": 30, "max_rpm": 40}, scenario="NORMAL")
            if runtime.safety_engine.latest_state:
                runtime.safety_engine.latest_state["hardware_demo"] = {
                    **runtime.hardware_demo.get_status(),
                    "wifi_connected": runtime.is_wifi_connected(),
                    "wifi_scenario": runtime.wifi_scenario,
                }
                runtime.ws_hub.broadcast_threadsafe(runtime.safety_engine.latest_state)
            return {
                "accepted": True,
                "action": action,
                "mode": mode,
                "wifi_command": wifi_cmd,
                "resolved_incidents": resolved_ids,
                "detail": "Sent Normal Operation (30–40 RPM cycle) command to ESP32 over Wi-Fi.",
            }
        sim_st = runtime.simulator.start("NORMAL", "nominal_run", {"commanded_rpm": 35.0, "fault_latched": False})
        if runtime.safety_engine.latest_state:
            runtime.ws_hub.broadcast_threadsafe(runtime.safety_engine.latest_state)
        return {
            "accepted": True,
            "action": action,
            "mode": mode,
            "simulation": sim_st,
            "resolved_incidents": resolved_ids,
            "detail": "Simulator started in Normal Operation (30–40 RPM cycle).",
        }

    if action == "MECHANICAL_FAULT":
        if mode == "HARDWARE_DEMO":
            if runtime.simulator.active:
                runtime.simulator.stop()
            if runtime.serial_manager.is_connected:
                res = runtime.hardware_demo.start_demo(
                    scenario="MECHANICAL_FAULT",
                    subtype="overspeed_above_50",
                    target_rpm=55.0,
                    latest_state=runtime.safety_engine.latest_state or None,
                    db=db,
                    arm_hardware=True,
                )
                return {**res, "action": action, "mode": mode}
            wifi_cmd = runtime.enqueue_wifi_command("TRIGGER_MECH_FAULT", {"overspeed_limit": 50}, scenario="MECHANICAL_FAULT")
            return {
                "accepted": True,
                "action": action,
                "mode": mode,
                "wifi_command": wifi_cmd,
                "detail": "Sent Mechanical Fault test command to ESP32 over Wi-Fi: motor will gradually ramp past 50 RPM, trip overspeed protection, and log an incident + PDF report.",
            }
        sim_st = runtime.simulator.start("MECHANICAL_FAULT", "overspeed_above_50", {"commanded_rpm": 35.0, "fault_latched": False})
        return {
            "accepted": True,
            "action": action,
            "mode": mode,
            "simulation": sim_st,
            "detail": "Simulator started Mechanical Fault: RPM will gradually ramp past 50 RPM to trigger overspeed detection, Problem History entry, and PDF report.",
        }

    # MARK_FIXED: resolve all open/active incidents, clear latches, and return hardware/simulator to Normal
    if runtime.hardware_demo.mode == "HARDWARE_DEMO" and runtime.hardware_demo.active:
        runtime.hardware_demo.stop_demo(
            latest_state=runtime.safety_engine.latest_state or None,
            db=db,
        )

    sim_st = None
    if mode == "SIMULATION" or runtime.simulator.active:
        sim_st = runtime.simulator.mark_fixed()
        step_data = runtime.simulator.step_once()
        runtime.safety_engine.process_telemetry(
            step_data["telemetry"], source_mode="SIMULATION", simulated_attack=step_data["cyber_trigger"]
        )

    if mode == "HARDWARE_DEMO" or runtime.is_wifi_connected():
        wifi_cmd = runtime.enqueue_wifi_command("MARK_FIXED", {"min_rpm": 30, "max_rpm": 40}, scenario="NORMAL")
        if runtime.serial_manager.is_connected:
            runtime.motor_controller.validate_and_execute(cmd="RESET_FAULT", params={})

    resolved_ids = _resolve_open_incidents_and_reset_detectors(
        db,
        resolution_notes="Marked fixed by operator.",
        normal_running=bool(sim_st or wifi_cmd),
    )
    if runtime.safety_engine.latest_state:
        st = runtime.safety_engine.latest_state
        st["hardware_demo"] = {
            **runtime.hardware_demo.get_status(),
            "wifi_connected": runtime.is_wifi_connected(),
            "wifi_scenario": runtime.wifi_scenario,
        }
        runtime.ws_hub.broadcast_threadsafe(st)

    return {
        "accepted": True,
        "action": "MARK_FIXED",
        "mode": mode,
        "resolved_incidents": resolved_ids,
        "wifi_command": wifi_cmd,
        "simulation": sim_st,
        "detail": f"Resolved {len(resolved_ids)} incident(s) and restored Normal Operation (30–40 RPM).",
    }


@router.post("/simulation/start")
def simulation_start(req: SimulationRequest, request: Request, db: Database = Depends(get_db)):
    mode = (req.mode or "SIMULATION").upper()
    if mode == "HARDWARE_DEMO":
        client_host = request.client.host if request.client else ""
        is_local_origin = client_host in ("127.0.0.1", "::1", "localhost", "testclient") and not request.headers.get("x-forwarded-for")
        bearer = _extract_token(request.headers.get("authorization"), None)
        has_valid_jwt = bool(bearer and verify_access_token(bearer))
        if req.auth_token is not None:
            effective_token = req.auth_token
        elif has_valid_jwt or is_local_origin:
            effective_token = settings.operator_session_token
        else:
            effective_token = ""

        verdict = runtime.safety_engine.ids_monitor.inspect_incoming_command({
            "cmd_id": f"CMD-{uuid.uuid4().hex[:10].upper()}",
            "cmd": "START_DEMO",
            "auth_token": effective_token,
            "session_id": "REMOTE-DEMO" if not is_local_origin else "UI-OPERATOR-01",
            "seq": runtime.next_seq(),
            "params": {"arm_hardware": req.arm_hardware},
        })
        if verdict.detected:
            db["security_events"].insert_one({
                "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
                "device_id": settings.device_id,
                "timestamp": utcnow(),
                "source_mode": "HARDWARE_DEMO",
                "attack_type": verdict.attack_type,
                "classification": verdict.classification,
                "severity": verdict.severity,
                "blocked": True,
                "source_actor": client_host or "UNKNOWN_REMOTE",
                "description": f"Unauthorized HARDWARE_DEMO start rejected: {verdict.description}",
                "evidence_json": verdict.evidence,
            })
            return {
                "accepted": False,
                "blocked_by_ids": True,
                "status": "BLOCKED_BY_IDS",
                "detail": verdict.description,
                "hardware_demo": runtime.hardware_demo.get_status(),
            }

        if runtime.simulator.active:
            runtime.simulator.stop()
        target_rpm = float((req.params or {}).get("commanded_rpm", 100.0))
        res = runtime.hardware_demo.start_demo(
            scenario=req.scenario or "NORMAL",
            subtype=req.subtype or "normal_healthy",
            target_rpm=target_rpm,
            latest_state=runtime.safety_engine.latest_state or None,
            db=db,
            scenario_run_id=req.scenario_run_id,
            arm_hardware=req.arm_hardware,
            auth_token=effective_token,
        )
        if res.get("accepted") and runtime.safety_engine.latest_state and runtime.safety_engine.latest_state.get("telemetry"):
            st = runtime.safety_engine.process_telemetry(
                runtime.safety_engine.latest_state["telemetry"],
                source_mode="HARDWARE",
                hardware_demo_ctx=runtime.hardware_demo.get_runtime_context(),
            )
            if st.get("active_incident") and runtime.hardware_demo.scenario_run_id:
                runtime.hardware_demo.register_incident(
                    st["active_incident"]["incident_id"], runtime.hardware_demo.scenario_run_id
                )
            st["hardware_demo"] = runtime.hardware_demo.get_status()
            st["command_acknowledgement"] = runtime.hardware_demo.last_ack
            runtime.ws_hub.broadcast_threadsafe(st)
        return res

    if runtime.hardware_demo.mode == "HARDWARE_DEMO" and runtime.hardware_demo.active:
        return {
            "accepted": False,
            "status": "REJECTED",
            "detail": "Hardware Demo is currently active; stop/recover Hardware Demo before starting software simulation.",
        }
    return runtime.simulator.start(scenario=req.scenario, subtype=req.subtype, params=req.params)


@router.post("/simulation/update")
def simulation_update(req: SimulationRequest):
    mode = (req.mode or "SIMULATION").upper()
    if mode == "HARDWARE_DEMO" or runtime.hardware_demo.mode == "HARDWARE_DEMO":
        return {
            "accepted": False,
            "status": "REJECTED",
            "detail": "Live scenario mutating is disabled during active HARDWARE_DEMO; stop & recover to run another scenario.",
            "hardware_demo": runtime.hardware_demo.get_status(),
        }
    return runtime.simulator.update_config(scenario=req.scenario, subtype=req.subtype, params=req.params)


@router.post("/simulation/stop")
def simulation_stop(req: Optional[SimulationRequest] = None, db: Database = Depends(get_db)):
    req_mode = (req.mode if req and req.mode else "").upper()
    if req_mode == "HARDWARE_DEMO" or (not req_mode and runtime.hardware_demo.mode == "HARDWARE_DEMO"):
        res = runtime.hardware_demo.stop_demo(
            latest_state=runtime.safety_engine.latest_state or None,
            db=db,
            auth_token=req.auth_token if req else None,
        )
        if runtime.safety_engine.latest_state:
            st = runtime.safety_engine.latest_state
            if res.get("recovered"):
                st["operational_state"] = "NORMAL"
                st["system_state"] = "READY"
                st["active_incident"] = None
                st["scenario_active"] = False
                st["scenario_name"] = None
                st["simulated_evidence"] = None
                st["indicators"] = {"green_run": False, "red_stop": True, "yellow_alert": False, "buzzer": False}
                if isinstance(st.get("telemetry"), dict):
                    st["telemetry"]["fault_latched"] = False
                    st["telemetry"]["system_state"] = "READY"
            st["hardware_demo"] = runtime.hardware_demo.get_status()
            st["command_acknowledgement"] = runtime.hardware_demo.last_ack
            runtime.ws_hub.broadcast_threadsafe(st)
        return res
    return runtime.simulator.stop()


@router.post("/simulation/step")
def simulation_step_once():
    step_data = runtime.simulator.step_once()
    state = runtime.safety_engine.process_telemetry(
        step_data["telemetry"], source_mode="SIMULATION", simulated_attack=step_data["cyber_trigger"]
    )
    return state


# --- Live WebSocket ---
@ws_router.websocket("/ws/live")
async def websocket_live(websocket: WebSocket):
    if settings.auth_enforce_api:
        token = _extract_token(websocket.headers.get("authorization"), websocket.query_params.get("token"))
        if not verify_access_token(token):
            await websocket.close(code=1008)
            return
    await runtime.ws_hub.connect(websocket)
    try:
        state = runtime.safety_engine.sync_from_db(get_database())
        if state:
            await websocket.send_json(state)
        while True:
            # Keep connection open; ignore client pings or receive keepalives
            await websocket.receive_text()
    except WebSocketDisconnect:
        runtime.ws_hub.disconnect(websocket)
    except Exception:
        runtime.ws_hub.disconnect(websocket)
