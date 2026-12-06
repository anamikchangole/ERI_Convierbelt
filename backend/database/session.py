from contextlib import contextmanager
from typing import Generator, Optional

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.database import Database

from backend.config import settings
from backend.database.models import utcnow

_client: Optional[MongoClient] = None


def get_mongo_client() -> MongoClient:
    """Return a singleton timezone-aware PyMongo client."""
    global _client
    if _client is None:
        _client = MongoClient(
            settings.mongo_uri,
            tz_aware=True,
            serverSelectionTimeoutMS=5000,
        )
    return _client


def get_database() -> Database:
    """Return the configured MongoDB database instance."""
    return get_mongo_client()[settings.mongo_db_name]


def close_db() -> None:
    """Close the singleton MongoDB connection pool."""
    global _client
    if _client is not None:
        _client.close()
        _client = None


def next_sequence_id(db: Database, name: str) -> int:
    """Atomically increment and return an integer counter in the `counters` collection."""
    doc = db["counters"].find_one_and_update(
        {"_id": name},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


def init_db() -> None:
    """Create MongoDB indexes and seed default device and calibration documents if missing."""
    db = get_database()

    # Indexes mirroring the schema access patterns
    db["devices"].create_index([("device_id", ASCENDING)], unique=True)
    db["calibration_settings"].create_index([("device_id", ASCENDING)], unique=True)

    db["sensor_readings"].create_index([("reading_id", ASCENDING)], unique=True)
    db["sensor_readings"].create_index([("timestamp", DESCENDING)])
    db["sensor_readings"].create_index(
        [("device_id", ASCENDING), ("source_mode", ASCENDING), ("timestamp", DESCENDING)],
        name="ix_readings_device_time_mode",
    )

    db["sensor_health"].create_index([("timestamp", DESCENDING)])
    db["sensor_health"].create_index([("device_id", ASCENDING), ("status", ASCENDING)])

    db["machine_status"].create_index([("timestamp", DESCENDING)])
    db["machine_status"].create_index([("device_id", ASCENDING)])

    db["incidents"].create_index([("incident_id", ASCENDING)], unique=True)
    db["incidents"].create_index([("offline_incident_id", ASCENDING)], unique=True, sparse=True, name="ux_incidents_offline_id")
    db["incidents"].create_index([("timestamp", DESCENDING)])
    db["incidents"].create_index([("resolution_status", ASCENDING)])
    db["incidents"].create_index(
        [
            ("device_id", ASCENDING),
            ("source_mode", ASCENDING),
            ("dedup_key", ASCENDING),
            ("is_active", ASCENDING),
        ],
        name="ix_incidents_active_dedup",
    )
    db["incidents"].create_index(
        [("device_id", ASCENDING), ("scenario_run_id", ASCENDING)],
        name="ix_incidents_device_scenario_run",
    )

    db["scenario_runs"].create_index([("scenario_run_id", ASCENDING)], unique=True)
    db["scenario_runs"].create_index([("started_at", DESCENDING)])

    db["command_logs"].create_index([("cmd_id", ASCENDING)], unique=True)
    db["command_logs"].create_index([("timestamp", DESCENDING)])

    db["security_events"].create_index([("event_uid", ASCENDING)], unique=True)
    db["security_events"].create_index([("timestamp", DESCENDING)])
    db["security_events"].create_index([("classification", ASCENDING)])

    db["ai_predictions"].create_index([("prediction_id", ASCENDING)], unique=True)
    db["ai_predictions"].create_index([("timestamp", DESCENDING)])
    db["xai_explanations"].create_index([("prediction_id", ASCENDING)], unique=True)

    db["reports"].create_index([("report_id", ASCENDING)], unique=True)
    db["reports"].create_index([("incident_id", ASCENDING)])
    db["reports"].create_index([("created_at", DESCENDING)])

    now = utcnow()
    db["devices"].update_one(
        {"device_id": settings.device_id},
        {
            "$setOnInsert": {
                "device_id": settings.device_id,
                "name": "ESP32 Conveyor Prototype (WROOM-32)",
                "firmware_version": "1.0.0",
                "serial_port": None,
                "connection_status": "DISCONNECTED",
                "operating_mode": "HARDWARE",
                "last_seen_at": None,
                "uptime_ms": 0,
                "created_at": now,
            }
        },
        upsert=True,
    )

    db["calibration_settings"].update_one(
        {"device_id": settings.device_id},
        {
            "$setOnInsert": {
                "device_id": settings.device_id,
                "hall_pulses_per_rev": 1,
                "max_safe_rpm": settings.max_safe_rpm,
                "min_safe_rpm": settings.min_safe_rpm,
                "max_safe_temp_c": settings.max_safe_temp_c,
                "max_safe_vibration_rms": settings.max_safe_vibration_rms,
                "heartbeat_timeout_sec": settings.heartbeat_timeout_sec,
                "buzzer_active_high": settings.buzzer_active_high,
                "redundant_sensors_json": {
                    "ds18b20_count": 2,
                    "mpu6050_count": 1,
                    "independent_belt_rpm_sensor": False,
                },
                "updated_at": now,
            }
        },
        upsert=True,
    )


def get_db() -> Generator[Database, None, None]:
    yield get_database()


@contextmanager
def db_session() -> Generator[Database, None, None]:
    yield get_database()
