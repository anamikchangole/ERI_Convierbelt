import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

from pymongo import DESCENDING
from pymongo.database import Database

from backend.config import settings
from backend.cybersecurity.ids_monitor import CyberSecurityMonitor
from backend.database.models import coerce_utc
from backend.database.session import db_session, next_sequence_id
from backend.diagnostics.mechanical import MechanicalDiagnostics
from backend.diagnostics.sensor_health import SensorHealthMonitor
from backend.hardware.motor_controller import MotorController
from backend.ml.features import extract_feature_vector
from backend.ml.predictor import MLPredictor
from backend.reports.report_generator import ReportGenerator
from backend.xai.shap_explainer import ShapExplainerService


class SafetyEngine:
    """7-Layer Hybrid Fault Detection & Protection Orchestrator:
      1. Hardware-level protective rules
      2. Sensor health & plausibility checks
      3. Cross-parameter mechanical analysis
      4. Machine learning classification (Random Forest + Isolation Forest)
      5. Cybersecurity monitoring (IDS)
      6. Explainable AI (SHAP)
      7. Automatic protective response & deduplicated incident logging
    """

    def __init__(self, motor_controller: MotorController):
        self.motor_controller = motor_controller
        self.sensor_monitor = SensorHealthMonitor(device_id=settings.device_id)
        self.mechanical_diag = MechanicalDiagnostics()
        self.ids_monitor = CyberSecurityMonitor()
        self.ml_predictor = MLPredictor()
        self.shap_service = ShapExplainerService(self.ml_predictor.rf_model)
        self.report_generator = ReportGenerator()

        self._recent_telemetry: Deque[Dict[str, Any]] = deque(maxlen=120)
        self._last_temp: Optional[float] = None
        self._last_temp_ts: Optional[float] = None
        self._last_normal_snapshot: Optional[Dict[str, Any]] = None
        self._sample_counter: int = 0
        self._last_synced_doc_key: Optional[str] = None
        self.latest_state: Dict[str, Any] = {}

    def reload_models(self) -> None:
        self.ml_predictor.reload()
        self.shap_service.refresh_model(self.ml_predictor.rf_model)

    def reset_runtime(self) -> None:
        """Clear in-memory telemetry buffers, diagnostic histories, and latest_state."""
        self.sensor_monitor.reset()
        self.mechanical_diag.reset()
        self.ids_monitor.reset()
        self._recent_telemetry.clear()
        self._last_temp = None
        self._last_temp_ts = None
        self._last_normal_snapshot = None
        self._sample_counter = 0
        self._last_synced_doc_key = None
        self.latest_state = {}

    @staticmethod
    def _build_doc_key(doc: Dict[str, Any]) -> str:
        return "|".join(
            [
                str(doc.get("_id", "")),
                str(doc.get("timestamp", "")),
                str(doc.get("actual_rpm", "")),
                str(doc.get("motor_current", "")),
                str(doc.get("temperature", "")),
                str(doc.get("vibration_rms", "")),
            ]
        )

    def sync_from_db(self, db: Database) -> Optional[Dict[str, Any]]:
        """Ensure in-memory `latest_state` reflects the newest sensor reading in MongoDB.

        Handles server restarts and sensor documents inserted externally into MongoDB Atlas.
        Returns None cleanly when `sensor_readings` is empty (e.g., after zero reset).
        """
        latest_doc = db["sensor_readings"].find_one(
            {},
            sort=[("_id", DESCENDING)],
        )
        if not latest_doc:
            self._last_synced_doc_key = None
            self.latest_state = {}
            return None

        doc_key = self._build_doc_key(latest_doc)
        if doc_key == self._last_synced_doc_key and self.latest_state:
            return self.latest_state

        now_dt = (
            coerce_utc(latest_doc.get("timestamp"))
            or (latest_doc["_id"].generation_time if hasattr(latest_doc.get("_id"), "generation_time") else None)
            or datetime.now(timezone.utc)
        )
        device_id = str(latest_doc.get("device_id") or settings.device_id)
        source_mode = str(latest_doc.get("source_mode") or "HARDWARE")
        actual_rpm = float(latest_doc.get("actual_rpm", 0.0) or 0.0)
        commanded_rpm = float(latest_doc.get("commanded_rpm", actual_rpm) or 0.0)
        motor_current = float(latest_doc.get("motor_current", 0.0) or 0.0)
        motor_voltage = float(latest_doc.get("motor_voltage", 12.0 if (actual_rpm > 0 or motor_current > 0) else 0.0) or 0.0)
        motor_power = float(
            latest_doc.get("motor_power")
            if latest_doc.get("motor_power") is not None
            else round(motor_voltage * motor_current, 3)
        )
        temperature = float(latest_doc.get("temperature", 0.0) or 0.0)
        vibration_rms = float(latest_doc.get("vibration_rms", 0.0) or 0.0)
        motor_status = str(
            latest_doc.get("motor_status") or ("RUNNING" if actual_rpm > 0.5 or commanded_rpm > 0.5 else "STOPPED")
        )

        telemetry: Dict[str, Any] = {
            "device_id": device_id,
            "sequence": int(latest_doc.get("sequence", 0) or 0),
            "commanded_rpm": commanded_rpm,
            "actual_rpm": actual_rpm,
            "motor_current": motor_current,
            "motor_voltage": motor_voltage,
            "motor_power": motor_power,
            "temperature": temperature,
            "vibration_rms": vibration_rms,
            "acceleration_x": float(latest_doc.get("acceleration_x", 0.0) or 0.0),
            "acceleration_y": float(latest_doc.get("acceleration_y", 0.0) or 0.0),
            "acceleration_z": float(latest_doc.get("acceleration_z", 9.81) or 9.81),
            "pwm_duty": int(latest_doc.get("pwm_duty", 0) or 0),
            "motor_status": motor_status,
            "fault_latched": bool(latest_doc.get("fault_latched", False)),
            "sensor_health": latest_doc.get("sensor_health")
            or {"INA226": "HEALTHY", "MPU6050": "HEALTHY", "DS18B20": "HEALTHY", "A3144": "HEALTHY"},
            "heartbeat_age_ms": int(latest_doc.get("heartbeat_age_ms", 200) or 200),
        }

        cal = self._get_calibration(db, device_id)
        sensor_report = self.sensor_monitor.evaluate(telemetry, redundant_config=cal.get("redundant_sensors_json"))
        mech_diag = self.mechanical_diag.evaluate(
            telemetry, thresholds=cal, redundant_config=cal.get("redundant_sensors_json")
        )
        feature_dict = extract_feature_vector(telemetry, temp_roc=0.0, comm_verified=1.0)
        ml_result = self.ml_predictor.predict(feature_dict)
        shap_result = self.shap_service.explain(
            feature_dict=feature_dict,
            scaled_vector=ml_result["scaled_vector"],
            predicted_label=ml_result["predicted_label"],
            class_index=ml_result["predicted_class_index"],
            confidence=ml_result["confidence"],
        )

        operational_state = "NORMAL"
        det_evidence: Dict[str, Any] = {}
        if not sensor_report["overall_healthy"]:
            operational_state = "SENSOR_FAULT"
            det_evidence = {"sensor_diagnostic": sensor_report["primary_fault"]}
        elif mech_diag.fault_detected:
            operational_state = "MECHANICAL_FAULT"
            det_evidence = {
                "corroborating_signals": mech_diag.corroborating_signals,
                "evidence_summary": mech_diag.evidence_summary,
            }
        elif ml_result["is_unknown_anomaly"]:
            operational_state = "MECHANICAL_FAULT"
            det_evidence = {"isolation_forest_score": ml_result["anomaly_score"]}

        if operational_state != "NORMAL" or telemetry["fault_latched"]:
            indicators = {"green_run": False, "red_stop": True, "yellow_alert": True, "buzzer": True}
        elif motor_status == "RUNNING":
            indicators = {"green_run": True, "red_stop": False, "yellow_alert": False, "buzzer": False}
        else:
            indicators = {"green_run": False, "red_stop": True, "yellow_alert": False, "buzzer": False}

        active_inc_doc = db["incidents"].find_one(
            {"device_id": device_id, "is_active": True},
            sort=[("timestamp", DESCENDING)],
        )
        active_inc = (
            {
                "incident_id": active_inc_doc["incident_id"],
                "category": active_inc_doc["category"],
                "probable_subtype": active_inc_doc["probable_subtype"],
                "severity": active_inc_doc["severity"],
                "event_count": active_inc_doc.get("event_count", 1),
                "is_new": False,
            }
            if active_inc_doc
            else None
        )
        total_incidents = db["incidents"].count_documents({})

        self.latest_state = {
            "timestamp": now_dt.isoformat(),
            "device_id": device_id,
            "source_mode": source_mode,
            "operational_state": operational_state,
            "telemetry": telemetry,
            "rpm_deviation": round(feature_dict["rpm_deviation"], 2),
            "indicators": indicators,
            "sensor_report": sensor_report,
            "mechanical_diagnosis": {
                "fault_detected": mech_diag.fault_detected,
                "fault_subtype": mech_diag.fault_subtype,
                "affected_component": mech_diag.affected_component,
                "severity": mech_diag.severity,
                "corroborating_signals": mech_diag.corroborating_signals,
                "evidence_summary": mech_diag.evidence_summary,
                "recommended_action": mech_diag.recommended_action,
            },
            "security_verdict": {
                "detected": False,
                "attack_type": None,
                "classification": "NORMAL",
                "severity": "NONE",
                "blocked": False,
                "description": "Synced from MongoDB telemetry record.",
                "evidence": {},
            },
            "ai_prediction": {
                "predicted_label": ml_result["predicted_label"],
                "predicted_category": ml_result["predicted_category"],
                "confidence": ml_result["confidence"],
                "probabilities": ml_result["probabilities"],
                "anomaly_score": ml_result["anomaly_score"],
                "is_unknown_anomaly": ml_result["is_unknown_anomaly"],
                "model_version": ml_result["model_version"],
            },
            "shap_explanation": shap_result,
            "deterministic_evidence": det_evidence,
            "active_incident": active_inc,
            "total_incidents": total_incidents,
            "detection_latency_ms": float(latest_doc.get("comm_latency_ms", 0.0) or 0.0),
            "hardware_connection": self.motor_controller.serial.get_status(),
            "stop_confirmation": {
                "stop_command_issued": False,
                "physical_stop_confirmed": actual_rpm <= 0.5,
            },
        }
        self._last_synced_doc_key = doc_key
        return self.latest_state

    def _get_calibration(self, db: Database, device_id: str) -> Dict[str, Any]:
        cal = db["calibration_settings"].find_one({"device_id": device_id})
        if not cal:
            return {
                "max_safe_rpm": settings.max_safe_rpm,
                "min_safe_rpm": settings.min_safe_rpm,
                "max_safe_current_a": settings.max_safe_current_a,
                "max_safe_temp_c": settings.max_safe_temp_c,
                "max_safe_vibration_rms": settings.max_safe_vibration_rms,
                "redundant_sensors_json": {},
            }
        return {
            "max_safe_rpm": cal.get("max_safe_rpm", settings.max_safe_rpm),
            "min_safe_rpm": cal.get("min_safe_rpm", settings.min_safe_rpm),
            "max_safe_current_a": cal.get("max_safe_current_a", settings.max_safe_current_a),
            "max_safe_temp_c": cal.get("max_safe_temp_c", settings.max_safe_temp_c),
            "max_safe_vibration_rms": cal.get("max_safe_vibration_rms", settings.max_safe_vibration_rms),
            "redundant_sensors_json": cal.get("redundant_sensors_json") or {},
        }

    def process_telemetry(
        self,
        telemetry: Dict[str, Any],
        source_mode: str = "HARDWARE",
        simulated_attack: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Process one telemetry packet (from real ESP32 serial OR isolated simulator)
        through the complete hybrid diagnostic, ML, XAI, IDS, and incident pipeline.
        """
        t_start = time.perf_counter()
        device_id = str(telemetry.get("device_id") or settings.device_id)
        now_ts = time.time()
        now_dt = datetime.now(timezone.utc)
        self._sample_counter += 1

        # Calculate temperature rate of change (°C/s)
        temp_val = telemetry.get("temperature")
        temp_roc = 0.0
        try:
            t_num = float(temp_val)
            if self._last_temp is not None and self._last_temp_ts is not None:
                dt_s = max(0.1, now_ts - self._last_temp_ts)
                temp_roc = (t_num - self._last_temp) / dt_s
            self._last_temp = t_num
            self._last_temp_ts = now_ts
        except (TypeError, ValueError):
            temp_roc = 0.0

        # Track hardware state ONLY when source_mode == HARDWARE
        if source_mode == "HARDWARE":
            self.motor_controller.update_observed_state(
                fault_latched=bool(telemetry.get("fault_latched", False)),
                actual_rpm=float(telemetry.get("actual_rpm", 0.0) or 0.0),
                motor_status=str(telemetry.get("motor_status", "STOPPED")),
            )

        with db_session() as db:
            cal = self._get_calibration(db, device_id)

            # Layer 5: Cybersecurity / Communication IDS inspection
            sec_verdict = self.ids_monitor.inspect_telemetry(
                telemetry, is_simulated_attack=simulated_attack
            )

            # Layer 2: Individual sensor health monitoring
            sensor_report = self.sensor_monitor.evaluate(
                telemetry, redundant_config=cal.get("redundant_sensors_json")
            )

            # Layer 3: Cross-parameter mechanical diagnostics
            mech_diag = self.mechanical_diag.evaluate(
                telemetry, thresholds=cal, redundant_config=cal.get("redundant_sensors_json")
            )

            # Layer 4: ML classification (Random Forest + Isolation Forest)
            comm_verified = 0.0 if sec_verdict.detected else 1.0
            feature_dict = extract_feature_vector(
                telemetry, temp_roc=temp_roc, comm_verified=comm_verified
            )
            ml_result = self.ml_predictor.predict(feature_dict)

            # Layer 6: Explainable AI (SHAP) on actual RF output
            shap_result = self.shap_service.explain(
                feature_dict=feature_dict,
                scaled_vector=ml_result["scaled_vector"],
                predicted_label=ml_result["predicted_label"],
                class_index=ml_result["predicted_class_index"],
                confidence=ml_result["confidence"],
            )

            # Determine unified operational classification (4 major scenarios + comm failure)
            # Priority: Verified Cyberattack > Sensor Fault > Mechanical Fault > Unknown Anomaly > Normal
            operational_state = "NORMAL"
            incident_category = None
            probable_subtype = "Normal"
            affected_component = "None"
            severity = "NONE"
            requires_shutdown = False
            recommended_action = shap_result["recommended_action"]
            det_evidence: Dict[str, Any] = {}

            if sec_verdict.detected:
                operational_state = "COMM_FAILURE" if sec_verdict.classification == "COMM_FAILURE" else "CYBERATTACK"
                incident_category = "Communication Failure" if sec_verdict.classification == "COMM_FAILURE" else "Cyberattack"
                probable_subtype = sec_verdict.attack_type.replace("_", " ").title()
                affected_component = "Control & Telemetry Link"
                severity = sec_verdict.severity
                requires_shutdown = sec_verdict.requires_shutdown
                recommended_action = (
                    "Verify session credentials, inspect serial/MQTT bridge logs, and confirm physical motor state before authorized reset."
                )
                det_evidence = {"security_verdict": sec_verdict.description, **sec_verdict.evidence}
            elif not sensor_report["overall_healthy"]:
                primary_s = sensor_report["primary_fault"]
                operational_state = "SENSOR_FAULT"
                incident_category = "Sensor Fault"
                probable_subtype = f"{primary_s['sensor_type']} — {primary_s['fault_subtype']}"
                affected_component = f"{primary_s['sensor_uid']} ({primary_s['parameter']})"
                severity = "HIGH" if primary_s["status"] == "FAULT" else "MEDIUM"
                requires_shutdown = primary_s["status"] == "FAULT"
                recommended_action = (
                    f"Inspect {primary_s['sensor_type']} wiring/power and review note: {primary_s['distinction_note']}"
                )
                det_evidence = {"sensor_diagnostic": primary_s}
            elif mech_diag.fault_detected:
                operational_state = "MECHANICAL_FAULT"
                incident_category = "Mechanical Fault"
                probable_subtype = mech_diag.fault_subtype
                affected_component = mech_diag.affected_component
                severity = mech_diag.severity
                requires_shutdown = mech_diag.requires_shutdown
                recommended_action = mech_diag.recommended_action
                det_evidence = {
                    "corroborating_signals": mech_diag.corroborating_signals,
                    "evidence_summary": mech_diag.evidence_summary,
                }
            elif ml_result["is_unknown_anomaly"]:
                operational_state = "MECHANICAL_FAULT"
                incident_category = "Mechanical Fault"
                probable_subtype = "Unknown anomaly (Isolation Forest outlier)"
                affected_component = "Unconfirmed Subsystem"
                severity = "MEDIUM"
                requires_shutdown = False
                recommended_action = "Inspect conveyor drive, belt tension, and sensor consistency; label observation if pattern is new."
                det_evidence = {
                    "isolation_forest_score": ml_result["anomaly_score"],
                    "note": "Novel feature combination flagged by Isolation Forest outside normal operating manifold.",
                }

            # Layer 7: Automatic protective action (STRICT SEPARATION: only send serial command in HARDWARE mode!)
            stop_issued = False
            protective_action = "NONE"
            if requires_shutdown:
                protective_action = "AUTOMATIC_EMERGENCY_STOP_LATCHED"
                if source_mode == "HARDWARE" and self.motor_controller.serial.is_connected:
                    if not telemetry.get("fault_latched", False):
                        self.motor_controller.validate_and_execute(
                            cmd="EMERGENCY_FAULT",
                            params={"reason": probable_subtype[:48]},
                        )
                    stop_issued = True
                elif source_mode == "SIMULATION":
                    # In simulation mode, protective stop applies strictly to simulated motor state
                    stop_issued = True

            detection_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

            # Hardware / Simulated Indicator states matching Section 11 table
            if operational_state != "NORMAL" or bool(telemetry.get("fault_latched", False)):
                indicators = {"green_run": False, "red_stop": True, "yellow_alert": True, "buzzer": True}
            elif str(telemetry.get("motor_status", "STOPPED")) == "RUNNING":
                indicators = {"green_run": True, "red_stop": False, "yellow_alert": False, "buzzer": False}
            else:
                indicators = {"green_run": False, "red_stop": True, "yellow_alert": False, "buzzer": False}

            # Keep last normal snapshot for incident "before" comparison
            snapshot = {
                "commanded_rpm": telemetry.get("commanded_rpm", 0.0),
                "actual_rpm": telemetry.get("actual_rpm", 0.0),
                "motor_current": telemetry.get("motor_current", 0.0),
                "motor_voltage": telemetry.get("motor_voltage", 0.0),
                "motor_power": telemetry.get("motor_power", 0.0),
                "temperature": telemetry.get("temperature", 0.0),
                "vibration_rms": telemetry.get("vibration_rms", 0.0),
                "pwm_duty": telemetry.get("pwm_duty", 0),
                "motor_status": telemetry.get("motor_status", "STOPPED"),
            }
            if operational_state == "NORMAL":
                self._last_normal_snapshot = snapshot
            self._recent_telemetry.append({**snapshot, "ts": now_dt.isoformat()})

            # Persist reading in MongoDB
            reading_id = next_sequence_id(db, "reading_id")
            reading_doc = {
                "reading_id": reading_id,
                "device_id": device_id,
                "timestamp": now_dt,
                "source_mode": source_mode,
                "sequence": int(telemetry.get("sequence", 0) or 0),
                "commanded_rpm": float(telemetry.get("commanded_rpm", 0.0) or 0.0),
                "actual_rpm": float(telemetry.get("actual_rpm", 0.0) or 0.0),
                "rpm_deviation": feature_dict["rpm_deviation"],
                "motor_current": float(telemetry.get("motor_current", 0.0) or 0.0),
                "motor_voltage": float(telemetry.get("motor_voltage", 0.0) or 0.0),
                "motor_power": float(telemetry.get("motor_power", 0.0) or 0.0),
                "temperature": float(telemetry.get("temperature", 0.0) or 0.0),
                "vibration_rms": float(telemetry.get("vibration_rms", 0.0) or 0.0),
                "acceleration_x": float(telemetry.get("acceleration_x", 0.0) or 0.0),
                "acceleration_y": float(telemetry.get("acceleration_y", 0.0) or 0.0),
                "acceleration_z": float(telemetry.get("acceleration_z", 9.81) or 9.81),
                "pwm_duty": int(telemetry.get("pwm_duty", 0) or 0),
                "motor_status": str(telemetry.get("motor_status", "STOPPED")),
                "comm_latency_ms": detection_latency_ms,
                "human_label": None,
            }
            ins_res = db["sensor_readings"].insert_one(reading_doc)
            reading_doc["_id"] = ins_res.inserted_id
            self._last_synced_doc_key = self._build_doc_key(reading_doc)

            # Update Device document
            device_updates: Dict[str, Any] = {
                "last_seen_at": now_dt,
                "operating_mode": source_mode,
                "uptime_ms": int(telemetry.get("uptime_ms", 0) or 0),
            }
            if source_mode == "HARDWARE":
                device_updates["connection_status"] = (
                    "CONNECTED" if self.motor_controller.serial.is_connected else "DISCONNECTED"
                )
                device_updates["serial_port"] = self.motor_controller.serial.connected_port
            db["devices"].update_one({"device_id": device_id}, {"$set": device_updates})

            # Persist Machine Status Log periodically or on state change
            if self._sample_counter % 5 == 0 or operational_state != "NORMAL":
                db["machine_status"].insert_one(
                    {
                        "device_id": device_id,
                        "timestamp": now_dt,
                        "source_mode": source_mode,
                        "operational_state": operational_state,
                        "motor_status": str(telemetry.get("motor_status", "STOPPED")),
                        "fault_latched": bool(telemetry.get("fault_latched", False) or requires_shutdown),
                        "green_run_led": indicators["green_run"],
                        "red_stop_led": indicators["red_stop"],
                        "yellow_alert_led": indicators["yellow_alert"],
                        "buzzer_active": indicators["buzzer"],
                        "active_fault_code": probable_subtype if operational_state != "NORMAL" else None,
                    }
                )

            # Persist Sensor Health Logs when faulted or every 10 samples
            if (not sensor_report["overall_healthy"] or self._sample_counter % 10 == 0) and sensor_report["sensors"]:
                db["sensor_health"].insert_many(
                    [
                        {
                            "sensor_uid": s["sensor_uid"],
                            "device_id": device_id,
                            "sensor_type": s["sensor_type"],
                            "parameter": s["parameter"],
                            "status": s["status"],
                            "fault_subtype": s["fault_subtype"],
                            "last_valid_reading": s["last_valid_reading"],
                            "diagnostic_evidence": s["diagnostic_evidence"],
                            "distinction_note": s["distinction_note"],
                            "source_mode": source_mode,
                            "timestamp": now_dt,
                        }
                        for s in sensor_report["sensors"]
                    ]
                )

            # Persist Security Event if IDS triggered
            if sec_verdict.detected:
                db["security_events"].insert_one(
                    {
                        "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
                        "device_id": device_id,
                        "timestamp": now_dt,
                        "source_mode": source_mode,
                        "attack_type": sec_verdict.attack_type,
                        "classification": sec_verdict.classification,
                        "severity": sec_verdict.severity,
                        "blocked": sec_verdict.blocked,
                        "source_actor": f"{source_mode}_TELEMETRY_CHANNEL",
                        "description": sec_verdict.description,
                        "evidence_json": sec_verdict.evidence,
                    }
                )

            # Persist AI Prediction + SHAP Explanation on anomalies or every 5 samples
            if operational_state != "NORMAL" or self._sample_counter % 5 == 0:
                prediction_id = uuid.uuid4().hex[:16]
                db["ai_predictions"].insert_one(
                    {
                        "prediction_id": prediction_id,
                        "device_id": device_id,
                        "timestamp": now_dt,
                        "source_mode": source_mode,
                        "predicted_label": ml_result["predicted_label"],
                        "confidence": ml_result["confidence"],
                        "probabilities_json": ml_result["probabilities"],
                        "anomaly_score": ml_result["anomaly_score"],
                        "is_unknown_anomaly": ml_result["is_unknown_anomaly"],
                        "model_version": ml_result["model_version"],
                        "feature_vector_json": feature_dict,
                    }
                )
                db["xai_explanations"].insert_one(
                    {
                        "prediction_id": prediction_id,
                        "predicted_class": ml_result["predicted_label"],
                        "base_value": shap_result["base_value"],
                        "top_features_json": shap_result["top_features"],
                        "human_explanation": shap_result["human_explanation"],
                        "recommended_action": shap_result["recommended_action"],
                        "timestamp": now_dt,
                    }
                )

            # Deduplicated Incident creation / grouping (avoid repeated reports for the same continuous fault)
            active_incident_dict = None
            if operational_state != "NORMAL" and incident_category:
                dedup_key = f"{incident_category}:{probable_subtype}"
                existing = db["incidents"].find_one(
                    {
                        "device_id": device_id,
                        "source_mode": source_mode,
                        "dedup_key": dedup_key,
                        "is_active": True,
                    }
                )
                motor_stop_confirmed = float(telemetry.get("actual_rpm", 0.0) or 0.0) <= 0.5
                ai_payload = {
                    "predicted_label": ml_result["predicted_label"],
                    "predicted_category": ml_result["predicted_category"],
                    "confidence": ml_result["confidence"],
                    "anomaly_score": ml_result["anomaly_score"],
                    "is_unknown_anomaly": ml_result["is_unknown_anomaly"],
                    "probabilities": ml_result["probabilities"],
                }

                if existing:
                    new_count = int(existing.get("event_count", 1)) + 1
                    new_stop_confirmed = bool(existing.get("motor_stop_confirmed", False)) or motor_stop_confirmed
                    db["incidents"].update_one(
                        {"incident_id": existing["incident_id"]},
                        {
                            "$set": {
                                "event_count": new_count,
                                "readings_during_json": snapshot,
                                "trend_history_json": list(self._recent_telemetry)[-30:],
                                "ai_prediction_json": ai_payload,
                                "shap_explanation_json": shap_result,
                                "motor_stop_confirmed": new_stop_confirmed,
                                "updated_at": now_dt,
                            }
                        },
                    )
                    active_incident_dict = {
                        "incident_id": existing["incident_id"],
                        "category": existing["category"],
                        "probable_subtype": existing["probable_subtype"],
                        "severity": existing["severity"],
                        "event_count": new_count,
                        "is_new": False,
                    }
                else:
                    inc_id = f"INC-{now_dt.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"
                    db["incidents"].insert_one(
                        {
                            "incident_id": inc_id,
                            "device_id": device_id,
                            "timestamp": now_dt,
                            "updated_at": now_dt,
                            "source_mode": source_mode,
                            "category": incident_category,
                            "probable_subtype": probable_subtype,
                            "affected_component": affected_component,
                            "severity": severity,
                            "dedup_key": dedup_key,
                            "is_active": True,
                            "event_count": 1,
                            "readings_before_json": self._last_normal_snapshot or snapshot,
                            "readings_during_json": snapshot,
                            "trend_history_json": list(self._recent_telemetry)[-30:],
                            "deterministic_evidence_json": det_evidence,
                            "security_evidence_json": sec_verdict.evidence if sec_verdict.detected else None,
                            "ai_prediction_json": ai_payload,
                            "shap_explanation_json": shap_result,
                            "protective_action": protective_action,
                            "detection_latency_ms": detection_latency_ms,
                            "stop_command_issued": stop_issued,
                            "motor_stop_confirmed": motor_stop_confirmed,
                            "recommended_action": recommended_action,
                            "resolution_status": "OPEN",
                            "resolved_at": None,
                            "resolution_notes": None,
                        }
                    )
                    active_incident_dict = {
                        "incident_id": inc_id,
                        "category": incident_category,
                        "probable_subtype": probable_subtype,
                        "severity": severity,
                        "event_count": 1,
                        "is_new": True,
                    }

            total_incidents = db["incidents"].count_documents({})

        # Compose live state payload for WebSocket & API
        self.latest_state = {
            "timestamp": now_dt.isoformat(),
            "device_id": device_id,
            "source_mode": source_mode,
            "operational_state": operational_state,
            "telemetry": telemetry,
            "rpm_deviation": round(feature_dict["rpm_deviation"], 2),
            "indicators": indicators,
            "sensor_report": sensor_report,
            "mechanical_diagnosis": {
                "fault_detected": mech_diag.fault_detected,
                "fault_subtype": mech_diag.fault_subtype,
                "affected_component": mech_diag.affected_component,
                "severity": mech_diag.severity,
                "corroborating_signals": mech_diag.corroborating_signals,
                "evidence_summary": mech_diag.evidence_summary,
                "recommended_action": mech_diag.recommended_action,
            },
            "security_verdict": {
                "detected": sec_verdict.detected,
                "attack_type": sec_verdict.attack_type,
                "classification": sec_verdict.classification,
                "severity": sec_verdict.severity,
                "blocked": sec_verdict.blocked,
                "description": sec_verdict.description,
                "evidence": sec_verdict.evidence,
            },
            "ai_prediction": {
                "predicted_label": ml_result["predicted_label"],
                "predicted_category": ml_result["predicted_category"],
                "confidence": ml_result["confidence"],
                "probabilities": ml_result["probabilities"],
                "anomaly_score": ml_result["anomaly_score"],
                "is_unknown_anomaly": ml_result["is_unknown_anomaly"],
                "model_version": ml_result["model_version"],
            },
            "shap_explanation": shap_result,
            "deterministic_evidence": det_evidence,
            "active_incident": active_incident_dict,
            "total_incidents": total_incidents,
            "detection_latency_ms": detection_latency_ms,
            "hardware_connection": self.motor_controller.serial.get_status(),
            "stop_confirmation": {
                "stop_command_issued": stop_issued or (self.motor_controller.stop_command_issued_at is not None),
                "physical_stop_confirmed": float(telemetry.get("actual_rpm", 0.0) or 0.0) <= 0.5,
            },
        }
        return self.latest_state
