import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from pymongo.database import Database

from backend.config import settings
from backend.cybersecurity.ids_monitor import CyberSecurityMonitor
from backend.hardware.motor_controller import MotorController


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class HardwareDemoCoordinator:
    """Centralized coordinator for explicitly armed HARDWARE_DEMO execution
    and two-step recovery (Resolve Incident + Stop Simulation -> RESET_FAULT).

    Strictly separate from isolated software SIMULATION mode.
    Genuine hardware faults always abort active demonstrations immediately.
    """

    VALID_SCENARIOS = {"NORMAL", "MECHANICAL_FAULT", "SENSOR_FAULT", "CYBERATTACK"}

    def __init__(
        self,
        motor_controller: MotorController,
        ids_monitor: CyberSecurityMonitor,
    ):
        self.motor_controller = motor_controller
        self.ids_monitor = ids_monitor
        self._lock = threading.RLock()

        self.active: bool = False
        self.mode: str = "NONE"  # NONE | HARDWARE_DEMO
        self.scenario: str = "NONE"
        self.subtype: str = "NONE"
        self.scenario_run_id: Optional[str] = None
        self.target_rpm: float = 100.0
        self.duration_ms: int = settings.demo_duration_ms
        self.demo_state: str = "IDLE"  # IDLE | NORMAL_CONTINUOUS | DEMO_ACTIVE | FAULT_LATCHED | STOPPED_PENDING_RESET | ABORTED_REAL_FAULT
        self.started_at: Optional[datetime] = None
        self.started_monotonic: Optional[float] = None
        self.incident_resolved: bool = False
        self.simulation_stopped: bool = False
        self.active_incident_id: Optional[str] = None
        self.simulated_evidence: Optional[Dict[str, Any]] = None
        self.rejected_command: Optional[Dict[str, Any]] = None
        self.last_ack: Optional[Dict[str, Any]] = None
        self.last_recovery_error: Optional[str] = None
        self._seen_run_ids: set[str] = set()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            elapsed_ms = 0
            remaining_ms = 0
            if self.active and self.scenario != "NORMAL" and self.started_monotonic is not None:
                if self.demo_state == "DEMO_ACTIVE":
                    elapsed_ms = int(min(self.duration_ms, (time.monotonic() - self.started_monotonic) * 1000.0))
                    remaining_ms = max(0, self.duration_ms - elapsed_ms)
                elif self.demo_state in ("FAULT_LATCHED", "STOPPED_PENDING_RESET"):
                    elapsed_ms = self.duration_ms
                    remaining_ms = 0

            return {
                "active": self.active,
                "mode": self.mode,
                "scenario": self.scenario,
                "subtype": self.subtype,
                "scenario_run_id": self.scenario_run_id,
                "demo_state": self.demo_state,
                "target_rpm": self.target_rpm,
                "duration_ms": self.duration_ms,
                "elapsed_ms": elapsed_ms,
                "remaining_ms": remaining_ms,
                "incident_resolved": self.incident_resolved,
                "simulation_stopped": self.simulation_stopped,
                "active_incident_id": self.active_incident_id,
                "recovery_ready": self.incident_resolved and self.simulation_stopped,
                "last_recovery_error": self.last_recovery_error,
                "last_ack": self.last_ack,
                "simulated_evidence": self.simulated_evidence,
                "rejected_command": self.rejected_command,
                "hardware_connected": self.motor_controller.serial.is_connected,
                "heartbeat_fresh": self.motor_controller.serial.is_heartbeat_fresh(),
                "hardware_armed": self.motor_controller.last_known_armed,
                "operating_mode": self.motor_controller.last_known_operating_mode,
            }

    def get_runtime_context(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self.active and self.demo_state not in ("FAULT_LATCHED", "STOPPED_PENDING_RESET"):
                return None
            return {
                "active": self.active,
                "scenario": self.scenario,
                "subtype": self.subtype,
                "scenario_run_id": self.scenario_run_id,
                "demo_state": self.demo_state,
                "simulated_evidence": dict(self.simulated_evidence) if self.simulated_evidence else None,
                "rejected_command": dict(self.rejected_command) if self.rejected_command else None,
                "incident_resolved": self.incident_resolved,
                "simulation_stopped": self.simulation_stopped,
            }

    def arm_hardware(
        self,
        armed: bool,
        latest_state: Optional[Dict[str, Any]],
        auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if not self.motor_controller.serial.is_connected:
                return {"accepted": False, "status": "DISCONNECTED", "detail": "ESP32 USB serial is not connected."}
            if armed:
                if self.motor_controller.operating_mode_confirmed and self.motor_controller.last_known_operating_mode == "STANDALONE":
                    return {
                        "accepted": False,
                        "status": "REJECTED",
                        "detail": "ESP32 is in STANDALONE mode. Switch operating_mode to WEBSITE_CONTROLLED first.",
                    }
                if not self.motor_controller.serial.is_heartbeat_fresh():
                    return {"accepted": False, "status": "REJECTED", "detail": "Heartbeat missing or stale; fresh ESP32 telemetry required before arming."}
                if self.motor_controller.last_known_fault_latched:
                    return {"accepted": False, "status": "REJECTED", "detail": "Fault latch active; complete recovery before arming."}
                if latest_state and latest_state.get("sensor_report") and not latest_state["sensor_report"].get("overall_healthy", False):
                    return {"accepted": False, "status": "REJECTED", "detail": "One or more physical sensors are unhealthy; cannot arm."}

            ack = self.motor_controller.validate_and_execute(
                cmd="ARM_HARDWARE",
                params={"armed": armed},
                auth_token=auth_token,
            )
            self.last_ack = ack
            return ack

    def start_demo(
        self,
        scenario: str,
        subtype: str,
        target_rpm: float,
        latest_state: Optional[Dict[str, Any]],
        db: Optional[Database] = None,
        scenario_run_id: Optional[str] = None,
        arm_hardware: bool = False,
        auth_token: Optional[str] = None,
        operator_id: str = "UI-OPERATOR-01",
    ) -> Dict[str, Any]:
        with self._lock:
            sc = (scenario or "NORMAL").upper()
            if sc not in self.VALID_SCENARIOS:
                return {"accepted": False, "status": "REJECTED", "detail": f"Unsupported scenario '{sc}'."}

            if self.demo_state in ("DEMO_ACTIVE", "NORMAL_CONTINUOUS", "FAULT_LATCHED", "STOPPED_PENDING_RESET"):
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": f"Another hardware demonstration is active or awaiting recovery ({self.demo_state}).",
                }

            run_id = scenario_run_id or f"HWDEMO-{_utcnow().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"
            if run_id in self._seen_run_ids:
                return {"accepted": False, "status": "REJECTED", "detail": f"Duplicate scenario_run_id '{run_id}' rejected."}

            if not self.motor_controller.serial.is_connected:
                return {"accepted": False, "status": "DISCONNECTED", "detail": "ESP32 USB serial must be connected for HARDWARE_DEMO."}

            if not self.motor_controller.serial.is_heartbeat_fresh():
                return {"accepted": False, "status": "REJECTED", "detail": "ESP32 heartbeat/telemetry is stale; wait for fresh sensor packets."}

            if self.motor_controller.operating_mode_confirmed and self.motor_controller.last_known_operating_mode == "STANDALONE":
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": "ESP32 is in STANDALONE mode. Switch to WEBSITE_CONTROLLED mode first before starting HARDWARE_DEMO.",
                }

            if self.motor_controller.last_known_fault_latched:
                return {"accepted": False, "status": "REJECTED", "detail": "Unresolved hardware fault latch active; resolve and reset first."}

            if not latest_state or not latest_state.get("telemetry"):
                return {"accepted": False, "status": "REJECTED", "detail": "No fresh physical sensor measurements available yet."}

            sensor_report = latest_state.get("sensor_report") or {}
            if not sensor_report.get("overall_healthy", False):
                fault_s = (sensor_report.get("primary_fault") or {}).get("sensor_uid", "unknown sensor")
                return {"accepted": False, "status": "REJECTED", "detail": f"Required physical sensor unhealthy ({fault_s})."}

            # Verify explicit hardware arming (or explicitly arm if operator requested)
            if not self.motor_controller.last_known_armed:
                if not arm_hardware:
                    return {"accepted": False, "status": "REJECTED", "detail": "Hardware is not armed. Arm hardware first before starting HARDWARE_DEMO."}
                arm_ack = self.arm_hardware(True, latest_state=latest_state, auth_token=auth_token)
                if not arm_ack.get("accepted"):
                    return arm_ack

            # Validate RPM limits & configurable demo speed reduction from DB calibration or config
            min_rpm, max_rpm = settings.min_safe_rpm, settings.max_safe_rpm
            speed_reduction = 0.65
            if db is not None:
                try:
                    cal = db["calibration_settings"].find_one({"device_id": settings.device_id})
                    if cal:
                        min_rpm = float(cal.get("min_safe_rpm", min_rpm))
                        max_rpm = float(cal.get("max_safe_rpm", max_rpm))
                        raw_sr = cal.get("demo_speed_reduction_factor")
                        if raw_sr is not None:
                            speed_reduction = max(0.30, min(0.90, float(raw_sr)))
                except Exception:
                    pass
            if target_rpm < min_rpm or target_rpm > max_rpm:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "detail": f"Target RPM {target_rpm} outside configured safe bounds [{min_rpm}, {max_rpm}].",
                }

            # Prepare scenario-specific labelled synthetic evidence (never mutating genuine telemetry!)
            rejected_cmd_info = None
            sim_evidence = None
            sub = subtype or ("nominal_run" if sc == "NORMAL" else sc.lower())

            if sc == "MECHANICAL_FAULT":
                bounded_demo_rpm = max(min_rpm, round(target_rpm * speed_reduction, 1))
                sim_evidence = {
                    "kind": "SYNTHETIC_MECHANICAL_DEMO",
                    "scenario": sc,
                    "subtype": sub,
                    "affected_component": self._component_for_mech(sub),
                    "explanation": (
                        f"Bounded 4-second hardware demonstration of '{sub.replace('_', ' ')}'. "
                        f"Motor speed reduced safely to ~{int(round(speed_reduction * 100))}% ({bounded_demo_rpm} RPM) while preserving genuine physical sensor telemetry."
                    ),
                    "injected_parameters": {
                        "demo_speed_reduction_factor": speed_reduction,
                        "bounded_demo_target_rpm": bounded_demo_rpm,
                        "physical_jam_applied": False,
                    },
                }
            elif sc == "SENSOR_FAULT":
                sim_evidence = {
                    "kind": "SYNTHETIC_SENSOR_DEMO",
                    "scenario": sc,
                    "subtype": sub,
                    "injected_channel": "DS18B20_2",
                    "affected_component": f"{settings.device_id}:DS18B20_2:GPIO4",
                    "explanation": (
                        "Labelled 4-second simulated DS18B20 Sensor 2 failure (e.g., CRC/disconnect fault) "
                        "while DS18B20 Sensor 1 and Sensor 2 genuine physical temperatures remain untouched."
                    ),
                    "injected_fault_status": "DISCONNECTED",
                }
            elif sc == "CYBERATTACK":
                # Run isolated command-validation test against IDS without ever forwarding to BTS7960
                test_payload = self._build_cyber_probe(sub)
                verdict = self.ids_monitor.inspect_incoming_command(test_payload)
                rejected_cmd_info = {
                    "cmd": test_payload.get("cmd"),
                    "target_rpm": (test_payload.get("params") or {}).get("target_rpm"),
                    "session_id": test_payload.get("session_id"),
                    "attack_type": verdict.attack_type,
                    "classification": verdict.classification,
                    "rejection_reason": verdict.description,
                    "blocked": True,
                    "motor_actuated": False,
                }
                if db is not None:
                    try:
                        db["security_events"].insert_one({
                            "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
                            "device_id": settings.device_id,
                            "timestamp": _utcnow(),
                            "source_mode": "HARDWARE_DEMO",
                            "scenario_run_id": run_id,
                            "attack_type": verdict.attack_type,
                            "classification": verdict.classification,
                            "severity": verdict.severity,
                            "blocked": True,
                            "source_actor": f"DEMO_PROBE:{operator_id}",
                            "description": verdict.description,
                            "evidence_json": {**verdict.evidence, "scenario_run_id": run_id, "isolated_test": True},
                        })
                    except Exception:
                        pass
                sim_evidence = {
                    "kind": "SYNTHETIC_CYBERATTACK_DEMO",
                    "scenario": sc,
                    "subtype": sub,
                    "affected_component": "Control & Telemetry Authentication Layer",
                    "explanation": (
                        f"Isolated unauthorized/invalid command test blocked by IDS ({verdict.attack_type}): "
                        f"{verdict.description} Unsafe command never actuated the physical motor."
                    ),
                    "rejected_command": rejected_cmd_info,
                }

            # Dispatch START_DEMO to ESP32
            ack = self.motor_controller.validate_and_execute(
                cmd="START_DEMO",
                params={
                    "scenario_run_id": run_id,
                    "scenario": sc,
                    "subtype": sub,
                    "target_rpm": target_rpm,
                    "duration_ms": self.duration_ms,
                },
                min_safe_rpm=min_rpm,
                max_safe_rpm=max_rpm,
                auth_token=auth_token,
            )
            self.last_ack = ack
            if not ack.get("accepted"):
                return ack

            self._seen_run_ids.add(run_id)
            self.active = True
            self.mode = "HARDWARE_DEMO"
            self.scenario = sc
            self.subtype = sub
            self.scenario_run_id = run_id
            self.target_rpm = target_rpm
            self.started_at = _utcnow()
            self.started_monotonic = time.monotonic()
            self.demo_state = "NORMAL_CONTINUOUS" if sc == "NORMAL" else "DEMO_ACTIVE"
            self.incident_resolved = False
            self.simulation_stopped = False
            self.active_incident_id = None
            self.simulated_evidence = sim_evidence
            self.rejected_command = rejected_cmd_info
            self.last_recovery_error = None

            if db is not None:
                try:
                    db["scenario_runs"].insert_one({
                        "scenario_run_id": run_id,
                        "device_id": settings.device_id,
                        "mode": "HARDWARE_DEMO",
                        "scenario": sc,
                        "subtype": sub,
                        "target_rpm": target_rpm,
                        "duration_ms": 0 if sc == "NORMAL" else self.duration_ms,
                        "operator_id": operator_id,
                        "status": self.demo_state,
                        "started_at": self.started_at,
                        "ended_at": None,
                        "simulated_evidence_json": sim_evidence,
                    })
                except Exception:
                    pass

            return {"accepted": True, **ack, "demo": self.get_status()}

    def on_hardware_telemetry(self, telemetry: Dict[str, Any], db: Optional[Database] = None) -> None:
        with self._lock:
            if self.mode != "HARDWARE_DEMO":
                return

            genuine_fault = bool(telemetry.get("genuine_fault_active", False))
            fault_latched = bool(telemetry.get("fault_latched", False))
            fault_reason = str(telemetry.get("fault_reason") or "")
            esp_scenario_state = str(telemetry.get("scenario_state") or "")

            if genuine_fault:
                # Real hardware fault overrides any demo immediately
                self.demo_state = "ABORTED_REAL_FAULT"
                self.active = False
                self.simulated_evidence = None
                self.last_recovery_error = f"Genuine hardware fault active: {fault_reason}"
                self._update_run_doc(db, status="ABORTED_REAL_FAULT", ended=True)
                return

            if fault_latched and (fault_reason.startswith("DEMO_") or esp_scenario_state in ("FAULT_LATCHED", "STOPPED_PENDING_RESET")):
                if self.simulation_stopped:
                    self.demo_state = "STOPPED_PENDING_RESET"
                else:
                    self.demo_state = "FAULT_LATCHED"
                self._update_run_doc(db, status=self.demo_state, ended=False)

    def on_esp32_boot(self, db: Optional[Database] = None) -> None:
        with self._lock:
            if self.mode == "HARDWARE_DEMO":
                self._update_run_doc(db, status="ESP32_REBOOTED", ended=True)
                self._clear_state_to_idle()

    def register_incident(self, incident_id: str, scenario_run_id: Optional[str]) -> None:
        with self._lock:
            if scenario_run_id and scenario_run_id == self.scenario_run_id:
                self.active_incident_id = incident_id

    def stop_demo(
        self,
        latest_state: Optional[Dict[str, Any]],
        db: Optional[Database] = None,
        auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if self.mode != "HARDWARE_DEMO" and self.demo_state == "IDLE":
                return {"accepted": False, "status": "IDLE", "detail": "No active hardware demonstration."}

            ack = self.motor_controller.validate_and_execute(
                cmd="STOP_DEMO",
                params={},
                auth_token=auth_token,
            )
            self.last_ack = ack
            self.simulation_stopped = True

            # Normal continuous demo has no fault latch -> finishes cleanly on Stop
            if self.scenario == "NORMAL" and not self.motor_controller.last_known_fault_latched:
                self._update_run_doc(db, status="COMPLETED", ended=True)
                self._clear_state_to_idle()
                return {"accepted": ack.get("accepted", True), **ack, "demo": self.get_status(), "recovered": True}

            if self.demo_state == "FAULT_LATCHED":
                self.demo_state = "STOPPED_PENDING_RESET"

            # Check if both Resolve Incident and Stop Simulation are now satisfied
            if self.incident_resolved and self.simulation_stopped:
                return self._attempt_recovery(latest_state=latest_state, db=db, auth_token=auth_token)

            self._update_run_doc(db, status=self.demo_state, ended=False)
            return {
                "accepted": ack.get("accepted", True),
                **ack,
                "recovered": False,
                "detail": "Simulation stopped. Resolve the active incident to complete safe hardware recovery.",
                "demo": self.get_status(),
            }

    def mark_incident_resolved(
        self,
        incident_id: str,
        latest_state: Optional[Dict[str, Any]],
        db: Optional[Database] = None,
        auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if self.mode != "HARDWARE_DEMO":
                return {"handled": False, "recovered": False, "demo": self.get_status()}
            if self.active_incident_id and incident_id != self.active_incident_id:
                return {"handled": False, "recovered": False, "demo": self.get_status()}

            self.incident_resolved = True
            if self.incident_resolved and self.simulation_stopped:
                res = self._attempt_recovery(latest_state=latest_state, db=db, auth_token=auth_token)
                return {"handled": True, **res}

            return {
                "handled": True,
                "recovered": False,
                "detail": "Incident resolved. Stop the active Hardware Demo to complete safe recovery.",
                "demo": self.get_status(),
            }

    def _attempt_recovery(
        self,
        latest_state: Optional[Dict[str, Any]],
        db: Optional[Database],
        auth_token: Optional[str],
    ) -> Dict[str, Any]:
        # 1. Verify ESP32 connection & heartbeat freshness
        if not self.motor_controller.serial.is_connected:
            msg = "Recovery blocked: ESP32 USB serial is disconnected."
            self.last_recovery_error = msg
            return {"accepted": False, "recovered": False, "status": "DISCONNECTED", "detail": msg, "demo": self.get_status()}

        if not self.motor_controller.serial.is_heartbeat_fresh():
            msg = "Recovery blocked: ESP32 heartbeat is stale or missing."
            self.last_recovery_error = msg
            return {"accepted": False, "recovered": False, "status": "REJECTED", "detail": msg, "demo": self.get_status()}

        # 2. Verify fresh physical sensors & no genuine active fault
        if not latest_state or not latest_state.get("telemetry"):
            msg = "Recovery blocked: Fresh physical sensor telemetry unavailable."
            self.last_recovery_error = msg
            return {"accepted": False, "recovered": False, "status": "REJECTED", "detail": msg, "demo": self.get_status()}

        tel = latest_state["telemetry"]
        if bool(tel.get("genuine_fault_active", False)):
            msg = f"Recovery blocked: Genuine hardware fault still active ({tel.get('fault_reason', 'UNKNOWN')})."
            self.last_recovery_error = msg
            return {"accepted": False, "recovered": False, "status": "REJECTED", "detail": msg, "demo": self.get_status()}

        sensor_report = latest_state.get("sensor_report") or {}
        if not sensor_report.get("overall_healthy", False):
            fault_s = (sensor_report.get("primary_fault") or {}).get("sensor_uid", "sensor")
            msg = f"Recovery blocked: Physical sensor fault present ({fault_s})."
            self.last_recovery_error = msg
            return {"accepted": False, "recovered": False, "status": "REJECTED", "detail": msg, "demo": self.get_status()}

        # 3. Issue authorized RESET_FAULT to ESP32 and require positive ACK confirming latch cleared
        reset_ack = self.motor_controller.validate_and_execute(
            cmd="RESET_FAULT",
            params={},
            auth_token=auth_token,
        )
        self.last_ack = reset_ack
        if not reset_ack.get("accepted") or bool(reset_ack.get("fault_latched", False)):
            msg = f"Recovery blocked: ESP32 rejected RESET_FAULT ({reset_ack.get('detail', 'unknown error')})."
            self.last_recovery_error = msg
            return {"accepted": False, "recovered": False, **reset_ack, "detail": msg, "demo": self.get_status()}

        self._update_run_doc(db, status="RECOVERED", ended=True)
        self._clear_state_to_idle()
        return {
            "accepted": True,
            "recovered": True,
            **reset_ack,
            "detail": "Hardware fault latch cleared. System is READY (motor remains stopped until explicit Start Motor).",
            "demo": self.get_status(),
        }

    def _clear_state_to_idle(self) -> None:
        self.active = False
        self.mode = "NONE"
        self.scenario = "NONE"
        self.subtype = "NONE"
        self.scenario_run_id = None
        self.demo_state = "IDLE"
        self.incident_resolved = False
        self.simulation_stopped = False
        self.active_incident_id = None
        self.simulated_evidence = None
        self.rejected_command = None
        self.last_recovery_error = None
        self.started_at = None
        self.started_monotonic = None

    def _update_run_doc(self, db: Optional[Database], status: str, ended: bool) -> None:
        if db is None or not self.scenario_run_id:
            return
        try:
            updates: Dict[str, Any] = {"status": status}
            if ended:
                updates["ended_at"] = _utcnow()
            db["scenario_runs"].update_one(
                {"scenario_run_id": self.scenario_run_id},
                {"$set": updates},
            )
        except Exception:
            pass

    @staticmethod
    def _component_for_mech(subtype: str) -> str:
        mapping = {
            "motor_overload": "12V DC Geared Motor / Drive Roller",
            "motor_stall": "12V DC Geared Motor / Gearbox",
            "conveyor_blockage": "Conveyor Belt / Rollers / Drive Train",
            "bearing_wear": "Roller Bearings / Motor Shaft Bearing",
            "motor_imbalance": "Motor Coupling / Drive Roller",
            "motor_overheating": "12V DC Geared Motor Winding",
            "mechanical_friction": "Conveyor Belt / Guide Rails / Idle Roller",
        }
        return mapping.get(subtype, "Conveyor Drive Train")

    @staticmethod
    def _build_cyber_probe(subtype: str) -> Dict[str, Any]:
        if subtype == "command_manipulation":
            return {
                "cmd_id": f"PROBE-{uuid.uuid4().hex[:8].upper()}",
                "cmd": "START_MOTOR",
                "auth_token": settings.operator_session_token,
                "session_id": "DEMO-CYBER-PROBE",
                "seq": 999999,
                "hmac_signature": "0" * 64,
                "params": {"target_rpm": 420.0},
            }
        if subtype == "replay_attempt":
            return {
                "cmd_id": "CMD-REPLAY-PROBE",
                "cmd": "START_MOTOR",
                "auth_token": settings.operator_session_token,
                "session_id": "DEMO-CYBER-PROBE",
                "seq": 0,
                "params": {"target_rpm": 120.0},
            }
        return {
            "cmd_id": f"PROBE-{uuid.uuid4().hex[:8].upper()}",
            "cmd": "START_MOTOR",
            "auth_token": "INVALID-ROGUE-TOKEN",
            "session_id": "DEMO-CYBER-PROBE",
            "seq": 1,
            "params": {"target_rpm": 120.0},
        }
