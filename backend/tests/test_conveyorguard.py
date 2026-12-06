import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.cybersecurity.ids_monitor import CyberSecurityMonitor
from backend.database.session import get_mongo_client, init_db
from backend.diagnostics.mechanical import MechanicalDiagnostics
from backend.diagnostics.sensor_health import SensorHealthMonitor
from backend.hardware.motor_controller import MotorController
from backend.hardware.serial_manager import SerialManager
from backend.main import app
from backend.ml.trainer import train_models
from backend.reports.report_generator import ReportGenerator
from backend.simulation.simulator import SimulationEngine


@pytest.fixture(scope="module", autouse=True)
def setup_env():
    orig_db = settings.mongo_db_name
    settings.mongo_db_name = "conveyorguard_test"
    init_db()
    if not (settings.trained_models_dir / "rf_model.joblib").exists():
        train_models(force_regenerate=False)
    yield
    get_mongo_client().drop_database("conveyorguard_test")
    settings.mongo_db_name = orig_db


def _normal_telemetry(**overrides):
    base = {
        "device_id": "CONVEYOR-01",
        "sequence": 100,
        "uptime_ms": 15000,
        "commanded_rpm": 100.0,
        "actual_rpm": 98.0,
        "motor_current": 0.85,
        "motor_voltage": 12.0,
        "motor_power": 10.2,
        "temperature": 31.5,
        "vibration_rms": 0.12,
        "acceleration_x": 0.02,
        "acceleration_y": -0.01,
        "acceleration_z": 9.81,
        "pwm_duty": 55,
        "motor_status": "RUNNING",
        "sensor_health": {
            "INA226": "HEALTHY",
            "MPU6050": "HEALTHY",
            "DS18B20": "HEALTHY",
            "A3144": "HEALTHY",
        },
        "fault_latched": False,
        "heartbeat_age_ms": 200,
    }
    base.update(overrides)
    return base


def test_serial_discovery_and_motor_safety_interlocks():
    ports = SerialManager.discover_ports()
    assert isinstance(ports, list)

    sm = SerialManager()
    mc = MotorController(sm)

    # Cannot start while disconnected
    res = mc.validate_and_execute("START_MOTOR", {"target_rpm": 100})
    assert not res["accepted"]
    assert res["status"] == "DISCONNECTED"

    # Mock connected serial port and test latched fault block + out-of-range block
    sm._serial = MagicMock(is_open=True)
    sm.send_command = MagicMock(return_value={"cmd_id": "CMD-1", "seq": 1, "status": "OK", "detail": "MOTOR_STARTED", "latency_ms": 4.2})

    # Latched fault blocks START_MOTOR
    mc.update_observed_state(fault_latched=True, actual_rpm=0.0, motor_status="FAULT_LATCHED")
    res_latched = mc.validate_and_execute("START_MOTOR", {"target_rpm": 100})
    assert not res_latched["accepted"]
    assert "RESET_FAULT" in res_latched["detail"]

    # Out-of-range RPM rejected
    mc.update_observed_state(fault_latched=False, actual_rpm=0.0, motor_status="STOPPED")
    res_range = mc.validate_and_execute("START_MOTOR", {"target_rpm": 350})
    assert not res_range["accepted"]

    # Valid start succeeds and tracks stop confirmation state
    res_ok = mc.validate_and_execute("START_MOTOR", {"target_rpm": 100})
    assert res_ok["accepted"]
    mc.update_observed_state(fault_latched=False, actual_rpm=98.0, motor_status="RUNNING")
    assert not mc.physical_stop_confirmed
    mc.validate_and_execute("STOP_MOTOR")
    assert mc.stop_command_issued_at is not None
    mc.update_observed_state(fault_latched=False, actual_rpm=0.0, motor_status="STOPPED")
    assert mc.physical_stop_confirmed


def test_sensor_fault_detection_and_single_sensor_disclosure():
    mon = SensorHealthMonitor("CONVEYOR-01")

    # 1. INA226 inconsistent power P != V*I
    res_ina = mon.evaluate(_normal_telemetry(motor_power=25.0))
    assert not res_ina["overall_healthy"]
    assert res_ina["primary_fault"]["sensor_type"] == "INA226"
    assert res_ina["primary_fault"]["fault_subtype"] == "INCONSISTENT_PHYSICAL_MEASUREMENT"

    # 2. DS18B20 85.0°C power-on reset error
    res_ds = mon.evaluate(_normal_telemetry(temperature=85.0))
    assert not res_ds["overall_healthy"]
    assert res_ds["primary_fault"]["sensor_type"] == "DS18B20"

    # 3. MPU6050 zero vector
    res_mpu = mon.evaluate(_normal_telemetry(acceleration_x=0.0, acceleration_y=0.0, acceleration_z=0.0))
    assert not res_mpu["overall_healthy"]
    assert res_mpu["primary_fault"]["sensor_type"] == "MPU6050"

    # 4. A3144 missing pulses while current nominal -> single sensor note must disclose limitation
    res_hall = mon.evaluate(_normal_telemetry(actual_rpm=0.0, motor_current=0.82))
    assert not res_hall["overall_healthy"]
    assert res_hall["primary_fault"]["sensor_type"] == "A3144"
    assert res_hall["primary_fault"]["conclusive_distinction"] is False


def test_mechanical_diagnostics_corroboration_rules():
    mech = MechanicalDiagnostics()
    limits = {"max_safe_current_a": 3.5, "max_safe_temp_c": 65.0, "max_safe_vibration_rms": 1.8}

    # Motor overload: high current + dropped RPM
    d_overload = mech.evaluate(_normal_telemetry(motor_current=2.3, actual_rpm=60.0), limits)
    assert d_overload.fault_detected
    assert d_overload.fault_subtype == "Motor overload"
    assert len(d_overload.corroborating_signals) >= 2

    # Single-sensor critical current ONLY (RPM normal, vib normal, temp normal) -> must NOT classify specific fault
    d_single = mech.evaluate(_normal_telemetry(motor_current=3.8, actual_rpm=98.0, vibration_rms=0.1, temperature=31.0), limits)
    assert d_single.fault_detected
    assert d_single.fault_subtype == "Suspected mechanical fault"


def test_cybersecurity_ids_blocking_and_distinction():
    ids = CyberSecurityMonitor()

    # Unauthorized token
    v1 = ids.inspect_incoming_command({"cmd": "START_MOTOR", "auth_token": "WRONG", "seq": 1, "params": {"target_rpm": 100}})
    assert v1.detected and v1.blocked
    assert v1.classification == "VERIFIED_SECURITY_VIOLATION"
    assert v1.attack_type == "UNAUTHORIZED_CONTROL_REQUEST"

    # Valid command establishes sequence 10
    v_ok = ids.inspect_incoming_command({
        "cmd_id": "CMD-VALID-1",
        "cmd": "START_MOTOR",
        "auth_token": settings.operator_session_token,
        "session_id": "TEST-SESS",
        "seq": 10,
        "params": {"target_rpm": 100},
    })
    assert not v_ok.detected

    # Replay stale sequence 5 <= 10
    v_rep = ids.inspect_incoming_command({
        "cmd_id": "CMD-REPLAY-1",
        "cmd": "START_MOTOR",
        "auth_token": settings.operator_session_token,
        "session_id": "TEST-SESS",
        "seq": 5,
        "params": {"target_rpm": 100},
    })
    assert v_rep.detected and v_rep.attack_type == "REPLAY_ATTEMPT"

    # Heartbeat loss distinguished as COMM_FAILURE
    v_hb = ids.inspect_telemetry(_normal_telemetry(heartbeat_age_ms=8500))
    assert v_hb.detected and v_hb.classification == "COMM_FAILURE"


def test_simulation_isolation_and_incident_dedup_and_reports_and_xai():
    with TestClient(app) as client:
        # 1. Health check
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["ml_loaded"] is True
        assert r_health.json()["database"] == "mongodb"
        assert r_health.json()["db_connected"] is True

        # 2. Step simulation under Mechanical Overload twice -> should deduplicate into 1 active incident
        client.post("/api/simulation/update", json={
            "scenario": "MECHANICAL_FAULT",
            "subtype": "motor_overload",
            "params": {"commanded_rpm": 110, "load_factor": 1.6, "vibration_multiplier": 1.4},
        })
        s1 = client.post("/api/simulation/step").json()
        s2 = client.post("/api/simulation/step").json()

        assert s1["source_mode"] == "SIMULATION"
        assert s1["operational_state"] == "MECHANICAL_FAULT"
        assert s1["indicators"]["red_stop"] is True
        assert s1["indicators"]["yellow_alert"] is True
        assert s1["indicators"]["buzzer"] is True
        assert s1["indicators"]["green_run"] is False
        assert len(s1["shap_explanation"]["top_features"]) > 0
        assert s1["active_incident"]["incident_id"] == s2["active_incident"]["incident_id"]
        assert s2["active_incident"]["event_count"] >= 2

        inc_id = s1["active_incident"]["incident_id"]

        # 3. Generate PDF, HTML, JSON, CSV reports
        for fmt in ("PDF", "HTML", "JSON", "CSV"):
            rep = client.post(f"/api/reports/generate/{inc_id}?fmt={fmt}")
            assert rep.status_code == 200
            data = rep.json()
            assert data["file_size_bytes"] > 0
            assert Path(data["file_path"]).exists()

        # 4. Resolve incident
        res_patch = client.patch(
            f"/api/incidents/{inc_id}/resolve",
            json={"resolution_status": "RESOLVED", "resolution_notes": "Test resolved"},
        )
        assert res_patch.status_code == 200
        assert res_patch.json()["is_active"] is False

        # 5. Unauthorized command via API blocked by IDS before motor execution
        r_attack = client.post("/api/control/command", json={
            "cmd": "START_MOTOR",
            "target_rpm": 100,
            "auth_token": "ROGUE",
            "mode": "HARDWARE",
        })
        assert r_attack.status_code == 200
        assert r_attack.json()["blocked_by_ids"] is True

        # 6. Check ML metrics
        r_ml = client.get("/api/ml/metrics")
        assert r_ml.status_code == 200
        ml_meta = r_ml.json()
        assert ml_meta["synthetic_validation"]["accuracy"] > 0.75
        assert "hardware_validation" in ml_meta

        # Stop simulation cleanly
        client.post("/api/simulation/stop")


def test_websocket_calibration_and_csv_export():
    with TestClient(app) as client:
        # Step simulation once so latest_state & sensor_readings exist
        client.post("/api/simulation/update", json={
            "scenario": "NORMAL",
            "subtype": "nominal_run",
            "params": {"commanded_rpm": 100.0},
        })
        step = client.post("/api/simulation/step")
        assert step.status_code == 200

        # WebSocket /ws/live pushes initial state immediately
        with client.websocket_connect("/ws/live") as ws:
            msg = ws.receive_json()
            assert msg["device_id"] == "CONVEYOR-01"
            assert "telemetry" in msg
            assert "shap_explanation" in msg

        # Calibration GET & PUT
        cal_get = client.get("/api/calibration").json()
        assert cal_get["ina226_shunt_ohms"] > 0
        cal_put = client.put("/api/calibration", json={
            **cal_get,
            "ina226_shunt_ohms": 0.05,
            "ina226_max_expected_current_a": 4.0,
        })
        assert cal_put.status_code == 200
        assert cal_put.json()["status"] == "updated"

        # Telemetry history + CSV export
        hist = client.get("/api/telemetry/history?minutes=15&limit=50").json()
        assert hist["count"] >= 1
        csv_res = client.get("/api/telemetry/export.csv?minutes=15")
        assert csv_res.status_code == 200
        assert "commanded_rpm,actual_rpm" in csv_res.text

        # Restore default calibration
        client.put("/api/calibration", json=cal_get)

        # Direct HTTP telemetry ingest + MongoDB-to-website sync + zero reset
        r_ingest = client.post("/api/telemetry/ingest", json={
            "actual_rpm": 124.0,
            "commanded_rpm": 125.0,
            "motor_current": 1.15,
            "motor_voltage": 12.1,
            "temperature": 34.2,
            "vibration_rms": 0.16,
            "source_mode": "HARDWARE",
        })
        assert r_ingest.status_code == 200
        assert r_ingest.json()["telemetry"]["actual_rpm"] == 124.0

        # Simulate external document insert directly in MongoDB -> /api/state reflects it
        from backend.database.session import get_database
        get_database()["sensor_readings"].insert_one({
            "actual_rpm": 142.5,
            "motor_current": 1.35,
            "temperature": 36.8,
            "vibration_rms": 0.22,
        })
        synced_state = client.get("/api/state").json()
        assert synced_state["live"]["telemetry"]["actual_rpm"] == 142.5

        # Reset clears MongoDB readings and website live state back to empty/zero
        r_reset = client.post("/api/system/reset-all")
        assert r_reset.status_code == 200
        assert client.get("/api/state").json()["live"] == {}


def test_auth_login_verify_and_enforcement():
    orig_enforce = settings.auth_enforce_api
    try:
        with TestClient(app) as client:
            # Invalid credentials rejected
            r_bad = client.post("/api/auth/login", json={
                "username": settings.auth_username,
                "password": "wrong-password",
            })
            assert r_bad.status_code == 401

            # Valid credentials issue signed bearer token
            r_ok = client.post("/api/auth/login", json={
                "username": settings.auth_username,
                "password": settings.auth_password,
            })
            assert r_ok.status_code == 200
            token = r_ok.json()["token"]
            assert r_ok.json()["username"] == settings.auth_username

            # Verify valid & invalid tokens
            assert client.get("/api/auth/verify", headers={"Authorization": f"Bearer {token}"}).status_code == 200
            assert client.get("/api/auth/verify", headers={"Authorization": "Bearer invalid.token"}).status_code == 401

            # Optional API enforcement blocks unauthenticated /api/state, allows with Bearer token & /api/health
            settings.auth_enforce_api = True
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/state").status_code == 401
            assert client.get("/api/state", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    finally:
        settings.auth_enforce_api = orig_enforce
