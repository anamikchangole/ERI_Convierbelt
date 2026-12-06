from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def coerce_utc(dt: Any) -> Optional[datetime]:
    """Ensure datetime retrieved from BSON or dict is timezone-aware UTC."""
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass
class Incident:
    """Attribute-accessible Incident wrapper over a MongoDB `incidents` document."""

    incident_id: str
    device_id: str
    timestamp: datetime
    source_mode: str
    category: str
    probable_subtype: str
    affected_component: str
    severity: str
    dedup_key: str
    protective_action: str
    recommended_action: str
    updated_at: Optional[datetime] = None
    is_active: bool = True
    event_count: int = 1
    readings_before_json: Optional[Dict[str, Any]] = None
    readings_during_json: Optional[Dict[str, Any]] = None
    trend_history_json: Optional[List[Dict[str, Any]]] = None
    deterministic_evidence_json: Optional[Dict[str, Any]] = None
    security_evidence_json: Optional[Dict[str, Any]] = None
    ai_prediction_json: Optional[Dict[str, Any]] = None
    shap_explanation_json: Optional[Dict[str, Any]] = None
    detection_latency_ms: float = 0.0
    stop_command_issued: bool = False
    motor_stop_confirmed: bool = False
    resolution_status: str = "OPEN"
    resolved_at: Optional[datetime] = None
    resolution_notes: Optional[str] = None
    scenario_run_id: Optional[str] = None
    simulated_evidence_json: Optional[Dict[str, Any]] = None
    offline_recorded: bool = False
    offline_incident_id: Optional[str] = None
    recorded_boot_epoch: Optional[int] = None
    recorded_uptime_ms: Optional[int] = None
    synced_at: Optional[datetime] = None
    timestamp_source: Optional[str] = None
    operating_mode: Optional[str] = None

    @classmethod
    def from_doc(cls, doc: Dict[str, Any]) -> "Incident":
        return cls(
            incident_id=doc["incident_id"],
            device_id=doc["device_id"],
            timestamp=coerce_utc(doc.get("timestamp")) or utcnow(),
            updated_at=coerce_utc(doc.get("updated_at")),
            source_mode=doc.get("source_mode", "HARDWARE"),
            category=doc["category"],
            probable_subtype=doc["probable_subtype"],
            affected_component=doc["affected_component"],
            severity=doc["severity"],
            dedup_key=doc.get("dedup_key", ""),
            is_active=bool(doc.get("is_active", True)),
            event_count=int(doc.get("event_count", 1)),
            readings_before_json=doc.get("readings_before_json"),
            readings_during_json=doc.get("readings_during_json"),
            trend_history_json=doc.get("trend_history_json"),
            deterministic_evidence_json=doc.get("deterministic_evidence_json"),
            security_evidence_json=doc.get("security_evidence_json"),
            ai_prediction_json=doc.get("ai_prediction_json"),
            shap_explanation_json=doc.get("shap_explanation_json"),
            protective_action=doc.get("protective_action", "NONE"),
            detection_latency_ms=float(doc.get("detection_latency_ms", 0.0)),
            stop_command_issued=bool(doc.get("stop_command_issued", False)),
            motor_stop_confirmed=bool(doc.get("motor_stop_confirmed", False)),
            recommended_action=doc.get("recommended_action", ""),
            resolution_status=doc.get("resolution_status", "OPEN"),
            resolved_at=coerce_utc(doc.get("resolved_at")),
            resolution_notes=doc.get("resolution_notes"),
            scenario_run_id=doc.get("scenario_run_id"),
            simulated_evidence_json=doc.get("simulated_evidence_json"),
            offline_recorded=bool(doc.get("offline_recorded", False)),
            offline_incident_id=doc.get("offline_incident_id"),
            recorded_boot_epoch=doc.get("recorded_boot_epoch"),
            recorded_uptime_ms=doc.get("recorded_uptime_ms"),
            synced_at=coerce_utc(doc.get("synced_at")),
            timestamp_source=doc.get("timestamp_source"),
            operating_mode=doc.get("operating_mode"),
        )


@dataclass
class ReportRecord:
    """Attribute-accessible Report wrapper over a MongoDB `reports` document."""

    report_id: str
    incident_id: Optional[str]
    report_format: str
    file_path: str
    file_size_bytes: int = 0
    created_at: datetime = field(default_factory=utcnow)
