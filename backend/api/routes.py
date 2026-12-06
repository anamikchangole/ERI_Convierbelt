import asyncio
import csv
import io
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
from backend.database.session import get_database, get_db
from backend.diagnostics.safety_engine import SafetyEngine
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


class CalibrationUpdateRequest(BaseModel):
    ina226_shunt_ohms: float = Field(gt=0.0001, le=10.0)
    ina226_max_expected_current_a: float = Field(gt=0.05, le=50.0)
    hall_pulses_per_rev: int = Field(ge=1, le=64)
    max_safe_rpm: float = Field(ge=20.0, le=500.0)
    min_safe_rpm: float = Field(ge=5.0, le=100.0)
    max_safe_current_a: float = Field(gt=0.2, le=30.0)
    max_safe_temp_c: float = Field(gt=25.0, le=120.0)
    max_safe_vibration_rms: float = Field(gt=0.1, le=20.0)
    heartbeat_timeout_sec: float = Field(ge=1.0, le=60.0)
    redundant_sensors_json: Dict[str, Any] = Field(default_factory=dict)


class LabelObservationRequest(BaseModel):
    reading_id: int
    label: str
    run_id: Optional[str] = None


class TelemetryIngestRequest(BaseModel):
    device_id: str = settings.device_id
    source_mode: str = "HARDWARE"
    sequence: int = 0
    commanded_rpm: float = 0.0
    actual_rpm: float = 0.0
    motor_current: float = 0.0
    motor_voltage: float = 12.0
    motor_power: Optional[float] = None
    temperature: float = 28.0
    vibration_rms: float = 0.0
    acceleration_x: float = 0.0
    acceleration_y: float = 0.0
    acceleration_z: float = 9.81
    pwm_duty: int = 0
    motor_status: Optional[str] = None
    fault_latched: bool = False
    sensor_health: Optional[Dict[str, str]] = None
    heartbeat_age_ms: int = 200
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
        self.serial_manager = SerialManager(on_telemetry=self._handle_hardware_telemetry)
        self.motor_controller = MotorController(self.serial_manager)
        self.safety_engine = SafetyEngine(self.motor_controller)
        self.simulator = SimulationEngine(on_telemetry=self._handle_sim_telemetry)
        self.mqtt_transport = MqttTlsTransport(on_telemetry=self._handle_hardware_telemetry)
        self._cmd_seq_counter = 0

    def next_seq(self) -> int:
        self._cmd_seq_counter += 1
        return self._cmd_seq_counter

    def _handle_hardware_telemetry(self, telemetry: Dict[str, Any]) -> None:
        # Hardware telemetry always enters as HARDWARE mode; ignore if user is strictly running simulation preview
        state = self.safety_engine.process_telemetry(telemetry, source_mode="HARDWARE")
        self.ws_hub.broadcast_threadsafe(state)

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
    total_incidents = db["incidents"].count_documents({})
    open_incidents = db["incidents"].count_documents({"resolution_status": "OPEN"})
    return {
        "live": state,
        "hardware": runtime.serial_manager.get_status(),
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
    if req.mode == "SIMULATION" or runtime.simulator.active:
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

    motor_voltage = float(req.motor_voltage)
    motor_power = (
        float(req.motor_power)
        if req.motor_power is not None
        else round(motor_voltage * float(req.motor_current), 3)
    )
    motor_status = req.motor_status or ("RUNNING" if req.actual_rpm > 0.5 or req.commanded_rpm > 0.5 else "STOPPED")
    payload: Dict[str, Any] = {
        "device_id": req.device_id,
        "sequence": req.sequence,
        "commanded_rpm": req.commanded_rpm,
        "actual_rpm": req.actual_rpm,
        "motor_current": req.motor_current,
        "motor_voltage": motor_voltage,
        "motor_power": motor_power,
        "temperature": req.temperature,
        "vibration_rms": req.vibration_rms,
        "acceleration_x": req.acceleration_x,
        "acceleration_y": req.acceleration_y,
        "acceleration_z": req.acceleration_z,
        "pwm_duty": req.pwm_duty,
        "motor_status": motor_status,
        "fault_latched": req.fault_latched,
        "sensor_health": req.sensor_health
        or {"INA226": "HEALTHY", "MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "A3144": "HEALTHY"},
        "heartbeat_age_ms": req.heartbeat_age_ms,
    }
    state = runtime.safety_engine.process_telemetry(payload, source_mode=req.source_mode)
    runtime.ws_hub.broadcast_threadsafe(state)
    return state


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
        cur = float(r.get("motor_current", 0.0) or 0.0)
        volt = float(r.get("motor_voltage", 12.0 if (act_rpm > 0 or cur > 0) else 0.0) or 0.0)
        items.append(
            {
                "id": r.get("reading_id", 0),
                "timestamp": ts.isoformat(),
                "source_mode": r.get("source_mode", "HARDWARE"),
                "sequence": int(r.get("sequence", 0) or 0),
                "commanded_rpm": cmd_rpm,
                "actual_rpm": act_rpm,
                "rpm_deviation": float(r.get("rpm_deviation", round(cmd_rpm - act_rpm, 2)) or 0.0),
                "motor_current": cur,
                "motor_voltage": volt,
                "motor_power": float(r.get("motor_power") if r.get("motor_power") is not None else round(volt * cur, 3)),
                "temperature": float(r.get("temperature", 0.0) or 0.0),
                "vibration_rms": float(r.get("vibration_rms", 0.0) or 0.0),
                "acceleration_x": float(r.get("acceleration_x", 0.0) or 0.0),
                "acceleration_y": float(r.get("acceleration_y", 0.0) or 0.0),
                "acceleration_z": float(r.get("acceleration_z", 9.81) or 9.81),
                "pwm_duty": int(r.get("pwm_duty", 0) or 0),
                "motor_status": r.get("motor_status") or ("RUNNING" if act_rpm > 0.5 else "STOPPED"),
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
        "rpm_deviation", "motor_current", "motor_voltage", "motor_power",
        "temperature", "vibration_rms", "acceleration_x", "acceleration_y", "acceleration_z",
        "pwm_duty", "motor_status", "comm_latency_ms", "human_label",
    ])
    for r in rows:
        ts = coerce_utc(r.get("timestamp")) or (r["_id"].generation_time if hasattr(r.get("_id"), "generation_time") else utcnow())
        writer.writerow([
            r.get("reading_id", 0), ts.isoformat(), r.get("source_mode", "HARDWARE"), r.get("sequence", 0), r.get("commanded_rpm", 0.0),
            r.get("actual_rpm", 0.0), r.get("rpm_deviation", 0.0), r.get("motor_current", 0.0), r.get("motor_voltage", 12.0), r.get("motor_power", 0.0),
            r.get("temperature", 0.0), r.get("vibration_rms", 0.0), r.get("acceleration_x", 0.0), r.get("acceleration_y", 0.0), r.get("acceleration_z", 9.81),
            r.get("pwm_duty", 0), r.get("motor_status", "STOPPED"), r.get("comm_latency_ms", 0.0), r.get("human_label") or "",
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
        "motor_current": row["motor_current"],
        "motor_voltage": row["motor_voltage"],
        "motor_power": row["motor_power"],
        "temperature": row["temperature"],
        "vibration_rms": row["vibration_rms"],
        "acceleration_x": row["acceleration_x"],
        "acceleration_y": row["acceleration_y"],
        "acceleration_z": row["acceleration_z"],
        "pwm_duty": row["pwm_duty"],
        "sensor_health": {"INA226": "HEALTHY", "MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "A3144": "HEALTHY"},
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
                "ai_prediction": i.get("ai_prediction_json"),
                "shap_explanation": i.get("shap_explanation_json"),
                "deterministic_evidence": i.get("deterministic_evidence_json"),
                "security_evidence": i.get("security_evidence_json"),
                "readings_before": i.get("readings_before_json"),
                "readings_during": i.get("readings_during_json"),
            }
            for i in items
        ],
    }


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
    return {"incident_id": incident_id, "resolution_status": req.resolution_status, "is_active": new_active}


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
    if not rec or not Path(rec["file_path"]).exists():
        raise HTTPException(status_code=404, detail="Report file not found")
    media_types = {
        "PDF": "application/pdf",
        "HTML": "text/html",
        "JSON": "application/json",
        "CSV": "text/csv",
    }
    return FileResponse(
        path=rec["file_path"],
        filename=Path(rec["file_path"]).name,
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
    runtime.safety_engine.reset_runtime()

    for col_name in (
        "xai_explanations",
        "ai_predictions",
        "reports",
        "incidents",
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
        "ina226_shunt_ohms": cal["ina226_shunt_ohms"],
        "ina226_max_expected_current_a": cal["ina226_max_expected_current_a"],
        "hall_pulses_per_rev": cal["hall_pulses_per_rev"],
        "max_safe_rpm": cal["max_safe_rpm"],
        "min_safe_rpm": cal["min_safe_rpm"],
        "max_safe_current_a": cal["max_safe_current_a"],
        "max_safe_temp_c": cal["max_safe_temp_c"],
        "max_safe_vibration_rms": cal["max_safe_vibration_rms"],
        "heartbeat_timeout_sec": cal["heartbeat_timeout_sec"],
        "redundant_sensors_json": cal.get("redundant_sensors_json") or {},
    }


@router.put("/calibration")
def update_calibration(req: CalibrationUpdateRequest, db: Database = Depends(get_db)):
    db["calibration_settings"].update_one(
        {"device_id": settings.device_id},
        {
            "$set": {
                "device_id": settings.device_id,
                "ina226_shunt_ohms": req.ina226_shunt_ohms,
                "ina226_max_expected_current_a": req.ina226_max_expected_current_a,
                "hall_pulses_per_rev": req.hall_pulses_per_rev,
                "max_safe_rpm": req.max_safe_rpm,
                "min_safe_rpm": req.min_safe_rpm,
                "max_safe_current_a": req.max_safe_current_a,
                "max_safe_temp_c": req.max_safe_temp_c,
                "max_safe_vibration_rms": req.max_safe_vibration_rms,
                "heartbeat_timeout_sec": req.heartbeat_timeout_sec,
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
                "shunt_ohms": req.ina226_shunt_ohms,
                "max_current_a": req.ina226_max_expected_current_a,
                "pulses_per_rev": req.hall_pulses_per_rev,
                "limit_current_a": req.max_safe_current_a,
                "limit_temp_c": req.max_safe_temp_c,
                "limit_vib_rms": req.max_safe_vibration_rms,
                "limit_max_rpm": req.max_safe_rpm,
            },
        )
    return {"status": "updated", "hardware_sync": hw_sync}


# --- Simulation Endpoints (Strictly Isolated) ---
@router.get("/simulation/status")
def simulation_status():
    return runtime.simulator.get_status()


@router.post("/simulation/start")
def simulation_start(req: SimulationRequest):
    return runtime.simulator.start(scenario=req.scenario, subtype=req.subtype, params=req.params)


@router.post("/simulation/update")
def simulation_update(req: SimulationRequest):
    return runtime.simulator.update_config(scenario=req.scenario, subtype=req.subtype, params=req.params)


@router.post("/simulation/stop")
def simulation_stop():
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
