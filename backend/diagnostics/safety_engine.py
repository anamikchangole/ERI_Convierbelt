import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional

from pymongo import DESCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from backend.config import settings
from backend.cybersecurity.ids_monitor import CyberSecurityMonitor
from backend.database.models import Incident, coerce_utc, utcnow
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
        self._last_source_mode: Optional[str] = None
        self._process_lock = threading.RLock()
        self._last_normal_snapshot: Optional[Dict[str, Any]] = None
        self._sample_counter: int = 0
        self._last_synced_doc_key: Optional[str] = None
        self._hall_verified_in_session: bool = False
        self.last_startup_diagnostic: Optional[Dict[str, Any]] = None
        self.last_output_diagnostic: Optional[Dict[str, Any]] = None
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
        self._last_source_mode = None
        self._last_normal_snapshot = None
        self._sample_counter = 0
        self._last_synced_doc_key = None
        self._hall_verified_in_session = False
        self.last_startup_diagnostic = None
        self.last_output_diagnostic = None
        self.latest_state = {}

    @staticmethod
    def _is_ml_unknown_anomaly_actionable(
        feature_dict: Dict[str, float],
        cal: Dict[str, float],
        ml_result: Dict[str, Any],
        startup_ramp_active: bool = False,
    ) -> bool:
        """Suppress Isolation Forest novelty triggers when RF predicts Normal and physical metrics are nominal.

        Prevents inverted/tilted IMU mounting orientations or low steady RPM setpoints from triggering
        false MECHANICAL_FAULT banners when gravity magnitude, vibration, temperature, and speed are healthy.
        """
        if not ml_result.get("is_unknown_anomaly"):
            return False
        if not startup_ramp_active and (
            ml_result.get("predicted_label") != "Normal"
            or float(ml_result.get("confidence", 0.0) or 0.0) < 0.35
        ):
            return True

        max_temp = float(cal.get("max_safe_temp_c", 65.0))
        cmd_rpm = float(feature_dict.get("commanded_rpm", 0.0) or 0.0)
        act_rpm = float(feature_dict.get("actual_rpm", 0.0) or 0.0)
        rpm_loss = float(feature_dict.get("rpm_loss_pct", 0.0) or 0.0)
        temp = float(feature_dict.get("temperature", 25.0) or 25.0)
        temp_roc = abs(float(feature_dict.get("temp_rate_of_change", 0.0) or 0.0))
        vib = float(feature_dict.get("vibration_rms", 0.0) or 0.0)
        grav_err = float(feature_dict.get("accel_gravity_err", 0.0) or 0.0)
        sensor_score = float(feature_dict.get("sensor_health_score", 1.0) or 0.0)
        comm_verified = float(feature_dict.get("comm_verified", 1.0) or 0.0)

        speed_nominal = startup_ramp_active or (cmd_rpm <= 5.0 and act_rpm <= 5.0) or (-0.25 <= rpm_loss <= 0.22)
        physically_nominal = (
            sensor_score >= 1.0
            and comm_verified >= 1.0
            and temp < (max_temp - 10.0)
            and temp_roc < 0.25
            and vib < 0.45
            and grav_err <= 1.2
            and speed_nominal
        )
        return not physically_nominal

    def _auto_generate_incident_report(self, db: Database, inc_doc: Dict[str, Any]) -> Optional[str]:
        """Auto-generate and persist a PDF incident report whenever a new incident is logged."""
        try:
            inc_id = inc_doc["incident_id"]
            existing_rep = db["reports"].find_one({"incident_id": inc_id})
            if existing_rep:
                return existing_rep.get("report_id")
            inc = Incident.from_doc(inc_doc)
            result = self.report_generator.generate(inc, fmt="PDF")
            db["reports"].insert_one(
                {
                    "report_id": result["report_id"],
                    "incident_id": inc.incident_id,
                    "report_format": result["format"],
                    "file_path": result["file_path"],
                    "file_size_bytes": result["file_size_bytes"],
                    "created_at": datetime.now(timezone.utc),
                }
            )
            return result["report_id"]
        except Exception:
            return None

    @staticmethod
    def _build_doc_key(doc: Dict[str, Any]) -> str:
        return "|".join(
            [
                str(doc.get("_id", "")),
                str(doc.get("timestamp", "")),
                str(doc.get("actual_rpm", "")),
                str(doc.get("temperature", "")),
                str(doc.get("vibration_rms", "")),
            ]
        )

    def sync_from_db(self, db: Database) -> Optional[Dict[str, Any]]:
        """Ensure in-memory `latest_state` reflects the newest sensor reading in MongoDB.

        Handles server restarts and sensor documents inserted externally into MongoDB Atlas.
        Returns None cleanly when `sensor_readings` is empty (e.g., after zero reset).
        """
        self.ids_monitor.hydrate_from_db(db)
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
        temperature_1 = latest_doc.get("temperature_1")
        temperature_2 = latest_doc.get("temperature_2")
        temperature = float(latest_doc.get("temperature", 0.0) or 0.0)
        temp_diff = latest_doc.get("temperature_difference")
        vibration_rms = float(latest_doc.get("vibration_rms", 0.0) or 0.0)
        motor_status = str(
            latest_doc.get("motor_status") or ("RUNNING" if actual_rpm > 0.5 or commanded_rpm > 0.5 else "STOPPED")
        )

        telemetry: Dict[str, Any] = {
            "device_id": device_id,
            "sequence": int(latest_doc.get("sequence", 0) or 0),
            "commanded_rpm": commanded_rpm,
            "actual_rpm": actual_rpm,
            "temperature": temperature,
            "temperature_1": float(temperature_1) if temperature_1 is not None else temperature,
            "temperature_2": float(temperature_2) if temperature_2 is not None else None,
            "temperature_difference": float(temp_diff) if temp_diff is not None else None,
            "temperature_1_status": str(latest_doc.get("temperature_1_status") or "HEALTHY"),
            "temperature_2_status": str(
                latest_doc.get("temperature_2_status")
                or ("HEALTHY" if temperature_2 is not None else "UNAVAILABLE")
            ),
            "motor_current": None,
            "motor_voltage": None,
            "motor_power": None,
            "mpu_who_am_i": str(latest_doc.get("mpu_who_am_i") or "0x70"),
            "vibration_rms": vibration_rms,
            "acceleration_x": float(latest_doc.get("acceleration_x", 0.0) or 0.0),
            "acceleration_y": float(latest_doc.get("acceleration_y", 0.0) or 0.0),
            "acceleration_z": float(latest_doc.get("acceleration_z", 9.81) or 9.81),
            "pwm_duty": int(latest_doc.get("pwm_duty", 0) or 0),
            "operating_mode": latest_doc.get("operating_mode") or self.motor_controller.last_known_operating_mode,
            "standalone_enabled": bool(latest_doc.get("standalone_enabled", False)),
            "standalone_target_rpm": latest_doc.get("standalone_target_rpm"),
            "motor_status": motor_status,
            "system_state": str(latest_doc.get("system_state") or ("RUNNING" if motor_status == "RUNNING" else "STOPPED")),
            "fault_latched": bool(latest_doc.get("fault_latched", False)),
            "fault_reason": latest_doc.get("fault_reason"),
            "motor_shutdown_reason": latest_doc.get("motor_shutdown_reason") or latest_doc.get("fault_reason"),
            "genuine_fault_active": bool(latest_doc.get("genuine_fault_active", False)),
            "sensor_health": latest_doc.get("sensor_health")
            or {
                "MPU6500": "HEALTHY",
                "DS18B20_1": "HEALTHY",
                "DS18B20_2": "HEALTHY" if temperature_2 is not None else "UNAVAILABLE",
                "A3144": "HEALTHY",
            },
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
        elif not telemetry.get("genuine_fault_active") and self._is_ml_unknown_anomaly_actionable(
            feature_dict, cal, ml_result, startup_ramp_active=self.mechanical_diag.in_startup_ramp
        ):
            operational_state = "MECHANICAL_FAULT"
            det_evidence = {"isolation_forest_score": ml_result["anomaly_score"]}

        active_inc_doc = db["incidents"].find_one(
            {"device_id": device_id, "is_active": True},
            sort=[("timestamp", DESCENDING)],
        )
        if active_inc_doc and operational_state == "NORMAL":
            cat = str(active_inc_doc.get("category", "")).upper()
            if "SENSOR" in cat:
                operational_state = "SENSOR_FAULT"
            elif "CYBER" in cat:
                operational_state = "CYBERATTACK"
            elif "COMM" in cat:
                operational_state = "COMM_FAILURE"
            else:
                operational_state = "MECHANICAL_FAULT"
            det_evidence = active_inc_doc.get("simulated_evidence_json") or active_inc_doc.get("deterministic_evidence_json") or det_evidence

        if operational_state != "NORMAL" or telemetry["fault_latched"]:
            indicators = {"green_run": False, "red_stop": True, "yellow_alert": True, "buzzer": True}
        elif motor_status == "RUNNING":
            indicators = {"green_run": True, "red_stop": False, "yellow_alert": False, "buzzer": False}
        else:
            indicators = {"green_run": False, "red_stop": True, "yellow_alert": False, "buzzer": False}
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
            "system_state": telemetry.get("system_state", "STOPPED"),
            "operating_mode": str(telemetry.get("operating_mode") or self.motor_controller.last_known_operating_mode),
            "standalone_enabled": bool(telemetry.get("standalone_enabled", self.motor_controller.last_known_standalone_enabled)),
            "hardware_armed": self.motor_controller.last_known_armed,
            "genuine_fault_active": telemetry.get("genuine_fault_active", False),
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
            "motor_startup_diagnostics": {
                "operating_mode": str(telemetry.get("operating_mode") or self.motor_controller.last_known_operating_mode),
                "standalone_enabled": bool(telemetry.get("standalone_enabled", self.motor_controller.last_known_standalone_enabled)),
                "standalone_target_rpm": float(telemetry.get("standalone_target_rpm") or 120.0),
                "hardware_armed": self.motor_controller.last_known_armed,
                "motor_start_requested": bool(telemetry.get("motor_start_requested", False)),
                "motor_start_accepted": bool(telemetry.get("motor_start_accepted", False)),
                "pwm_initialized": telemetry.get("pwm_initialized", True),
                "drive_output_mode": str(telemetry.get("drive_output_mode") or "STOPPED"),
                "ledc_actual_freq_hz": int(telemetry.get("ledc_actual_freq_hz", 0) or 0),
                "ledc_read_duty_raw": int(telemetry.get("ledc_read_duty_raw", 0) or 0),
                "lpwm_state": bool(telemetry.get("lpwm_state", False)),
                "diag_active": bool(telemetry.get("diag_active", False)),
                "target_rpm": float(telemetry.get("commanded_rpm", 0.0) or 0.0),
                "calculated_pwm_duty": int(telemetry.get("calculated_pwm_duty", telemetry.get("pwm_duty", 0)) or 0),
                "applied_pwm_duty": int(telemetry.get("applied_pwm_duty", telemetry.get("pwm_duty", 0)) or 0),
                "r_en_state": bool(telemetry.get("r_en_state", str(telemetry.get("motor_status", "STOPPED")) == "RUNNING")),
                "l_en_state": bool(telemetry.get("l_en_state", str(telemetry.get("motor_status", "STOPPED")) == "RUNNING")),
                "hall_pulse_count": int(telemetry.get("hall_pulse_count", 0) or 0),
                "hall_pin_state": bool(telemetry.get("hall_pin_state", False)),
                "hall_last_pulse_age_ms": int(telemetry.get("hall_last_pulse_age_ms", 0) or 0),
                "last_run_hall_delta": int(telemetry.get("last_run_hall_delta", 0) or 0),
                "last_run_max_rpm": float(telemetry.get("last_run_max_rpm", 0.0) or 0.0),
                "last_run_peak_vib": float(telemetry.get("last_run_peak_vib", 0.0) or 0.0),
                "last_diag_conclusion": str(telemetry.get("last_diag_conclusion") or "NONE"),
                "actual_rpm": float(telemetry.get("actual_rpm", 0.0) or 0.0),
                "last_ack_cmd_id": telemetry.get("last_ack_cmd_id"),
                "last_ack_status": telemetry.get("last_ack_status"),
                "last_ack_detail": telemetry.get("last_ack_detail") or (self.motor_controller.last_ack or {}).get("detail"),
                "motor_shutdown_reason": telemetry.get("motor_shutdown_reason") or telemetry.get("fault_reason") or "NONE",
                "last_startup_diagnostic": self.last_startup_diagnostic,
                "last_output_diagnostic": self.last_output_diagnostic,
            },
            "stop_confirmation": {
                "stop_command_issued": False,
                "motor_output_disabled": motor_status in ("STOPPED", "FAULT_LATCHED") and int(latest_doc.get("pwm_duty", 0) or 0) == 0,
                "zero_measured_rpm": actual_rpm <= 0.5,
                "hall_sensor_verified": bool(latest_doc.get("hall_operation_established", False)),
                "verified_physical_stop": (actual_rpm <= 0.5) and bool(latest_doc.get("hall_operation_established", False)),
                "physical_stop_confirmed": (actual_rpm <= 0.5) and bool(latest_doc.get("hall_operation_established", False)),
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
                "max_safe_temp_c": settings.max_safe_temp_c,
                "max_safe_vibration_rms": settings.max_safe_vibration_rms,
                "redundant_sensors_json": {},
            }
        return {
            "max_safe_rpm": cal.get("max_safe_rpm", settings.max_safe_rpm),
            "min_safe_rpm": cal.get("min_safe_rpm", settings.min_safe_rpm),
            "max_safe_temp_c": cal.get("max_safe_temp_c", settings.max_safe_temp_c),
            "max_safe_vibration_rms": cal.get("max_safe_vibration_rms", settings.max_safe_vibration_rms),
            "redundant_sensors_json": cal.get("redundant_sensors_json") or {},
        }

    def process_telemetry(
        self,
        telemetry: Dict[str, Any],
        source_mode: str = "HARDWARE",
        simulated_attack: Optional[str] = None,
        hardware_demo_ctx: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Serialize telemetry pipeline execution across WS/HTTP/simulator threads."""
        with self._process_lock:
            return self._process_telemetry_impl(
                telemetry,
                source_mode=source_mode,
                simulated_attack=simulated_attack,
                hardware_demo_ctx=hardware_demo_ctx,
            )

    def _process_telemetry_impl(
        self,
        telemetry: Dict[str, Any],
        source_mode: str = "HARDWARE",
        simulated_attack: Optional[str] = None,
        hardware_demo_ctx: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Process one telemetry packet (from real ESP32 serial OR isolated simulator)
        through the complete hybrid diagnostic, ML, XAI, IDS, and incident pipeline.
        """
        t_start = time.perf_counter()
        device_id = str(telemetry.get("device_id") or settings.device_id)
        now_ts = time.time()
        now_dt = datetime.now(timezone.utc)
        self._sample_counter += 1
        if self._last_source_mode is not None and self._last_source_mode != source_mode:
            self._last_temp = None
            self._last_temp_ts = None
            self.sensor_monitor.reset()
            self.mechanical_diag.reset()
        self._last_source_mode = source_mode

        # Normalize unavailable electrical measurements (INA226 physically removed) to None
        telemetry = dict(telemetry)
        for elec_field in ("motor_current", "motor_voltage", "motor_power"):
            telemetry[elec_field] = None if telemetry.get(elec_field) is None else telemetry.get(elec_field)

        # Normalize dual DS18B20 fields cleanly without fabricating absent probe data
        t1 = telemetry.get("temperature_1")
        t2 = telemetry.get("temperature_2")
        if telemetry.get("temperature") is None:
            valid_temps = [float(v) for v in (t1, t2) if v is not None]
            if valid_temps:
                telemetry["temperature"] = round(sum(valid_temps) / len(valid_temps), 2)
        if t1 is not None and t2 is not None and telemetry.get("temperature_difference") is None:
            telemetry["temperature_difference"] = round(abs(float(t1) - float(t2)), 2)

        # Calculate temperature rate of change (°C/s)
        temp_val = telemetry.get("temperature")
        temp_roc = 0.0
        try:
            t_num = float(temp_val)
            if self._last_temp is not None and self._last_temp_ts is not None:
                dt_s = max(1.0, now_ts - self._last_temp_ts)
                temp_roc = (t_num - self._last_temp) / dt_s
            self._last_temp = t_num
            self._last_temp_ts = now_ts
        except (TypeError, ValueError):
            temp_roc = 0.0

        # Track hardware state ONLY when source_mode == HARDWARE
        hall_health_str = str((telemetry.get("sensor_health") or {}).get("A3144", "HEALTHY"))
        hall_pulses = int(telemetry.get("hall_pulse_count", 0) or 0)
        act_rpm_num = float(telemetry.get("actual_rpm", 0.0) or 0.0)
        if hall_health_str != "HEALTHY":
            self._hall_verified_in_session = False
        elif telemetry.get("hall_operation_established") is True or hall_pulses >= 2 or act_rpm_num > 1.0:
            self._hall_verified_in_session = True

        if source_mode == "HARDWARE":
            self.motor_controller.update_observed_state(
                fault_latched=bool(telemetry.get("fault_latched", False)),
                actual_rpm=act_rpm_num,
                motor_status=str(telemetry.get("motor_status", "STOPPED")),
                system_state=str(telemetry.get("system_state") or "STOPPED"),
                hardware_armed=telemetry.get("armed"),
                pwm_duty=int(telemetry.get("pwm_duty", 0) or 0),
                commanded_rpm=float(telemetry.get("commanded_rpm", 0.0) or 0.0),
                hall_operation_established=telemetry.get("hall_operation_established"),
                hall_status=hall_health_str,
                hall_pulse_count=hall_pulses,
                operating_mode=telemetry.get("operating_mode"),
                standalone_enabled=telemetry.get("standalone_enabled"),
            )

        default_cal = {
            "max_safe_rpm": settings.max_safe_rpm,
            "min_safe_rpm": settings.min_safe_rpm,
            "max_safe_temp_c": settings.max_safe_temp_c,
            "max_safe_vibration_rms": settings.max_safe_vibration_rms,
            "redundant_sensors_json": {},
        }
        cal = default_cal
        try:
            with db_session() as db:
                cal = self._get_calibration(db, device_id)
        except Exception:
            cal = default_cal

        # Layer 5: Cybersecurity / Communication IDS inspection
        sec_verdict = self.ids_monitor.inspect_telemetry(
            telemetry, is_simulated_attack=simulated_attack, source_mode=source_mode
        )

        # Layer 2: Individual sensor health monitoring (genuine physical telemetry first)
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
        # Priority: Genuine Real Hardware Fault / Verified Real IDS > Active Hardware Demo Synthetic Evidence > Normal
        operational_state = "NORMAL"
        incident_category = None
        probable_subtype = "Normal"
        affected_component = "None"
        severity = "NONE"
        requires_shutdown = False
        genuine_fault_active = bool(telemetry.get("genuine_fault_active", False))
        recommended_action = shap_result["recommended_action"]
        det_evidence: Dict[str, Any] = {}
        simulated_evidence: Optional[Dict[str, Any]] = None
        scenario_run_id: Optional[str] = hardware_demo_ctx.get("scenario_run_id") if hardware_demo_ctx else None

        if sec_verdict.detected:
            operational_state = "COMM_FAILURE" if sec_verdict.classification == "COMM_FAILURE" else "CYBERATTACK"
            incident_category = "Communication Failure" if sec_verdict.classification == "COMM_FAILURE" else "Cyberattack"
            probable_subtype = sec_verdict.attack_type.replace("_", " ").title()
            affected_component = "Control & Telemetry Link"
            severity = sec_verdict.severity
            requires_shutdown = sec_verdict.requires_shutdown
            if not simulated_attack and source_mode == "HARDWARE":
                genuine_fault_active = True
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
            if source_mode == "HARDWARE":
                genuine_fault_active = True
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
            if source_mode == "HARDWARE" and not (
                hardware_demo_ctx and hardware_demo_ctx.get("scenario") == "MECHANICAL_FAULT"
            ):
                genuine_fault_active = True
            elif source_mode == "HARDWARE" and (
                mech_diag.requires_shutdown
                or "Overtemp" in mech_diag.fault_subtype
                or "Stall" in mech_diag.fault_subtype
            ):
                # Genuine overtemp/stall/vibration hardware fault overrides demo
                genuine_fault_active = True
                requires_shutdown = True
            recommended_action = mech_diag.recommended_action
            det_evidence = {
                "corroborating_signals": mech_diag.corroborating_signals,
                "evidence_summary": mech_diag.evidence_summary,
            }
        elif not telemetry.get("genuine_fault_active") and self._is_ml_unknown_anomaly_actionable(
            feature_dict, cal, ml_result, startup_ramp_active=self.mechanical_diag.in_startup_ramp
        ):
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

        # Active HARDWARE_DEMO synthetic overlay when no genuine physical fault has overridden it
        if hardware_demo_ctx and not genuine_fault_active:
            demo_scenario = str(hardware_demo_ctx.get("scenario", "NORMAL")).upper()
            demo_subtype = str(hardware_demo_ctx.get("subtype") or "")
            if demo_scenario == "MECHANICAL_FAULT":
                operational_state = "MECHANICAL_FAULT"
                incident_category = "Mechanical Fault"
                probable_subtype = (
                    demo_subtype.replace("_", " ").title()
                    if demo_subtype
                    else "Belt Misalignment / Load Drag (Hardware Demo)"
                )
                affected_component = "Drive Roller & Conveyor Belt"
                severity = "HIGH"
                simulated_evidence = {
                    "mode": "HARDWARE_DEMO",
                    "scenario": "MECHANICAL_FAULT",
                    "scenario_run_id": scenario_run_id,
                    "bounded_speed_reduction_pct": 35,
                    "genuine_physical_rpm": telemetry.get("actual_rpm"),
                    "genuine_physical_vibration_rms": telemetry.get("vibration_rms"),
                    "note": "Hardware demonstration executed bounded speed reduction with 4-second local ESP32 fault latch timer.",
                }
                if not det_evidence:
                    det_evidence = {"hardware_demo": simulated_evidence}
                recommended_action = (
                    "Inspect conveyor belt alignment and bearings. To recover after the 4s stop, click Stop Simulation AND Resolve Incident."
                )
            elif demo_scenario == "SENSOR_FAULT":
                operational_state = "SENSOR_FAULT"
                incident_category = "Sensor Fault"
                probable_subtype = "DS18B20 Sensor 2 — Simulated Signal Loss (Hardware Demo)"
                affected_component = "DS18B20_2 (temperature_2)"
                severity = "HIGH"
                simulated_evidence = {
                    "mode": "HARDWARE_DEMO",
                    "scenario": "SENSOR_FAULT",
                    "scenario_run_id": scenario_run_id,
                    "affected_sensor": "DS18B20_2",
                    "synthetic_temp_2": None,
                    "preserved_physical_temperature_1": telemetry.get("temperature_1"),
                    "preserved_physical_temperature_2": telemetry.get("temperature_2"),
                    "note": "DS18B20_2 synthetic failure demonstration active; physical probe readings preserved verbatim without alteration.",
                }
                det_evidence = {"hardware_demo": simulated_evidence, "sensor_diagnostic": sensor_report.get("primary_fault")}
                recommended_action = (
                    "Inspect DS18B20_2 OneWire branch/pull-up resistor. Physical probe readings remained healthy; Resolve Incident & Stop Simulation to recover."
                )
            elif demo_scenario == "CYBERATTACK":
                operational_state = "CYBERATTACK"
                incident_category = "Cyberattack"
                probable_subtype = "Unauthorized Command Validation Probe (Rejected)"
                affected_component = "Serial Command Gatekeeper"
                severity = "HIGH"
                rejected_info = hardware_demo_ctx.get("rejected_command") or {}
                simulated_evidence = {
                    "mode": "HARDWARE_DEMO",
                    "scenario": "CYBERATTACK",
                    "scenario_run_id": scenario_run_id,
                    "rejected_command": rejected_info,
                    "note": "Isolated unauthorized command probe was intercepted and rejected prior to hardware dispatch.",
                }
                det_evidence = {"hardware_demo": simulated_evidence, "rejected_command": rejected_info}
                recommended_action = (
                    "Verify operator token & HMAC signing integrity. Unauthorized command did not execute; Resolve Incident & Stop Simulation to recover."
                )

        if genuine_fault_active and operational_state == "NORMAL":
            reason_raw = str(telemetry.get("fault_reason") or "Hardware Safety Interlock Fault")
            reason_u = reason_raw.upper()
            if "ZERO_HALL_FEEDBACK_OR_NON_ROTATION" in reason_u:
                operational_state = "SENSOR_FAULT"
                incident_category = "Sensor / Drive Unconfirmed"
                probable_subtype = "Zero Hall Feedback or Motor Driver Non-Rotation"
                affected_component = "BTS7960 Drive (GPIO25/26/27/14) & A3144 (GPIO32)"
                severity = "HIGH"
                recommended_action = (
                    "Run bounded Digital vs PWM output diagnostic (2.5s) and verify BTS7960 R_EN/L_EN wiring, motor supply, and A3144 Hall magnet gap."
                )
            elif "HALL_FEEDBACK_MISSING_MOTOR_ACTIVE" in reason_u:
                operational_state = "SENSOR_FAULT"
                incident_category = "Sensor Fault"
                probable_subtype = "A3144 Hall Feedback Missing During Active Motion"
                affected_component = "A3144 Hall Sensor (GPIO32)"
                severity = "HIGH"
                recommended_action = (
                    "MPU6500 detected active motor motion while A3144 reported 0 pulses. Inspect GPIO32 signal, 10k pull-up, and magnet alignment."
                )
            elif "SENSOR_FAILURE" in reason_u or "CONFIG" in reason_u or "MPU6500_UNEXPECTED_RESET" in reason_u or "PWM_" in reason_u:
                operational_state = "SENSOR_FAULT"
                incident_category = "Sensor Fault"
                probable_subtype = reason_raw
                affected_component = "Hardware Sensor / Driver Subsystem"
                severity = "HIGH"
            else:
                operational_state = "MECHANICAL_FAULT"
                incident_category = "Mechanical Fault"
                probable_subtype = reason_raw
                affected_component = "Hardware Protection Supervisor"
                severity = "CRITICAL"
            requires_shutdown = True

        # Layer 7: Automatic protective action (STRICT SEPARATION: only send serial command in HARDWARE mode!)
        stop_issued = False
        protective_action = "NONE"
        if requires_shutdown or genuine_fault_active:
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
        elif hardware_demo_ctx and operational_state != "NORMAL":
            protective_action = (
                "HARDWARE_DEMO_4S_STOP_LATCHED"
                if telemetry.get("fault_latched", False)
                else "HARDWARE_DEMO_4S_TIMER_ACTIVE"
            )
            stop_issued = bool(telemetry.get("fault_latched", False))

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
            "temperature": telemetry.get("temperature", 0.0),
            "temperature_1": telemetry.get("temperature_1"),
            "temperature_2": telemetry.get("temperature_2"),
            "temperature_difference": telemetry.get("temperature_difference"),
            "vibration_rms": telemetry.get("vibration_rms", 0.0),
            "pwm_duty": telemetry.get("pwm_duty", 0),
            "motor_status": telemetry.get("motor_status", "STOPPED"),
        }
        if operational_state == "NORMAL":
            self._last_normal_snapshot = snapshot
        self._recent_telemetry.append({**snapshot, "ts": now_dt.isoformat()})

        active_incident_dict = None
        total_incidents = int(self.latest_state.get("total_incidents", 0)) if self.latest_state else 0
        db_persisted = False
        db_error: Optional[str] = None

        try:
            with db_session() as db:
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
                    "temperature": float(telemetry.get("temperature", 0.0) or 0.0),
                    "temperature_1": (
                        float(telemetry["temperature_1"])
                        if telemetry.get("temperature_1") is not None
                        else None
                    ),
                    "temperature_2": (
                        float(telemetry["temperature_2"])
                        if telemetry.get("temperature_2") is not None
                        else None
                    ),
                    "temperature_difference": (
                        float(telemetry["temperature_difference"])
                        if telemetry.get("temperature_difference") is not None
                        else None
                    ),
                    "temperature_1_status": telemetry.get("temperature_1_status"),
                    "temperature_2_status": telemetry.get("temperature_2_status"),
                    "motor_current": None,
                    "motor_voltage": None,
                    "motor_power": None,
                    "mpu_who_am_i": telemetry.get("mpu_who_am_i"),
                    "mpu_accel_range_g": telemetry.get("mpu_accel_range_g"),
                    "mpu_accel_config_reg": telemetry.get("mpu_accel_config_reg"),
                    "mpu_pwr_mgmt_1_reg": telemetry.get("mpu_pwr_mgmt_1_reg"),
                    "mpu_config_valid": telemetry.get("mpu_config_valid"),
                    "mpu_reset_detected": telemetry.get("mpu_reset_detected"),
                    "mpu_reset_count": telemetry.get("mpu_reset_count"),
                    "mpu_cal_status": telemetry.get("mpu_cal_status"),
                    "mpu_gravity_baseline": telemetry.get("mpu_gravity_baseline"),
                    "vibration_rms": float(telemetry.get("vibration_rms", 0.0) or 0.0),
                    "vibration_status": telemetry.get("vibration_status"),
                    "acceleration_x": float(telemetry.get("acceleration_x", 0.0) or 0.0),
                    "acceleration_y": float(telemetry.get("acceleration_y", 0.0) or 0.0),
                    "acceleration_z": float(telemetry.get("acceleration_z", 9.81) or 9.81),
                    "accel_magnitude": telemetry.get("accel_magnitude"),
                    "raw_accel_x": telemetry.get("raw_accel_x"),
                    "raw_accel_y": telemetry.get("raw_accel_y"),
                    "raw_accel_z": telemetry.get("raw_accel_z"),
                    "pwm_duty": int(telemetry.get("pwm_duty", 0) or 0),
                    "hall_pulse_count": hall_pulses,
                    "hall_operation_established": self._hall_verified_in_session and (hall_health_str == "HEALTHY"),
                    "operating_mode": str(telemetry.get("operating_mode") or self.motor_controller.last_known_operating_mode),
                    "standalone_enabled": bool(telemetry.get("standalone_enabled", False)),
                    "standalone_target_rpm": telemetry.get("standalone_target_rpm"),
                    "drive_output_mode": telemetry.get("drive_output_mode"),
                    "ledc_actual_freq_hz": telemetry.get("ledc_actual_freq_hz"),
                    "motor_status": str(telemetry.get("motor_status", "STOPPED")),
                    "system_state": str(telemetry.get("system_state") or "STOPPED"),
                    "fault_latched": bool(telemetry.get("fault_latched", False)),
                    "fault_reason": telemetry.get("fault_reason"),
                    "motor_shutdown_reason": telemetry.get("motor_shutdown_reason") or telemetry.get("fault_reason"),
                    "genuine_fault_active": genuine_fault_active,
                    "comm_latency_ms": detection_latency_ms,
                    "human_label": None,
                }
                ins_res = db["sensor_readings"].insert_one(reading_doc)
                reading_doc["_id"] = ins_res.inserted_id
                self._last_synced_doc_key = self._build_doc_key(reading_doc)

                # Update Device document
                device_updates: Dict[str, Any] = {
                    "last_seen_at": now_dt,
                    "operating_mode": "HARDWARE_DEMO" if hardware_demo_ctx else source_mode,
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
                            "source_mode": "HARDWARE_DEMO" if hardware_demo_ctx else source_mode,
                            "operational_state": operational_state,
                            "system_state": str(telemetry.get("system_state") or "STOPPED"),
                            "motor_status": str(telemetry.get("motor_status", "STOPPED")),
                            "fault_latched": bool(telemetry.get("fault_latched", False) or requires_shutdown),
                            "genuine_fault_active": genuine_fault_active,
                            "green_run_led": indicators["green_run"],
                            "red_stop_led": indicators["red_stop"],
                            "yellow_alert_led": indicators["yellow_alert"],
                            "buzzer_active": indicators["buzzer"],
                            "active_fault_code": probable_subtype if operational_state != "NORMAL" else None,
                            "scenario_run_id": scenario_run_id,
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

                # Persist Security Event if IDS triggered or HARDWARE_DEMO CYBERATTACK probe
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
                            "scenario_run_id": scenario_run_id,
                        }
                    )
                elif hardware_demo_ctx and hardware_demo_ctx.get("scenario") == "CYBERATTACK":
                    sec_filter = {"device_id": device_id, "scenario_run_id": scenario_run_id}
                    if not db["security_events"].find_one(sec_filter):
                        rejected_cmd = hardware_demo_ctx.get("rejected_command") or {}
                        db["security_events"].insert_one(
                            {
                                "event_uid": f"SEC-{uuid.uuid4().hex[:8].upper()}",
                                "device_id": device_id,
                                "timestamp": now_dt,
                                "source_mode": "HARDWARE_DEMO",
                                "attack_type": "UNAUTHORIZED_COMMAND_PROBE",
                                "classification": "CYBERATTACK",
                                "severity": "HIGH",
                                "blocked": True,
                                "source_actor": "HARDWARE_DEMO_SECURITY_PROBE",
                                "description": (
                                    f"Isolated unauthorized command '{rejected_cmd.get('command', 'UNSAFE_BYPASS')}' rejected without actuation: "
                                    f"{rejected_cmd.get('rejection_reason', 'Not allowlisted')}."
                                ),
                                "evidence_json": rejected_cmd,
                                "scenario_run_id": scenario_run_id,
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

                # Deduplicated Incident creation / grouping
                if operational_state != "NORMAL" and incident_category:
                    inc_source_mode = (
                        "HARDWARE_DEMO"
                        if (hardware_demo_ctx and not genuine_fault_active)
                        else source_mode
                    )
                    dedup_key = (
                        f"{incident_category}:{probable_subtype}:{scenario_run_id}"
                        if scenario_run_id
                        else f"{incident_category}:{probable_subtype}"
                    )
                    existing = db["incidents"].find_one(
                        {
                            "device_id": device_id,
                            "source_mode": inc_source_mode,
                            "dedup_key": dedup_key,
                            "is_active": True,
                        }
                    )
                    motor_stop_confirmed = (
                        str(telemetry.get("motor_status", "STOPPED")) in ("STOPPED", "FAULT_LATCHED")
                        and int(telemetry.get("pwm_duty", 0) or 0) == 0
                        and float(telemetry.get("actual_rpm", 0.0) or 0.0) <= 0.5
                        and self._hall_verified_in_session
                        and str((telemetry.get("sensor_health") or {}).get("A3144", "HEALTHY")) == "HEALTHY"
                    )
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
                                    "simulated_evidence_json": simulated_evidence,
                                    "motor_stop_confirmed": new_stop_confirmed,
                                    "updated_at": now_dt,
                                }
                            },
                        )
                        rep_doc = db["reports"].find_one({"incident_id": existing["incident_id"]})
                        active_incident_dict = {
                            "incident_id": existing["incident_id"],
                            "category": existing["category"],
                            "probable_subtype": existing["probable_subtype"],
                            "severity": existing["severity"],
                            "event_count": new_count,
                            "scenario_run_id": existing.get("scenario_run_id"),
                            "report_id": rep_doc.get("report_id") if rep_doc else None,
                            "is_new": False,
                        }
                    else:
                        inc_id = f"INC-{now_dt.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"
                        inc_doc = {
                            "incident_id": inc_id,
                            "device_id": device_id,
                            "timestamp": now_dt,
                            "updated_at": now_dt,
                            "source_mode": inc_source_mode,
                            "category": incident_category,
                            "probable_subtype": probable_subtype,
                            "affected_component": affected_component,
                            "severity": severity,
                            "dedup_key": dedup_key,
                            "scenario_run_id": scenario_run_id,
                            "is_active": True,
                            "event_count": 1,
                            "readings_before_json": self._last_normal_snapshot or snapshot,
                            "readings_during_json": snapshot,
                            "trend_history_json": list(self._recent_telemetry)[-30:],
                            "deterministic_evidence_json": det_evidence,
                            "simulated_evidence_json": simulated_evidence,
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
                        db["incidents"].insert_one(inc_doc)
                        report_id = self._auto_generate_incident_report(db, inc_doc)
                        active_incident_dict = {
                            "incident_id": inc_id,
                            "category": incident_category,
                            "probable_subtype": probable_subtype,
                            "severity": severity,
                            "event_count": 1,
                            "scenario_run_id": scenario_run_id,
                            "report_id": report_id,
                            "is_new": True,
                        }

                total_incidents = db["incidents"].count_documents({})
                db_persisted = True
        except Exception as exc:
            db_persisted = False
            db_error = str(exc)

        # Compose live state payload for WebSocket & API
        self.latest_state = {
            "timestamp": now_dt.isoformat(),
            "device_id": device_id,
            "source_mode": source_mode,
            "operational_state": operational_state,
            "system_state": telemetry.get("system_state", "STOPPED"),
            "operating_mode": str(telemetry.get("operating_mode") or self.motor_controller.last_known_operating_mode),
            "standalone_enabled": bool(telemetry.get("standalone_enabled", self.motor_controller.last_known_standalone_enabled)),
            "hardware_armed": self.motor_controller.last_known_armed,
            "genuine_fault_active": genuine_fault_active,
            "scenario_active": bool(hardware_demo_ctx),
            "scenario_name": hardware_demo_ctx.get("scenario") if hardware_demo_ctx else None,
            "scenario_run_id": scenario_run_id,
            "simulated_evidence": simulated_evidence,
            "db_persisted": db_persisted,
            "db_error": db_error,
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
            "motor_startup_diagnostics": {
                "operating_mode": str(telemetry.get("operating_mode") or self.motor_controller.last_known_operating_mode),
                "standalone_enabled": bool(telemetry.get("standalone_enabled", self.motor_controller.last_known_standalone_enabled)),
                "standalone_target_rpm": float(telemetry.get("standalone_target_rpm") or 120.0),
                "hardware_armed": self.motor_controller.last_known_armed,
                "motor_start_requested": bool(telemetry.get("motor_start_requested", False)),
                "motor_start_accepted": bool(telemetry.get("motor_start_accepted", False)),
                "pwm_initialized": telemetry.get("pwm_initialized", True),
                "drive_output_mode": str(telemetry.get("drive_output_mode") or "STOPPED"),
                "ledc_actual_freq_hz": int(telemetry.get("ledc_actual_freq_hz", 0) or 0),
                "ledc_read_duty_raw": int(telemetry.get("ledc_read_duty_raw", 0) or 0),
                "lpwm_state": bool(telemetry.get("lpwm_state", False)),
                "diag_active": bool(telemetry.get("diag_active", False)),
                "target_rpm": float(telemetry.get("commanded_rpm", 0.0) or 0.0),
                "calculated_pwm_duty": int(telemetry.get("calculated_pwm_duty", telemetry.get("pwm_duty", 0)) or 0),
                "applied_pwm_duty": int(telemetry.get("applied_pwm_duty", telemetry.get("pwm_duty", 0)) or 0),
                "r_en_state": bool(telemetry.get("r_en_state", str(telemetry.get("motor_status", "STOPPED")) == "RUNNING")),
                "l_en_state": bool(telemetry.get("l_en_state", str(telemetry.get("motor_status", "STOPPED")) == "RUNNING")),
                "hall_pulse_count": int(telemetry.get("hall_pulse_count", 0) or 0),
                "hall_pin_state": bool(telemetry.get("hall_pin_state", False)),
                "hall_last_pulse_age_ms": int(telemetry.get("hall_last_pulse_age_ms", 0) or 0),
                "last_run_hall_delta": int(telemetry.get("last_run_hall_delta", 0) or 0),
                "last_run_max_rpm": float(telemetry.get("last_run_max_rpm", 0.0) or 0.0),
                "last_run_peak_vib": float(telemetry.get("last_run_peak_vib", 0.0) or 0.0),
                "last_diag_conclusion": str(telemetry.get("last_diag_conclusion") or "NONE"),
                "actual_rpm": float(telemetry.get("actual_rpm", 0.0) or 0.0),
                "last_ack_cmd_id": telemetry.get("last_ack_cmd_id"),
                "last_ack_status": telemetry.get("last_ack_status"),
                "last_ack_detail": telemetry.get("last_ack_detail") or (self.motor_controller.last_ack or {}).get("detail"),
                "motor_shutdown_reason": telemetry.get("motor_shutdown_reason") or telemetry.get("fault_reason") or "NONE",
                "last_startup_diagnostic": self.last_startup_diagnostic,
                "last_output_diagnostic": self.last_output_diagnostic,
            },
            "stop_confirmation": {
                "stop_command_issued": stop_issued or (self.motor_controller.stop_command_issued_at is not None),
                "motor_output_disabled": (
                    str(telemetry.get("motor_status", "STOPPED")) in ("STOPPED", "FAULT_LATCHED")
                    and int(telemetry.get("pwm_duty", 0) or 0) == 0
                    and float(telemetry.get("commanded_rpm", 0.0) or 0.0) <= 0.5
                ),
                "zero_measured_rpm": float(telemetry.get("actual_rpm", 0.0) or 0.0) <= 0.5,
                "hall_sensor_verified": self._hall_verified_in_session and (
                    str((telemetry.get("sensor_health") or {}).get("A3144", "HEALTHY")) == "HEALTHY"
                ),
                "verified_physical_stop": (
                    str(telemetry.get("motor_status", "STOPPED")) in ("STOPPED", "FAULT_LATCHED")
                    and int(telemetry.get("pwm_duty", 0) or 0) == 0
                    and float(telemetry.get("actual_rpm", 0.0) or 0.0) <= 0.5
                    and self._hall_verified_in_session
                    and str((telemetry.get("sensor_health") or {}).get("A3144", "HEALTHY")) == "HEALTHY"
                ),
                "physical_stop_confirmed": (
                    str(telemetry.get("motor_status", "STOPPED")) in ("STOPPED", "FAULT_LATCHED")
                    and int(telemetry.get("pwm_duty", 0) or 0) == 0
                    and float(telemetry.get("actual_rpm", 0.0) or 0.0) <= 0.5
                    and self._hall_verified_in_session
                    and str((telemetry.get("sensor_health") or {}).get("A3144", "HEALTHY")) == "HEALTHY"
                ),
            },
        }
        return self.latest_state

    @staticmethod
    def _classify_offline_fault(fault_reason: str, fault_class: str) -> Dict[str, str]:
        reason_u = fault_reason.upper()
        cls_u = fault_class.upper()
        if cls_u == "MOTOR_DRIVE_OR_HALL_UNCONFIRMED" or "ZERO_HALL_FEEDBACK_OR_NON_ROTATION" in reason_u:
            return {
                "category": "Sensor / Drive Unconfirmed",
                "subtype": "Zero Hall Feedback or Motor Driver Non-Rotation (Offline)",
                "component": f"{settings.device_id}:BTS7960 & A3144 (GPIO25/26/27/14/32)",
                "severity": "HIGH",
            }
        if "HALL_FEEDBACK_MISSING_MOTOR_ACTIVE" in reason_u:
            return {
                "category": "Sensor Fault",
                "subtype": "A3144 Hall Feedback Missing During Active Motion (Offline)",
                "component": f"{settings.device_id}:A3144:GPIO32",
                "severity": "HIGH",
            }
        if cls_u == "SENSOR_CONFIG_FAULT" or "CONFIG" in reason_u or "MPU6500_UNEXPECTED_RESET" in reason_u:
            return {
                "category": "Sensor Fault",
                "subtype": f"MPU6500 — {fault_reason.replace('_', ' ').title()}",
                "component": f"{settings.device_id}:MPU6500:0x68 (ACCEL_CONFIG 0x1C)",
                "severity": "HIGH",
            }
        if cls_u == "SENSOR_FAULT" or "SENSOR_FAILURE" in reason_u or "PWM_" in reason_u:
            comp = "Hardware Sensor Subsystem"
            if "MPU6500" in reason_u:
                comp = f"{settings.device_id}:MPU6500:0x68"
            elif "DS18B20_1" in reason_u:
                comp = f"{settings.device_id}:DS18B20_1:GPIO4"
            elif "DS18B20_2" in reason_u:
                comp = f"{settings.device_id}:DS18B20_2:GPIO4"
            elif "A3144" in reason_u:
                comp = f"{settings.device_id}:A3144:GPIO32"
            elif "PWM" in reason_u:
                comp = "BTS7960 LEDC PWM (GPIO25/26)"
            return {
                "category": "Sensor Fault",
                "subtype": f"{fault_reason.replace('_', ' ').title()} (Offline)",
                "component": comp,
                "severity": "HIGH",
            }
        if cls_u == "COMM_FAILURE" or "COMM_TIMEOUT" in reason_u:
            return {
                "category": "Communication Failure",
                "subtype": "Heartbeat Timeout Loss (Offline)",
                "component": "USB Serial Control Link",
                "severity": "HIGH",
            }
        comp = "12V DC Geared Motor & Conveyor Drive"
        if "OVERTEMP" in reason_u:
            comp = "Motor Casing / DS18B20 Thermal Zone"
        elif "VIBRATION" in reason_u:
            comp = "Conveyor Roller / Drive Bearings (MPU6500)"
        elif "STALL" in reason_u:
            comp = "Drive Shaft / A3144 Hall & BTS7960"
        return {
            "category": "Mechanical Fault",
            "subtype": f"{fault_reason.replace('_', ' ').title()} (Offline)",
            "component": comp,
            "severity": "CRITICAL",
        }

    def process_offline_incident(
        self,
        packet: Dict[str, Any],
        source_mode: str = "HARDWARE",
    ) -> Dict[str, Any]:
        """Persist a single ESP32 offline incident idempotently in MongoDB Atlas with full AI/XAI analysis."""
        off_id = str(packet.get("offline_incident_id") or "").strip()
        if not off_id:
            return {"status": "rejected", "detail": "Missing offline_incident_id", "created": False}

        device_id = str(packet.get("device_id") or settings.device_id)
        fault_reason = str(packet.get("fault_reason") or "GENUINE_OFFLINE_FAULT")
        fault_class = str(packet.get("fault_class") or "MECHANICAL_FAULT").upper()
        op_mode = str(packet.get("operating_mode") or "STANDALONE").upper()
        motor_was_running = bool(packet.get("motor_was_running", False))
        protective_action = str(packet.get("protective_action") or "MOTOR_STOP_LATCHED_BUZZER_ON")
        rec_boot_epoch = packet.get("boot_epoch")
        rec_uptime_ms = packet.get("uptime_ms")
        readings = dict(packet.get("readings") or {})
        thresholds = dict(packet.get("thresholds") or {})

        # Honest timestamp attribution (never fabricate historical wall-clock time across reboots)
        synced_dt = datetime.now(timezone.utc)
        curr_epoch = packet.get("_esp_boot_epoch")
        curr_uptime = packet.get("_esp_uptime_ms")
        if (
            curr_epoch is not None
            and rec_boot_epoch is not None
            and rec_uptime_ms is not None
            and curr_uptime is not None
            and int(curr_epoch) > 0
            and int(rec_boot_epoch) == int(curr_epoch)
            and int(curr_uptime) >= int(rec_uptime_ms)
        ):
            occ_dt = synced_dt - timedelta(milliseconds=(int(curr_uptime) - int(rec_uptime_ms)))
            ts_source = "ESTIMATED_FROM_ESP32_UPTIME_OFFSET"
        else:
            occ_dt = synced_dt
            ts_source = "SYNC_TIME_ONLY_ESP32_RESTARTED_NO_RTC"

        with db_session() as db:
            existing = db["incidents"].find_one({"offline_incident_id": off_id})
            if existing:
                return {
                    "status": "duplicate_acknowledged",
                    "created": False,
                    "incident_id": existing["incident_id"],
                    "offline_incident_id": off_id,
                    "synced_at": coerce_utc(existing.get("synced_at") or synced_dt).isoformat(),
                    "timestamp_source": existing.get("timestamp_source", ts_source),
                }

            tel_for_ml = {
                "commanded_rpm": readings.get("commanded_rpm", 0.0) or 0.0,
                "actual_rpm": readings.get("actual_rpm", 0.0) or 0.0,
                "temperature": readings.get("temperature"),
                "temperature_1": readings.get("temperature_1"),
                "temperature_2": readings.get("temperature_2"),
                "temperature_difference": readings.get("temperature_difference"),
                "vibration_rms": readings.get("vibration_rms", 0.0) or 0.0,
                "acceleration_x": readings.get("acceleration_x", 0.0) or 0.0,
                "acceleration_y": readings.get("acceleration_y", 0.0) or 0.0,
                "acceleration_z": readings.get("acceleration_z", 9.81) or 9.81,
                "pwm_duty": readings.get("pwm_duty", 0) or 0,
                "motor_status": str(packet.get("motor_status") or ("RUNNING" if motor_was_running else "STOPPED")),
                "sensor_health": readings.get("sensor_health") or {},
            }
            if tel_for_ml["temperature"] is None:
                valid_t = [float(v) for v in (tel_for_ml["temperature_1"], tel_for_ml["temperature_2"]) if v is not None]
                if valid_t:
                    tel_for_ml["temperature"] = round(sum(valid_t) / len(valid_t), 2)

            feature_dict = extract_feature_vector(tel_for_ml, temp_roc=0.0, comm_verified=1.0)
            ml_result = self.ml_predictor.predict(feature_dict)
            shap_result = self.shap_service.explain(
                feature_dict=feature_dict,
                scaled_vector=ml_result["scaled_vector"],
                predicted_label=ml_result["predicted_label"],
                class_index=ml_result["predicted_class_index"],
                confidence=ml_result["confidence"],
            )

            meta = self._classify_offline_fault(fault_reason, fault_class)
            inc_id = f"INC-{synced_dt.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"
            ai_payload = {
                "predicted_label": ml_result["predicted_label"],
                "predicted_category": ml_result["predicted_category"],
                "confidence": ml_result["confidence"],
                "anomaly_score": ml_result["anomaly_score"],
                "is_unknown_anomaly": ml_result["is_unknown_anomaly"],
                "probabilities": ml_result["probabilities"],
            }
            det_evidence = {
                "offline_recorded": True,
                "offline_incident_id": off_id,
                "fault_reason": fault_reason,
                "fault_class": fault_class,
                "operating_mode": op_mode,
                "motor_was_running": motor_was_running,
                "recorded_boot_epoch": rec_boot_epoch,
                "recorded_uptime_ms": rec_uptime_ms,
                "timestamp_source": ts_source,
                "thresholds": thresholds,
                "raw_imu_snapshot": {
                    "raw_accel_x": readings.get("raw_accel_x"),
                    "raw_accel_y": readings.get("raw_accel_y"),
                    "raw_accel_z": readings.get("raw_accel_z"),
                    "accel_magnitude": readings.get("accel_magnitude"),
                    "mpu_accel_range_g": readings.get("mpu_accel_range_g"),
                    "mpu_accel_config_reg": readings.get("mpu_accel_config_reg"),
                    "mpu_pwr_mgmt_1_reg": readings.get("mpu_pwr_mgmt_1_reg"),
                    "mpu_config_valid": readings.get("mpu_config_valid"),
                    "mpu_cal_status": readings.get("mpu_cal_status"),
                    "vibration_status": readings.get("vibration_status"),
                },
            }

            prediction_id = uuid.uuid4().hex[:16]
            db["ai_predictions"].insert_one(
                {
                    "prediction_id": prediction_id,
                    "device_id": device_id,
                    "timestamp": occ_dt,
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
                    "timestamp": occ_dt,
                }
            )

            stop_confirmed = (
                str(packet.get("motor_status") or "STOPPED") in ("STOPPED", "FAULT_LATCHED")
                and int(readings.get("pwm_duty", 0) or 0) == 0
                and float(readings.get("actual_rpm", 0.0) or 0.0) <= 0.5
            )
            inc_doc = {
                "incident_id": inc_id,
                "offline_incident_id": off_id,
                "offline_recorded": True,
                "recorded_boot_epoch": rec_boot_epoch,
                "recorded_uptime_ms": rec_uptime_ms,
                "synced_at": synced_dt,
                "timestamp_source": ts_source,
                "operating_mode": op_mode,
                "device_id": device_id,
                "timestamp": occ_dt,
                "updated_at": synced_dt,
                "source_mode": source_mode,
                "category": meta["category"],
                "probable_subtype": meta["subtype"],
                "affected_component": meta["component"],
                "severity": meta["severity"],
                "dedup_key": f"OFFLINE:{off_id}",
                "scenario_run_id": None,
                "is_active": True,
                "event_count": 1,
                "readings_before_json": None,
                "readings_during_json": readings,
                "trend_history_json": None,
                "deterministic_evidence_json": det_evidence,
                "simulated_evidence_json": None,
                "security_evidence_json": None,
                "ai_prediction_json": ai_payload,
                "shap_explanation_json": shap_result,
                "protective_action": protective_action,
                "detection_latency_ms": 0.0,
                "stop_command_issued": False,
                "motor_stop_confirmed": stop_confirmed,
                "recommended_action": shap_result.get("recommended_action")
                or "Inspect affected hardware subsystem and clear fault latch locally via long-press BOOT (1.5s) or RESET_FAULT.",
                "resolution_status": "OPEN",
                "resolved_at": None,
                "resolution_notes": None,
            }
            try:
                db["incidents"].insert_one(inc_doc)
            except DuplicateKeyError:
                existing = db["incidents"].find_one({"offline_incident_id": off_id})
                return {
                    "status": "duplicate_acknowledged",
                    "created": False,
                    "incident_id": existing["incident_id"] if existing else inc_id,
                    "offline_incident_id": off_id,
                    "synced_at": synced_dt.isoformat(),
                    "timestamp_source": ts_source,
                }

            total_incidents = db["incidents"].count_documents({})

        if self.latest_state:
            self.latest_state["total_incidents"] = total_incidents
            self.latest_state["last_synced_incident"] = {
                "incident_id": inc_id,
                "offline_incident_id": off_id,
                "category": meta["category"],
                "probable_subtype": meta["subtype"],
                "severity": meta["severity"],
                "synced_at": synced_dt.isoformat(),
            }

        return {
            "status": "synced",
            "created": True,
            "incident_id": inc_id,
            "offline_incident_id": off_id,
            "category": meta["category"],
            "probable_subtype": meta["subtype"],
            "severity": meta["severity"],
            "synced_at": synced_dt.isoformat(),
            "occurrence_timestamp": occ_dt.isoformat(),
            "timestamp_source": ts_source,
            "ai_prediction": ai_payload,
            "shap_explanation": shap_result,
        }
