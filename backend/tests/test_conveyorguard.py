import time
import json
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api.routes import runtime
from backend.config import settings
from backend.cybersecurity.ids_monitor import CyberSecurityMonitor
from backend.database.session import get_database, get_mongo_client, init_db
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
    from backend.database.session import close_db
    orig_db = settings.mongo_db_name
    orig_enforce = settings.auth_enforce_api
    settings.mongo_db_name = "conveyorguard_test"
    settings.auth_enforce_api = False
    init_db()
    if not (settings.trained_models_dir / "rf_model.joblib").exists():
        train_models(force_regenerate=False)
    with patch("backend.main.close_db"):
        yield
    close_db()
    get_mongo_client().drop_database("conveyorguard_test")
    close_db()
    settings.mongo_db_name = orig_db
    settings.auth_enforce_api = orig_enforce


def _normal_telemetry(**overrides):
    base = {
        "device_id": "CONVEYOR-01",
        "sequence": 100,
        "uptime_ms": 15000,
        "commanded_rpm": 100.0,
        "actual_rpm": 98.0,
        "temperature": 31.5,
        "vibration_rms": 0.12,
        "acceleration_x": 0.02,
        "acceleration_y": -0.01,
        "acceleration_z": 9.81,
        "pwm_duty": 55,
        "motor_status": "RUNNING",
        "sensor_health": {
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

    # Explicit arming required before START_MOTOR
    mc.update_observed_state(fault_latched=False, actual_rpm=0.0, motor_status="STOPPED", hardware_armed=False)
    res_disarmed = mc.validate_and_execute("START_MOTOR", {"target_rpm": 100})
    assert not res_disarmed["accepted"]
    assert "armed" in res_disarmed["detail"].lower()

    arm_res = mc.validate_and_execute("ARM_HARDWARE", {"armed": True})
    assert arm_res["accepted"]

    # Out-of-range RPM rejected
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

    # 1. DS18B20 85.0°C power-on reset error
    res_ds = mon.evaluate(_normal_telemetry(temperature=85.0))
    assert not res_ds["overall_healthy"]
    assert res_ds["primary_fault"]["sensor_type"] == "DS18B20"

    # 2. MPU6050 zero vector
    res_mpu = mon.evaluate(_normal_telemetry(acceleration_x=0.0, acceleration_y=0.0, acceleration_z=0.0))
    assert not res_mpu["overall_healthy"]
    assert res_mpu["primary_fault"]["sensor_type"] == "MPU6050"

    # 3. A3144 missing pulses while MPU6050 shows running vibration -> single sensor note must disclose limitation
    res_hall = mon.evaluate(_normal_telemetry(actual_rpm=0.0, vibration_rms=0.14))
    assert not res_hall["overall_healthy"]
    assert res_hall["primary_fault"]["sensor_type"] == "A3144"
    assert res_hall["primary_fault"]["conclusive_distinction"] is False


def test_mechanical_diagnostics_corroboration_rules():
    mech = MechanicalDiagnostics()
    limits = {"max_safe_temp_c": 65.0, "max_safe_vibration_rms": 1.8}

    # Motor overload: dropped RPM + elevated vibration
    d_overload = mech.evaluate(_normal_telemetry(actual_rpm=60.0, vibration_rms=0.72), limits)
    assert d_overload.fault_detected
    assert d_overload.fault_subtype == "Motor overload"
    assert len(d_overload.corroborating_signals) >= 2

    # Single-sensor critical temperature ONLY (RPM normal, vib normal) -> must NOT classify specific fault
    d_single = mech.evaluate(_normal_telemetry(actual_rpm=98.0, vibration_rms=0.1, temperature=68.0), limits)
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
        assert cal_get["max_safe_rpm"] > 0
        cal_put = client.put("/api/calibration", json={
            **cal_get,
            "max_safe_temp_c": 70.0,
            "max_safe_vibration_rms": 2.0,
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


# ==============================================================================
# Final Hardware Integration & Four-Scenario Regression Suite
# ==============================================================================

def _setup_mock_esp32(connected: bool = True, fault_latched_on_reset: bool = False):
    """Attach a deterministic mocked ESP32 serial link to runtime."""
    runtime.simulator.stop()
    runtime.hardware_demo._clear_state_to_idle()
    runtime.hardware_demo._seen_run_ids.clear()
    runtime.safety_engine.reset_runtime()
    sent_commands = []

    if connected:
        runtime.serial_manager._serial = MagicMock(is_open=True)
        runtime.serial_manager._port = "/dev/cu.usbserial-MOCK"
        runtime.serial_manager._last_rx_time = time.time()

        def fake_send(cmd: str, params=None, auth_token=None, timeout=1.5, wait_for_ack=True, **kwargs):
            cid = f"CMD-{uuid.uuid4().hex[:8].upper()}"
            sent_commands.append({"cmd": cmd, "params": dict(params or {})})
            if cmd == "ARM_HARDWARE":
                armed_val = bool((params or {}).get("armed", True))
                runtime.motor_controller.last_known_armed = armed_val
                return {"cmd_id": cid, "status": "OK", "detail": f"ARMED={armed_val}", "latency_ms": 2.0}
            if cmd == "RESET_FAULT":
                if fault_latched_on_reset:
                    return {"cmd_id": cid, "status": "REJECTED", "fault_latched": True, "detail": "GENUINE_FAULT_STILL_ACTIVE"}
                runtime.motor_controller.last_known_fault_latched = False
                return {"cmd_id": cid, "status": "OK", "fault_latched": False, "system_state": "READY", "detail": "FAULT_RESET_OK", "latency_ms": 2.0}
            if cmd == "START_DEMO":
                return {"cmd_id": cid, "status": "OK", "detail": f"DEMO_STARTED:{(params or {}).get('scenario')}", "latency_ms": 2.0}
            if cmd == "STOP_DEMO":
                return {"cmd_id": cid, "status": "OK", "detail": "DEMO_STOPPED_LATCHED", "latency_ms": 2.0}
            if cmd == "EMERGENCY_FAULT":
                runtime.motor_controller.last_known_fault_latched = True
                return {"cmd_id": cid, "status": "OK", "fault_latched": True, "detail": "EMERGENCY_LATCHED", "latency_ms": 1.0}
            return {"cmd_id": cid, "status": "OK", "detail": f"{cmd}_OK", "latency_ms": 2.0}

        runtime.serial_manager.send_command = fake_send
    else:
        runtime.serial_manager._serial = None
        runtime.serial_manager._port = None
        runtime.serial_manager._last_rx_time = 0.0
    return sent_commands


def _teardown_mock_esp32():
    runtime.serial_manager._serial = None
    runtime.serial_manager._port = None
    runtime.serial_manager._last_rx_time = 0.0
    runtime.serial_manager.send_command = SerialManager.send_command.__get__(runtime.serial_manager, SerialManager)
    runtime.hardware_demo._clear_state_to_idle()
    runtime.motor_controller.last_known_armed = False
    runtime.motor_controller.last_known_fault_latched = False
    runtime.motor_controller.last_known_operating_mode = "STANDALONE"
    runtime.motor_controller.last_known_standalone_enabled = False
    runtime.motor_controller.operating_mode_confirmed = False


def _hw_packet(**overrides):
    pkt = {
        "device_id": "CONVEYOR-01",
        "source_mode": "HARDWARE",
        "sequence": 1,
        "commanded_rpm": 100.0,
        "actual_rpm": 98.5,
        "temperature_1": 31.2,
        "temperature_2": 31.6,
        "temperature": 31.4,
        "temperature_difference": 0.4,
        "temperature_1_status": "HEALTHY",
        "temperature_2_status": "HEALTHY",
        "mpu_who_am_i": "0x70",
        "vibration_rms": 0.14,
        "acceleration_x": 0.02,
        "acceleration_y": -0.01,
        "acceleration_z": 9.81,
        "pwm_duty": 55,
        "motor_status": "RUNNING",
        "system_state": "NORMAL_RUNNING",
        "armed": True,
        "fault_latched": False,
        "genuine_fault_active": False,
        "sensor_health": {
            "MPU6500": "HEALTHY",
            "DS18B20_1": "HEALTHY",
            "DS18B20_2": "HEALTHY",
            "A3144": "HEALTHY",
        },
        "heartbeat_age_ms": 150,
    }
    pkt.update(overrides)
    return pkt


def test_hw_demo_normal_continuous_and_missing_ina226():
    sent = _setup_mock_esp32()
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            runtime.serial_manager._last_rx_time = time.time()
            # Missing current/voltage/power fields normalized cleanly to None (never 0)
            ing = client.post("/api/telemetry/ingest", json=_hw_packet(motor_status="STOPPED", actual_rpm=0.0, commanded_rpm=0.0, system_state="READY", armed=False)).json()
            assert ing["telemetry"]["motor_current"] is None
            assert ing["telemetry"]["motor_voltage"] is None
            assert ing["telemetry"]["motor_power"] is None
            assert ing["telemetry"]["mpu_who_am_i"] == "0x70"

            # Cannot start before arming
            unarmed = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "NORMAL",
                "subtype": "nominal_run",
                "params": {"commanded_rpm": 100.0},
            }).json()
            assert unarmed["accepted"] is False
            assert "not armed" in unarmed["detail"].lower()

            # Arm and start NORMAL continuous hardware demo
            arm = client.post("/api/hardware/arm", json={"armed": True}).json()
            assert arm["accepted"] is True
            start = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "NORMAL",
                "subtype": "nominal_run",
                "params": {"commanded_rpm": 105.0},
                "scenario_run_id": "RUN-NORM-01",
            }).json()
            assert start["accepted"] is True
            assert start["demo"]["demo_state"] == "NORMAL_CONTINUOUS"
            assert any(c["cmd"] == "START_DEMO" and c["params"]["scenario"] == "NORMAL" for c in sent)

            # Ingest running hardware frames -> no incident, stays NORMAL
            run_state = client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=105.0, actual_rpm=103.5)).json()
            assert run_state["operational_state"] == "NORMAL"
            assert run_state["active_incident"] is None
            assert run_state["telemetry"]["motor_current"] is None

            # Stop NORMAL returns cleanly to IDLE without requiring incident resolution
            stop = client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"}).json()
            assert stop["recovered"] is True
            assert stop["demo"]["demo_state"] == "IDLE"
    finally:
        _teardown_mock_esp32()


def test_hw_demo_mechanical_fault_4s_and_two_step_recovery_both_orders():
    sent = _setup_mock_esp32()
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            runtime.serial_manager._last_rx_time = time.time()
            client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED", system_state="READY"))
            client.post("/api/hardware/arm", json={"armed": True})

            # Order A: Resolve Incident FIRST, then Stop Simulation -> RESET_FAULT sent only after BOTH
            s1 = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "MECHANICAL_FAULT",
                "subtype": "motor_overload",
                "params": {"commanded_rpm": 110.0},
                "scenario_run_id": "RUN-MECH-01",
            }).json()
            assert s1["accepted"] is True
            assert any(c["cmd"] == "START_DEMO" and abs(c["params"]["target_rpm"] - 110.0) < 0.5 for c in sent)
            assert s1["demo"]["simulated_evidence"]["injected_parameters"]["demo_speed_reduction_factor"] == 0.65

            # Simulate ESP32 4-second local timer completing and latching fault
            t_mech = client.post("/api/telemetry/ingest", json=_hw_packet(
                commanded_rpm=0.0,
                actual_rpm=0.0,
                pwm_duty=0,
                motor_status="FAULT_LATCHED",
                system_state="FAULT_LATCHED",
                fault_latched=True,
                fault_reason="DEMO_TIMER_LATCH",
            )).json()
            assert t_mech["operational_state"] == "MECHANICAL_FAULT"
            assert t_mech["simulated_evidence"]["scenario"] == "MECHANICAL_FAULT"
            inc_id = t_mech["active_incident"]["incident_id"]

            # Concurrent second demo must be blocked while fault pending recovery
            dup_block = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "NORMAL",
                "params": {"commanded_rpm": 100.0},
            }).json()
            assert dup_block["accepted"] is False

            # Resolve incident first -> not yet recovered until Stop Simulation
            r_res = client.patch(f"/api/incidents/{inc_id}/resolve", json={"resolution_status": "RESOLVED", "resolution_notes": "Checked belt"}).json()
            assert r_res["hardware_demo_recovery"]["recovered"] is False
            assert not any(c["cmd"] == "RESET_FAULT" for c in sent)

            # Now Stop Simulation -> verifies hardware & sends RESET_FAULT & NEVER auto-starts motor
            r_stop = client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"}).json()
            assert r_stop["recovered"] is True
            assert any(c["cmd"] == "RESET_FAULT" for c in sent)
            assert not any(c["cmd"] == "START_MOTOR" for c in sent)

            # Order B: DS18B20 Sensor Fault 2 -> Stop Simulation FIRST, then Resolve Incident
            sent.clear()
            client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED", system_state="READY", fault_latched=False))
            client.post("/api/hardware/arm", json={"armed": True})
            s2 = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "SENSOR_FAULT",
                "subtype": "ds18b20_2_disconnected",
                "params": {"commanded_rpm": 100.0},
                "scenario_run_id": "RUN-SENS-01",
            }).json()
            assert s2["accepted"] is True

            # Genuine T1=31.2°C and T2=31.6°C stay untouched while DS18B20_2 simulated fault is labelled
            t_sens = client.post("/api/telemetry/ingest", json=_hw_packet(
                temperature_1=31.2,
                temperature_2=31.6,
                motor_status="FAULT_LATCHED",
                system_state="FAULT_LATCHED",
                fault_latched=True,
                fault_reason="DEMO_TIMER_LATCH",
                actual_rpm=0.0,
                commanded_rpm=0.0,
            )).json()
            assert t_sens["operational_state"] == "SENSOR_FAULT"
            assert t_sens["telemetry"]["temperature_1"] == 31.2
            assert t_sens["telemetry"]["temperature_2"] == 31.6
            assert t_sens["simulated_evidence"]["affected_sensor"] == "DS18B20_2"
            inc2_id = t_sens["active_incident"]["incident_id"]

            r_stop2 = client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"}).json()
            assert r_stop2["recovered"] is False
            assert not any(c["cmd"] == "RESET_FAULT" for c in sent)

            r_res2 = client.patch(f"/api/incidents/{inc2_id}/resolve", json={"resolution_status": "RESOLVED", "resolution_notes": "Probe checked"}).json()
            assert r_res2["hardware_demo_recovery"]["recovered"] is True
            assert any(c["cmd"] == "RESET_FAULT" for c in sent)

            # Verify JSON & PDF report generation preserves simulated_evidence separately
            rep_json = client.post(f"/api/reports/generate/{inc2_id}?fmt=JSON").json()
            rep_data = json.loads(Path(rep_json["file_path"]).read_text(encoding="utf-8"))
            assert rep_data["incident"]["scenario_run_id"] == "RUN-SENS-01"
            assert rep_data["simulated_evidence"]["affected_sensor"] == "DS18B20_2"
    finally:
        _teardown_mock_esp32()


def test_hw_demo_cyberattack_and_genuine_fault_override_and_edge_cases():
    sent = _setup_mock_esp32()
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            runtime.serial_manager._last_rx_time = time.time()
            client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED", system_state="READY"))
            client.post("/api/hardware/arm", json={"armed": True})

            # Duplicate scenario_run_id check setup + CYBERATTACK demo
            s_cyb = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "CYBERATTACK",
                "subtype": "unauthorized_command",
                "params": {"commanded_rpm": 100.0},
                "scenario_run_id": "RUN-CYB-01",
            }).json()
            assert s_cyb["accepted"] is True
            assert not any(c["cmd"] == "START_MOTOR" and c["params"].get("target_rpm", 0) > 180 for c in sent)

            t_cyb = client.post("/api/telemetry/ingest", json=_hw_packet(
                motor_status="FAULT_LATCHED",
                system_state="FAULT_LATCHED",
                fault_latched=True,
                fault_reason="DEMO_TIMER_LATCH",
                actual_rpm=0.0,
                commanded_rpm=0.0,
            )).json()
            assert t_cyb["operational_state"] == "CYBERATTACK"
            assert t_cyb["simulated_evidence"]["rejected_command"]["rejection_reason"]
            sec_events = client.get("/api/security/events").json()["items"]
            assert any(e["attack_type"] in ("UNAUTHORIZED_CONTROL_REQUEST", "UNAUTHORIZED_COMMAND_PROBE") for e in sec_events)

            # Complete two-step recovery
            client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"})
            client.patch(f"/api/incidents/{t_cyb['active_incident']['incident_id']}/resolve", json={"resolution_status": "RESOLVED", "resolution_notes": "IDS verified"})

            # Duplicate scenario_run_id rejected
            dup_run = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "NORMAL",
                "params": {"commanded_rpm": 100.0},
                "scenario_run_id": "RUN-CYB-01",
            }).json()
            assert dup_run["accepted"] is False

            # Genuine hardware fault during active demo aborts demo immediately & blocks recovery until cleared
            runtime.safety_engine.ids_monitor._cmd_timestamps.clear()
            client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED", system_state="READY", fault_latched=False))
            client.post("/api/hardware/arm", json={"armed": True})
            s_ov = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "MECHANICAL_FAULT",
                "subtype": "motor_overload",
                "params": {"commanded_rpm": 100.0},
                "scenario_run_id": "RUN-OV-01",
            }).json()
            assert s_ov["accepted"] is True, f"s_ov failed: {s_ov}"

            t_genuine = client.post("/api/telemetry/ingest", json=_hw_packet(
                temperature_1=85.0,  # Genuine DS18B20 #1 reset/fault!
                temperature_2=31.5,
                genuine_fault_active=True,
                fault_reason="GENUINE_OVERHEAT",
                fault_latched=False,
            )).json()
            assert t_genuine["genuine_fault_active"] is True
            assert t_genuine["operational_state"] == "SENSOR_FAULT"
            assert t_genuine["simulated_evidence"] is None
            assert any(c["cmd"] == "EMERGENCY_FAULT" for c in sent)
            assert runtime.hardware_demo.demo_state == "ABORTED_REAL_FAULT"

            # Verify backend restart state sync & individual DS18B20 mismatch warning
            mon = SensorHealthMonitor("CONVEYOR-01")
            mismatch = mon.evaluate(_hw_packet(temperature_1=30.0, temperature_2=41.0))
            assert not mismatch["overall_healthy"]
            assert mismatch["primary_fault"]["fault_subtype"] == "TEMPERATURE_MISMATCH"
            assert mismatch["primary_fault"]["conclusive_distinction"] is False

            # ESP32 reboot packet resets hardware demo cleanly
            runtime._handle_esp32_boot({"type": "boot", "system_state": "STOPPED", "armed": False, "fault_latched": False})
            assert runtime.hardware_demo.demo_state == "IDLE"

            # MongoDB unavailability fallback: SafetyEngine still executes protective stop & returns latest_state
            sent.clear()
            with patch("backend.diagnostics.safety_engine.db_session", side_effect=RuntimeError("MongoDB Atlas unreachable")):
                resilient = runtime.safety_engine.process_telemetry(
                    _hw_packet(temperature_1=85.0, genuine_fault_active=True, fault_latched=False),
                    source_mode="HARDWARE",
                )
            assert resilient["db_persisted"] is False
            assert resilient["operational_state"] == "SENSOR_FAULT"
            assert any(c["cmd"] == "EMERGENCY_FAULT" for c in sent)
    finally:
        _teardown_mock_esp32()


def test_recovery_rejected_on_disconnected_stale_hb_and_backend_restart_sync():
    sent = _setup_mock_esp32(connected=True)
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            runtime.serial_manager._last_rx_time = time.time()
            client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED", system_state="READY"))
            client.post("/api/hardware/arm", json={"armed": True})
            client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "SENSOR_FAULT",
                "subtype": "ds18b20_2_disconnected",
                "params": {"commanded_rpm": 100.0},
                "scenario_run_id": "RUN-REC-01",
            })
            t_s = client.post("/api/telemetry/ingest", json=_hw_packet(
                motor_status="FAULT_LATCHED",
                system_state="FAULT_LATCHED",
                fault_latched=True,
                fault_reason="DEMO_TIMER_LATCH",
                actual_rpm=0.0,
                commanded_rpm=0.0,
            )).json()
            inc_id = t_s["active_incident"]["incident_id"]

            # Simulate backend restart (clear in-memory safety cache) and verify /api/state restores active fault
            runtime.safety_engine._last_synced_doc_key = None
            runtime.safety_engine.latest_state = {}
            restored = client.get("/api/state").json()["live"]
            assert restored["operational_state"] == "SENSOR_FAULT"
            assert restored["active_incident"]["incident_id"] == inc_id

            # Make heartbeat stale -> completing both actions must reject RESET_FAULT
            runtime.serial_manager._last_rx_time = time.time() - 30.0
            client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"})
            blocked_rec = client.patch(f"/api/incidents/{inc_id}/resolve", json={"resolution_status": "RESOLVED", "resolution_notes": "Resolve while stale"}).json()
            assert blocked_rec["hardware_demo_recovery"]["recovered"] is False
            assert not any(c["cmd"] == "RESET_FAULT" for c in sent)
    finally:
        _teardown_mock_esp32()


def test_serial_hmac_vectors_expiry_boot_epoch_and_replay_across_restarts():
    # 1. Fixed known full-payload HMAC-SHA256 vector matching firmware/ConveyorGuard/comms_protocol.h exact layout
    expected_vec = "b1d995865816d0b364d4abd84ea6e53f2c85972dc1d03fdebf56db7bac6e63c0"
    actual_vec = SerialManager.compute_serial_hmac(
        cmd_id="CMD-VEC001",
        cmd="START_MOTOR",
        seq=7,
        device_id="CONVEYOR-01",
        ttl_ms=10000,
        boot_epoch=2,
        esp_deadline_ms=25000,
        params={"target_rpm": 100.0, "armed": True},
        secret="vector-test-hmac-secret",
    )
    assert actual_vec == expected_vec

    # Tampering any parameter must invalidate HMAC
    tampered_vec = SerialManager.compute_serial_hmac(
        cmd_id="CMD-VEC001",
        cmd="START_MOTOR",
        seq=7,
        device_id="CONVEYOR-01",
        ttl_ms=10000,
        boot_epoch=2,
        esp_deadline_ms=25000,
        params={"target_rpm": 180.0, "armed": True},
        secret="vector-test-hmac-secret",
    )
    assert tampered_vec != expected_vec

    # 2. SerialManager requires boot_epoch + uptime sync and signs full parameter payload
    sm = SerialManager()
    written_lines = []
    mock_ser = MagicMock(is_open=True)
    mock_ser.write.side_effect = lambda raw: written_lines.append(raw.decode("utf-8"))
    sm._serial = mock_ser

    # Before boot_epoch/uptime telemetry arrives, send_command refuses cleanly instead of omitting epoch/deadline
    unsynced = sm.send_command("START_MOTOR", params={"target_rpm": 100.0}, wait_for_ack=False)
    assert unsynced["status"] == "SYNCING"
    assert len(written_lines) == 0

    sm._esp32_boot_epoch = 4
    sm._last_esp_uptime_ms = 12000
    sm._last_esp_uptime_sync_ts = time.monotonic()

    sm.send_command("ARM_HARDWARE", params={"armed": True}, wait_for_ack=False)
    assert len(written_lines) == 1
    wire_pkt = json.loads(written_lines[0])
    assert wire_pkt["boot_epoch"] == 4
    assert wire_pkt["esp_deadline_ms"] >= 22000
    assert wire_pkt["hmac_signature"] == SerialManager.compute_serial_hmac(
        cmd_id=wire_pkt["cmd_id"],
        cmd=wire_pkt["cmd"],
        seq=wire_pkt["seq"],
        device_id=wire_pkt["device_id"],
        ttl_ms=wire_pkt["ttl_ms"],
        boot_epoch=wire_pkt["boot_epoch"],
        esp_deadline_ms=wire_pkt["esp_deadline_ms"],
        params={"armed": True},
    )

    # 3. Command expiry & duplicate cmd_id & restart replay protection in CyberSecurityMonitor
    ids = CyberSecurityMonitor()
    v_exp = ids.inspect_incoming_command({
        "cmd_id": "CMD-EXP-1",
        "cmd": "START_MOTOR",
        "auth_token": settings.operator_session_token,
        "session_id": "SESS-EXP",
        "seq": 1,
        "expires_at": time.time() - 5.0,
        "params": {"target_rpm": 100},
    })
    assert v_exp.detected and v_exp.attack_type == "REPLAY_ATTEMPT"

    v_ttl = ids.inspect_incoming_command({
        "cmd_id": "CMD-TTL-1",
        "cmd": "START_MOTOR",
        "auth_token": settings.operator_session_token,
        "session_id": "SESS-EXP",
        "seq": 2,
        "issued_at": time.time() - 20.0,
        "ttl_ms": 5000,
        "params": {"target_rpm": 100},
    })
    assert v_ttl.detected and v_ttl.attack_type == "REPLAY_ATTEMPT"

    v_ok = ids.inspect_incoming_command({
        "cmd_id": "CMD-DUP-1",
        "cmd": "START_MOTOR",
        "auth_token": settings.operator_session_token,
        "session_id": "SESS-DUP",
        "seq": 5,
        "params": {"target_rpm": 100},
    })
    assert not v_ok.detected
    v_dup = ids.inspect_incoming_command({
        "cmd_id": "CMD-DUP-1",
        "cmd": "START_MOTOR",
        "auth_token": settings.operator_session_token,
        "session_id": "SESS-DUP",
        "seq": 6,
        "params": {"target_rpm": 100},
    })
    assert v_dup.detected and v_dup.attack_type == "REPLAY_ATTEMPT"

    # Simulated backend restart hydrates watermark from MongoDB command_logs
    with TestClient(app) as client:
        db = get_database()
        db["command_logs"].delete_many({})
        db["command_logs"].insert_one({
            "cmd_id": "CMD-PERSISTED-42",
            "session_id": "UI-OPERATOR-01",
            "sequence": 42,
            "auth_verified": True,
            "timestamp": time.time(),
        })
        ids.reset()
        ids.hydrate_from_db(db)
        v_replayed = ids.inspect_incoming_command({
            "cmd_id": "CMD-NEW-10",
            "cmd": "START_MOTOR",
            "auth_token": settings.operator_session_token,
            "session_id": "UI-OPERATOR-01",
            "seq": 40,
            "params": {"target_rpm": 100},
        })
        assert v_replayed.detected and v_replayed.attack_type == "REPLAY_ATTEMPT"


def test_safety_hall_stop_distinction_and_remote_arm_block_and_speed_bounds():
    sent = _setup_mock_esp32(connected=True)
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")

            # 1. Zero RPM at cold boot WITHOUT established Hall pulses must NOT claim verified_physical_stop
            boot_stop = client.post("/api/telemetry/ingest", json=_hw_packet(
                commanded_rpm=0.0,
                actual_rpm=0.0,
                pwm_duty=0,
                motor_status="STOPPED",
                system_state="STOPPED",
                hall_pulse_count=0,
                hall_operation_established=False,
            )).json()
            sc = boot_stop["stop_confirmation"]
            assert sc["motor_output_disabled"] is True
            assert sc["zero_measured_rpm"] is True
            assert sc["hall_sensor_verified"] is False
            assert sc["verified_physical_stop"] is False

            # 2. Running motor establishes Hall operation; subsequent stop DOES verify physical stop
            client.post("/api/telemetry/ingest", json=_hw_packet(
                commanded_rpm=100.0,
                actual_rpm=98.0,
                pwm_duty=55,
                motor_status="RUNNING",
                system_state="NORMAL_RUNNING",
                hall_pulse_count=8,
                hall_operation_established=True,
            ))
            real_stop = client.post("/api/telemetry/ingest", json=_hw_packet(
                commanded_rpm=0.0,
                actual_rpm=0.0,
                pwm_duty=0,
                motor_status="STOPPED",
                system_state="READY",
                hall_pulse_count=8,
                hall_operation_established=True,
            )).json()
            assert real_stop["stop_confirmation"]["verified_physical_stop"] is True

            # 3. Remote unauthorized user cannot arm hardware or start HARDWARE_DEMO
            rem_arm = client.post(
                "/api/hardware/arm",
                json={"armed": True},
                headers={"x-forwarded-for": "203.0.113.99"},
            ).json()
            assert rem_arm["accepted"] is False
            assert rem_arm["blocked_by_ids"] is True

            empty_tok_arm = client.post(
                "/api/hardware/arm",
                json={"armed": True, "auth_token": ""},
            ).json()
            assert empty_tok_arm["accepted"] is False
            assert empty_tok_arm["blocked_by_ids"] is True

            rem_demo = client.post(
                "/api/simulation/start",
                json={"mode": "HARDWARE_DEMO", "scenario": "NORMAL", "arm_hardware": True},
                headers={"x-forwarded-for": "203.0.113.99"},
            ).json()
            assert rem_demo["accepted"] is False
            assert rem_demo["blocked_by_ids"] is True
            assert not any(c["cmd"] in ("ARM_HARDWARE", "START_DEMO") for c in sent)

            # 4. Configurable speed reduction bounds validated and applied cleanly
            cal_get = client.get("/api/calibration").json()
            bad_cal = client.put("/api/calibration", json={**cal_get, "demo_speed_reduction_factor": 0.10})
            assert bad_cal.status_code == 422

            good_cal = client.put("/api/calibration", json={**cal_get, "demo_speed_reduction_factor": 0.50})
            assert good_cal.status_code == 200

            runtime.safety_engine.ids_monitor._cmd_timestamps.clear()
            client.post("/api/hardware/arm", json={"armed": True})
            mech_demo = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "MECHANICAL_FAULT",
                "subtype": "motor_overload",
                "params": {"commanded_rpm": 120.0},
                "scenario_run_id": "RUN-SPD-01",
            }).json()
            assert mech_demo["accepted"] is True
            assert mech_demo["demo"]["simulated_evidence"]["injected_parameters"]["demo_speed_reduction_factor"] == 0.5
            assert mech_demo["demo"]["simulated_evidence"]["injected_parameters"]["bounded_demo_target_rpm"] == 60.0
    finally:
        _teardown_mock_esp32()


def test_recovery_rejected_on_disconnected_genuine_sensor_fault_and_rejected_reset_ack():
    # Case 1: Negative RESET_FAULT ACK from ESP32 keeps fault latched
    sent = _setup_mock_esp32(connected=True, fault_latched_on_reset=True)
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            client.post("/api/telemetry/ingest", json=_hw_packet(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED", system_state="READY", hall_pulse_count=5, hall_operation_established=True))
            client.post("/api/hardware/arm", json={"armed": True})
            client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "CYBERATTACK",
                "subtype": "unauthorized_command",
                "params": {"commanded_rpm": 100.0},
                "scenario_run_id": "RUN-RST-NEG",
            })
            t_c = client.post("/api/telemetry/ingest", json=_hw_packet(
                motor_status="FAULT_LATCHED",
                system_state="FAULT_LATCHED",
                fault_latched=True,
                fault_reason="DEMO_TIMER_LATCH",
                actual_rpm=0.0,
                commanded_rpm=0.0,
            )).json()
            inc_id = t_c["active_incident"]["incident_id"]
            runtime.serial_manager._last_rx_time = time.time()
            client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"})
            rec_rej = client.patch(f"/api/incidents/{inc_id}/resolve", json={"resolution_status": "RESOLVED", "resolution_notes": "Attempt"}).json()
            assert rec_rej["hardware_demo_recovery"]["recovered"] is False
            assert "rejected" in rec_rej["hardware_demo_recovery"]["detail"].lower()
            assert any(c["cmd"] == "RESET_FAULT" for c in sent)
            assert not any(c["cmd"] == "START_MOTOR" for c in sent)

            # Case 2: ESP32 disconnected blocks recovery completion
            runtime.serial_manager._serial = None
            rec_disc = client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"}).json()
            assert rec_disc["recovered"] is False

            # Case 3: Genuine physical DS18B20 fault active blocks RESET_FAULT dispatch completely
            runtime.serial_manager._serial = MagicMock(is_open=True)
            runtime.serial_manager._last_rx_time = time.time()
            sent.clear()
            client.post("/api/telemetry/ingest", json=_hw_packet(temperature_1=85.0, genuine_fault_active=True, fault_latched=True))
            rec_gen = client.post("/api/simulation/stop", json={"mode": "HARDWARE_DEMO"}).json()
            assert rec_gen["recovered"] is False
            assert not any(c["cmd"] == "RESET_FAULT" for c in sent)
    finally:
        _teardown_mock_esp32()


def test_motor_startup_diagnostics_pwm_calibration_and_individual_overtemp():
    _setup_mock_esp32(connected=True)
    try:
        # 1. Individual DS18B20 probe overheat must trigger protection even if 2nd probe keeps avg below limit
        mech = MechanicalDiagnostics()
        limits = {"max_safe_temp_c": 65.0, "max_safe_vibration_rms": 1.8}
        diag_ind = mech.evaluate(
            _hw_packet(temperature_1=68.5, temperature_2=28.0, temperature=48.25, vibration_rms=0.12),
            limits,
        )
        assert diag_ind.fault_detected is True
        assert diag_ind.requires_shutdown is True

        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            # 2. Motor startup diagnostics fields exposed in live state & telemetry ingest
            diag_state = client.post("/api/telemetry/ingest", json=_hw_packet(
                commanded_rpm=100.0,
                actual_rpm=98.0,
                pwm_duty=62,
                calculated_pwm_duty=62,
                applied_pwm_duty=62,
                pwm_initialized=True,
                r_en_state=True,
                l_en_state=True,
                motor_start_requested=True,
                motor_start_accepted=True,
                motor_shutdown_reason="NONE",
                last_ack_cmd_id="CMD-START-1",
                last_ack_status="OK",
                last_ack_detail="MOTOR_STARTED",
                hall_pulse_count=12,
                hall_operation_established=True,
            )).json()
            msd = diag_state["motor_startup_diagnostics"]
            assert msd["pwm_initialized"] is True
            assert msd["calculated_pwm_duty"] == 62
            assert msd["applied_pwm_duty"] == 62
            assert msd["r_en_state"] is True
            assert msd["l_en_state"] is True
            assert msd["motor_start_requested"] is True
            assert msd["motor_start_accepted"] is True
            assert msd["hall_pulse_count"] == 12
            assert msd["last_ack_detail"] == "MOTOR_STARTED"

            # 3. Invalid PWM calibration bounds rejected (HTTP 422), valid calibration accepted & synced
            cal = client.get("/api/calibration").json()
            assert client.put("/api/calibration", json={**cal, "min_start_duty_pct": 10}).status_code == 422
            assert client.put("/api/calibration", json={**cal, "min_running_duty_pct": 70, "max_running_duty_pct": 50}).status_code == 422
            ok_cal = client.put("/api/calibration", json={
                **cal,
                "min_start_duty_pct": 65,
                "kickstart_duration_ms": 300,
                "min_running_duty_pct": 45,
                "max_running_duty_pct": 90,
            })
            assert ok_cal.status_code == 200
            # Restore defaults cleanly
            client.put("/api/calibration", json=cal)
    finally:
        _teardown_mock_esp32()


def test_standalone_operating_mode_protections_and_mode_switching():
    sent = _setup_mock_esp32(connected=True)
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")

            # 1. Default ESP32 boot/telemetry in STANDALONE mode works WITHOUT website ARM_HARDWARE / HEARTBEAT,
            #    and large heartbeat_age_ms must NOT trigger false COMM_FAILURE in STANDALONE mode.
            standalone_run = client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="STANDALONE",
                standalone_enabled=True,
                standalone_target_rpm=120.0,
                armed=False,
                commanded_rpm=120.0,
                actual_rpm=118.4,
                pwm_duty=74,
                calculated_pwm_duty=74,
                applied_pwm_duty=74,
                r_en_state=True,
                l_en_state=True,
                motor_status="RUNNING",
                system_state="NORMAL_RUNNING",
                heartbeat_age_ms=25000,
                hall_pulse_count=15,
                hall_operation_established=True,
            )).json()
            assert standalone_run["operating_mode"] == "STANDALONE"
            assert standalone_run["standalone_enabled"] is True
            assert standalone_run["operational_state"] == "NORMAL"
            assert standalone_run["security_verdict"]["detected"] is False
            assert standalone_run["indicators"]["green_run"] is True
            assert standalone_run["indicators"]["buzzer"] is False

            # 2. Remote ARM_HARDWARE and HARDWARE_DEMO are rejected while ESP32 is in STANDALONE mode,
            #    while explicit START_MOTOR in STANDALONE succeeds cleanly without ARM_HARDWARE/HEARTBEAT
            arm_blocked = client.post("/api/hardware/arm", json={"armed": True}).json()
            assert arm_blocked["accepted"] is False
            assert "standalone" in arm_blocked["detail"].lower()

            demo_blocked = client.post("/api/simulation/start", json={
                "mode": "HARDWARE_DEMO",
                "scenario": "MECHANICAL_FAULT",
                "arm_hardware": True,
            }).json()
            assert demo_blocked["accepted"] is False
            assert "standalone" in demo_blocked["detail"].lower()

            start_ok = client.post("/api/control/command", json={
                "cmd": "START_MOTOR",
                "target_rpm": 110.0,
                "mode": "HARDWARE",
            }).json()
            assert start_ok["status"] == "OK"
            assert any(c["cmd"] == "START_MOTOR" for c in sent)

            # 3. Genuine overtemperature in STANDALONE mode still triggers protective EMERGENCY_FAULT & buzzer
            sent.clear()
            standalone_fault = client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="STANDALONE",
                standalone_enabled=True,
                armed=False,
                temperature_1=71.0,
                temperature_2=69.5,
                temperature=70.25,
                temperature_difference=1.5,
                vibration_rms=0.14,
                commanded_rpm=120.0,
                actual_rpm=116.0,
                motor_status="RUNNING",
                system_state="NORMAL_RUNNING",
                heartbeat_age_ms=25500,
                genuine_fault_active=False,
                fault_latched=False,
            )).json()
            assert standalone_fault["operational_state"] == "MECHANICAL_FAULT"
            assert standalone_fault["genuine_fault_active"] is True
            assert standalone_fault["indicators"]["red_stop"] is True
            assert standalone_fault["indicators"]["buzzer"] is True
            assert any(c["cmd"] == "EMERGENCY_FAULT" for c in sent)

            # Clear fault latch on mock ESP32 for mode switch verification
            runtime.motor_controller.last_known_fault_latched = False
            client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="STANDALONE",
                standalone_enabled=False,
                armed=False,
                commanded_rpm=0.0,
                actual_rpm=0.0,
                pwm_duty=0,
                motor_status="STOPPED",
                system_state="STOPPED",
                fault_latched=False,
                genuine_fault_active=False,
                heartbeat_age_ms=26000,
            ))

            # 4. Unauthorized remote SET_OPERATING_MODE must be blocked by IDS
            rem_mode = client.post(
                "/api/hardware/mode",
                json={"operating_mode": "WEBSITE_CONTROLLED"},
                headers={"x-forwarded-for": "203.0.113.55"},
            ).json()
            assert rem_mode["accepted"] is False
            assert rem_mode["blocked_by_ids"] is True

            # 5. Authorized switch to WEBSITE_CONTROLLED dispatches SET_OPERATING_MODE and enforces HEARTBEAT + ARM_HARDWARE
            sent.clear()
            ok_mode = client.post("/api/hardware/mode", json={"operating_mode": "WEBSITE_CONTROLLED"}).json()
            assert ok_mode["accepted"] is True
            assert ok_mode["operating_mode"] == "WEBSITE_CONTROLLED"
            assert any(c["cmd"] == "SET_OPERATING_MODE" and c["params"]["operating_mode"] == "WEBSITE_CONTROLLED" for c in sent)

            # Missing heartbeat in WEBSITE_CONTROLLED mode IS caught as COMM_FAILURE
            hb_lost = client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="WEBSITE_CONTROLLED",
                heartbeat_age_ms=9500,
                motor_status="STOPPED",
                actual_rpm=0.0,
                commanded_rpm=0.0,
                pwm_duty=0,
            )).json()
            assert hb_lost["operational_state"] == "COMM_FAILURE"
            assert hb_lost["security_verdict"]["classification"] == "COMM_FAILURE"

            # Verify standalone_target_rpm calibration roundtrip
            cal = client.get("/api/calibration").json()
            upd = client.put("/api/calibration", json={**cal, "standalone_target_rpm": 135.0}).json()
            assert upd["status"] == "updated"
            assert any(c["cmd"] == "SET_CALIBRATION" and c["params"].get("standalone_target_rpm") == 135.0 for c in sent)
            client.put("/api/calibration", json=cal)
    finally:
        _teardown_mock_esp32()


def test_mpu6500_register_mismatch_reset_and_idle_distinction():
    """Verify MPU6500 0x1C readback validation, unexpected reset handling,
    gravity range mismatch detection (e.g. 9.26 -> 18.58 m/s^2), and
    stationary idle disturbance vs operational vibration distinction.
    """
    mon = SensorHealthMonitor()

    # 1. Valid ±4g configuration (0x1C = 0x08) with tilted gravity magnitude ~9.26 m/s^2 is healthy
    ok = mon.evaluate(_hw_packet(
        motor_status="STOPPED",
        commanded_rpm=0.0,
        actual_rpm=0.0,
        acceleration_x=-3.22,
        acceleration_y=1.51,
        acceleration_z=-8.56,
        accel_magnitude=9.28,
        raw_accel_x=-2689,
        raw_accel_y=1261,
        raw_accel_z=-7150,
        vibration_rms=0.04,
        mpu_accel_range_g=4,
        mpu_accel_config_reg="0x08",
        mpu_pwr_mgmt_1_reg="0x01",
        mpu_config_valid=True,
        mpu_reset_detected=False,
        mpu_cal_status="CALIBRATED",
        mpu_gravity_baseline=9.28,
        vibration_status="NORMAL_IDLE",
    ))
    assert ok["overall_healthy"] is True

    # 2. ACCEL_CONFIG 0x1C mismatch (reset to 0x00 / ±2g) -> conclusive FAULT
    bad_cfg = mon.evaluate(_hw_packet(
        motor_status="STOPPED",
        mpu_accel_range_g=2,
        mpu_accel_config_reg="0x00",
        mpu_config_valid=False,
    ))
    assert bad_cfg["overall_healthy"] is False
    assert bad_cfg["primary_fault"]["status"] == "FAULT"
    assert bad_cfg["primary_fault"]["fault_subtype"] == "ACCEL_CONFIG_MISMATCH"

    # 3. Unexpected MPU6500 reset detected -> conclusive FAULT
    rst = mon.evaluate(_hw_packet(
        motor_status="RUNNING",
        mpu_accel_range_g=4,
        mpu_accel_config_reg="0x08",
        mpu_config_valid=True,
        mpu_reset_detected=True,
        mpu_reset_count=1,
    ))
    assert rst["overall_healthy"] is False
    assert rst["primary_fault"]["fault_subtype"] == "UNEXPECTED_SENSOR_RESET"

    # 4. Scaled gravity anomaly while stationary (18.58 m/s^2 without register flag) -> SCALE_OR_RANGE_MISMATCH
    doubled = mon.evaluate(_hw_packet(
        motor_status="STOPPED",
        acceleration_x=-6.41,
        acceleration_y=3.11,
        acceleration_z=-17.16,
        accel_magnitude=18.58,
        vibration_rms=0.22,
        mpu_accel_range_g=4,
        mpu_accel_config_reg="0x08",
        mpu_config_valid=True,
        mpu_reset_detected=False,
        mpu_cal_status="CALIBRATED",
    ))
    assert doubled["overall_healthy"] is False
    assert doubled["primary_fault"]["fault_subtype"] == "SCALE_OR_RANGE_MISMATCH"

    # 5. Stationary idle handling disturbance (<= 1.80 m/s^2) is distinguished from sensor/running fault,
    #    while unsafe idle vibration (> 1.80) flags UNSAFE_IDLE_VIBRATION.
    idle_bump = mon.evaluate(_hw_packet(
        motor_status="STOPPED",
        commanded_rpm=0.0,
        actual_rpm=0.0,
        vibration_rms=0.85,
        accel_magnitude=9.40,
        mpu_accel_range_g=4,
        mpu_accel_config_reg="0x08",
        mpu_config_valid=True,
        mpu_reset_detected=False,
        mpu_cal_status="CALIBRATED",
        vibration_status="IDLE_DISTURBANCE",
    ))
    assert idle_bump["overall_healthy"] is True

    unsafe_idle = mon.evaluate(_hw_packet(
        motor_status="STOPPED",
        commanded_rpm=0.0,
        actual_rpm=0.0,
        vibration_rms=2.25,
        accel_magnitude=10.10,
        mpu_accel_range_g=4,
        mpu_accel_config_reg="0x08",
        mpu_config_valid=True,
        mpu_reset_detected=False,
        mpu_cal_status="CALIBRATED",
        vibration_status="UNSAFE_IDLE_VIBRATION",
    ))
    assert unsafe_idle["overall_healthy"] is False
    assert unsafe_idle["primary_fault"]["fault_subtype"] == "UNSAFE_IDLE_VIBRATION"


def test_offline_incident_recording_sync_ack_dedup_reports_and_xai():
    """Verify end-to-end offline ESP32 incident sync:
    - Offline fault recorded while STOPPED/RUNNING and persisted across restarts (prior boot_epoch).
    - AI/XAI + MongoDB persistence without fabricating unavailable sensors or fake RTC timestamps.
    - Deduplication across duplicate sync retries and signed ACK_OFFLINE_INCIDENT dispatch.
    - Distinction between Mechanical Fault, Sensor Config Fault, Sensor Hardware Fault.
    - Downloadable PDF/HTML/JSON/CSV report generation for synced offline incidents.
    """
    sent = _setup_mock_esp32(connected=True)
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")

            # 1. Offline running mechanical overtemperature in STANDALONE mode (prior boot_epoch=4 before restart)
            offline_mech = {
                "type": "offline_incident",
                "device_id": settings.device_id,
                "offline_incident_id": f"{settings.device_id}:OFF-4-1",
                "boot_epoch": 4,
                "uptime_ms": 18420,
                "fault_reason": "GENUINE_OVERTEMPERATURE_DS18B20_1",
                "fault_class": "MECHANICAL_FAULT",
                "operating_mode": "STANDALONE",
                "system_state": "FAULT_LATCHED",
                "motor_status": "STOPPED",
                "motor_was_running": True,
                "protective_action": "MOTOR_STOP_LATCHED_BUZZER_ON",
                "thresholds": {
                    "max_temp_c": 65.0,
                    "max_vibration_rms": 1.80,
                    "max_rpm": 180.0,
                    "min_rpm": 20.0,
                },
                "readings": {
                    "commanded_rpm": 120.0,
                    "actual_rpm": 0.0,
                    "pwm_duty": 0,
                    "temperature": 68.5,
                    "temperature_1": 69.2,
                    "temperature_2": 67.8,
                    "temperature_difference": 1.4,
                    "temperature_1_status": "HEALTHY",
                    "temperature_2_status": "HEALTHY",
                    "vibration_rms": 0.21,
                    "vibration_status": "OPERATIONAL_NORMAL",
                    "acceleration_x": -0.2,
                    "acceleration_y": 0.1,
                    "acceleration_z": 9.79,
                    "accel_magnitude": 9.80,
                    "raw_accel_x": -167,
                    "raw_accel_y": 84,
                    "raw_accel_z": 8175,
                    "mpu_who_am_i": "0x70",
                    "mpu_accel_range_g": 4,
                    "mpu_accel_config_reg": "0x08",
                    "mpu_pwr_mgmt_1_reg": "0x01",
                    "mpu_config_valid": True,
                    "mpu_reset_detected": False,
                    "mpu_reset_count": 0,
                    "mpu_cal_status": "CALIBRATED",
                    "mpu_gravity_baseline": 9.80,
                    "hall_pulse_count": 32,
                    "sensor_health": {"MPU6500": "HEALTHY", "DS18B20_1": "HEALTHY", "DS18B20_2": "HEALTHY", "A3144": "HEALTHY"},
                },
                "_esp_boot_epoch": 5,
                "_esp_uptime_ms": 2100,
            }
            res1 = client.post("/api/incidents/sync-offline", json=offline_mech)
            assert res1.status_code == 200
            d1 = res1.json()
            assert d1["status"] == "synced"
            assert d1["created"] is True
            assert d1["category"] == "Mechanical Fault"
            assert d1["timestamp_source"] == "SYNC_TIME_ONLY_ESP32_RESTARTED_NO_RTC"
            assert "ai_prediction" in d1 and "predicted_label" in d1["ai_prediction"]
            assert "shap_explanation" in d1 and len(d1["shap_explanation"]["top_features"]) > 0
            assert any(
                c["cmd"] == "ACK_OFFLINE_INCIDENT"
                and c["params"].get("offline_incident_id") == offline_mech["offline_incident_id"]
                for c in sent
            )

            # 2. Duplicate retry with identical offline_incident_id MUST NOT create duplicate incident
            sent.clear()
            res_dup = client.post("/api/incidents/sync-offline", json=offline_mech)
            assert res_dup.status_code == 200
            d_dup = res_dup.json()
            assert d_dup["status"] == "duplicate_acknowledged"
            assert d_dup["created"] is False
            assert d_dup["incident_id"] == d1["incident_id"]
            assert any(c["cmd"] == "ACK_OFFLINE_INCIDENT" for c in sent)

            # 3. Offline SENSOR_CONFIG_FAULT recorded while motor was STOPPED (same boot_epoch=5)
            offline_cfg = {
                "type": "offline_incident",
                "device_id": settings.device_id,
                "offline_incident_id": f"{settings.device_id}:OFF-5-2",
                "boot_epoch": 5,
                "uptime_ms": 3400,
                "fault_reason": "MPU6500_CONFIG_MISMATCH_INHIBITED",
                "fault_class": "SENSOR_CONFIG_FAULT",
                "operating_mode": "STANDALONE",
                "system_state": "STOPPED",
                "motor_status": "STOPPED",
                "motor_was_running": False,
                "protective_action": "STARTUP_INHIBITED_REINIT_MPU6500",
                "thresholds": {"max_temp_c": 65.0, "max_vibration_rms": 1.80, "max_rpm": 180.0, "min_rpm": 20.0},
                "readings": {
                    "commanded_rpm": 0.0,
                    "actual_rpm": 0.0,
                    "pwm_duty": 0,
                    "temperature": 28.4,
                    "temperature_1": 28.5,
                    "temperature_2": 28.3,
                    "temperature_difference": 0.2,
                    "temperature_1_status": "HEALTHY",
                    "temperature_2_status": "HEALTHY",
                    "vibration_rms": 0.05,
                    "vibration_status": "CALIBRATING",
                    "acceleration_x": -6.4,
                    "acceleration_y": 3.1,
                    "acceleration_z": -17.2,
                    "accel_magnitude": 18.61,
                    "mpu_accel_range_g": 2,
                    "mpu_accel_config_reg": "0x00",
                    "mpu_config_valid": False,
                    "mpu_reset_detected": True,
                    "mpu_reset_count": 1,
                    "mpu_cal_status": "CALIBRATING",
                    "sensor_health": {"MPU6500": "INIT_FAILED", "DS18B20_1": "HEALTHY", "DS18B20_2": "HEALTHY", "A3144": "HEALTHY"},
                },
                "_esp_boot_epoch": 5,
                "_esp_uptime_ms": 5400,
            }
            res2 = client.post("/api/incidents/sync-offline", json=offline_cfg)
            assert res2.status_code == 200
            d2 = res2.json()
            assert d2["status"] == "synced"
            assert d2["category"] == "Sensor Fault"
            assert "0x1C" in client.get(f"/api/incidents/{d2['incident_id']}").json()["affected_component"]
            assert d2["timestamp_source"] == "ESTIMATED_FROM_ESP32_UPTIME_OFFSET"

            # 4. Offline DS18B20_2 disconnect while motor STOPPED (temperature_2=None preserved without fabrication)
            offline_ds = {
                "type": "offline_incident",
                "device_id": settings.device_id,
                "offline_incident_id": f"{settings.device_id}:OFF-5-3",
                "boot_epoch": 5,
                "uptime_ms": 6200,
                "fault_reason": "GENUINE_SENSOR_FAILURE_DS18B20_2",
                "fault_class": "SENSOR_FAULT",
                "operating_mode": "STANDALONE",
                "system_state": "STOPPED",
                "motor_status": "STOPPED",
                "motor_was_running": False,
                "protective_action": "STARTUP_INHIBITED_SAFE_STOP",
                "thresholds": {"max_temp_c": 65.0, "max_vibration_rms": 1.80, "max_rpm": 180.0, "min_rpm": 20.0},
                "readings": {
                    "commanded_rpm": 0.0,
                    "actual_rpm": 0.0,
                    "pwm_duty": 0,
                    "temperature": 28.5,
                    "temperature_1": 28.5,
                    "temperature_2": None,
                    "temperature_difference": None,
                    "temperature_1_status": "HEALTHY",
                    "temperature_2_status": "DISCONNECTED",
                    "vibration_rms": 0.04,
                    "acceleration_x": 0.0,
                    "acceleration_y": 0.0,
                    "acceleration_z": 9.81,
                    "mpu_config_valid": True,
                    "sensor_health": {"MPU6500": "HEALTHY", "DS18B20_1": "HEALTHY", "DS18B20_2": "DISCONNECTED", "A3144": "HEALTHY"},
                },
            }
            res3 = client.post("/api/incidents/sync-offline", json=offline_ds)
            assert res3.status_code == 200
            d3 = res3.json()
            assert d3["category"] == "Sensor Fault"
            inc3 = client.get(f"/api/incidents/{d3['incident_id']}").json()
            assert inc3["offline_recorded"] is True
            assert inc3["readings_during"]["temperature_2"] is None

            # Verify exact incident count (no duplicates) & offline metadata in list API
            listed = client.get("/api/incidents").json()
            assert listed["total"] == 3
            assert all(item["offline_recorded"] is True for item in listed["items"])

            # Verify downloadable PDF, HTML, JSON & CSV reports work for synced offline incident
            for fmt in ("PDF", "HTML", "JSON", "CSV"):
                rep = client.post(f"/api/reports/generate/{d1['incident_id']}?fmt={fmt}")
                assert rep.status_code == 200
                dl = client.get(f"/api/reports/download/{rep.json()['report_id']}")
                assert dl.status_code == 200
                if fmt == "JSON":
                    rep_json = dl.json()
                    assert rep_json["deterministic_evidence"]["offline_incident_id"] == offline_mech["offline_incident_id"]
                    assert rep_json["deterministic_evidence"]["offline_recorded"] is True
                    assert rep_json["ai_prediction"]["predicted_label"] == d1["ai_prediction"]["predicted_label"]
                    assert len(rep_json["shap_explanation"]["top_features"]) > 0

            # Verify direct serial-callback path handles offline packet + ACK cleanly
            sent.clear()
            serial_packet = {**offline_mech, "offline_incident_id": f"{settings.device_id}:OFF-5-99", "boot_epoch": 5, "uptime_ms": 7100, "_esp_boot_epoch": 5, "_esp_uptime_ms": 7500}
            runtime._handle_offline_incident(serial_packet)
            assert client.get("/api/incidents").json()["total"] == 4
            assert any(
                c["cmd"] == "ACK_OFFLINE_INCIDENT"
                and c["params"].get("offline_incident_id") == serial_packet["offline_incident_id"]
                for c in sent
            )
    finally:
        _teardown_mock_esp32()


def test_output_diagnostic_and_hall_vs_stall_distinction():
    sent = _setup_mock_esp32(connected=True)
    try:
        with TestClient(app) as client:
            client.post("/api/system/reset-all")
            client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="STANDALONE",
                standalone_enabled=False,
                armed=False,
                commanded_rpm=0.0,
                actual_rpm=0.0,
                pwm_duty=0,
                motor_status="STOPPED",
                system_state="STOPPED",
                drive_output_mode="STOPPED",
                ledc_actual_freq_hz=1000,
                hall_pin_state=False,
            ))

            # 1. Bounded DIGITAL_FULL diagnostic allowed in STANDALONE; out-of-range duration rejected
            bad_dur = client.post("/api/hardware/output-diagnostic", json={"mode": "DIGITAL_FULL", "duration_ms": 5000})
            assert bad_dur.status_code == 422

            diag_digital = client.post("/api/hardware/output-diagnostic", json={"mode": "DIGITAL_FULL", "duration_ms": 2500}).json()
            assert diag_digital["status"] == "OK"
            assert any(
                c["cmd"] == "START_OUTPUT_DIAGNOSTIC"
                and c["params"].get("mode") == "DIGITAL_FULL"
                and c["params"].get("duration_ms") == 2500
                for c in sent
            )

            # 2. Switch to WEBSITE_CONTROLLED -> disarmed diagnostic rejected
            sent.clear()
            client.post("/api/hardware/mode", json={"operating_mode": "WEBSITE_CONTROLLED"})
            client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="WEBSITE_CONTROLLED",
                armed=False,
                motor_status="STOPPED",
                system_state="STOPPED",
            ))
            diag_disarmed = client.post("/api/hardware/output-diagnostic", json={"mode": "PWM", "duration_ms": 2000}).json()
            assert diag_disarmed["accepted"] is False
            assert "arm" in diag_disarmed["detail"].lower()

            # Arm and run PWM diagnostic
            client.post("/api/hardware/arm", json={"armed": True})
            diag_pwm = client.post("/api/hardware/output-diagnostic", json={"mode": "PWM", "duration_ms": 2000}).json()
            assert diag_pwm["status"] == "OK"

            # 3. Diagnostic serial packets populate live latest_state motor_startup_diagnostics
            runtime._handle_diagnostic_event({
                "type": "startup_diagnostic",
                "phase": "START",
                "trigger": "OUTPUT_DIAGNOSTIC",
                "drive_output_mode": "PWM",
                "pwm_freq_hz": 1000,
                "applied_pwm_pct": 85,
            })
            runtime._handle_diagnostic_event({
                "type": "diagnostic_report",
                "mode": "PWM",
                "reason": "OUTPUT_DIAGNOSTIC_COMPLETE",
                "hall_delta": 0,
                "max_rpm": 0.0,
                "peak_vib_rms": 0.22,
                "conclusion": "VIBRATION_ACTIVE_HALL_PULSES_ZERO",
            })
            state_now = client.get("/api/state").json()["live"]
            assert state_now["motor_startup_diagnostics"]["last_startup_diagnostic"]["pwm_freq_hz"] == 1000
            assert state_now["motor_startup_diagnostics"]["last_output_diagnostic"]["conclusion"] == "VIBRATION_ACTIVE_HALL_PULSES_ZERO"

            # 4. ZERO_HALL_FEEDBACK_OR_NON_ROTATION and HALL_FEEDBACK_MISSING_MOTOR_ACTIVE
            #    must NOT be mislabeled as Mechanical Fault (confirmed stall)
            zero_hall_state = client.post("/api/telemetry/ingest", json=_hw_packet(
                operating_mode="STANDALONE",
                motor_status="FAULT_LATCHED",
                system_state="FAULT_LATCHED",
                genuine_fault_active=True,
                fault_latched=True,
                fault_reason="ZERO_HALL_FEEDBACK_OR_NON_ROTATION",
                hall_pulse_count=0,
                vibration_rms=0.04,
            )).json()
            assert zero_hall_state["operational_state"] == "SENSOR_FAULT"
            assert zero_hall_state["active_incident"]["category"] == "Sensor / Drive Unconfirmed"

            off_missing_hall = client.post("/api/incidents/sync-offline", json={
                "type": "offline_incident",
                "device_id": settings.device_id,
                "offline_incident_id": f"{settings.device_id}:OFF-10-1",
                "fault_reason": "HALL_FEEDBACK_MISSING_MOTOR_ACTIVE",
                "fault_class": "SENSOR_FAULT",
                "operating_mode": "STANDALONE",
                "system_state": "FAULT_LATCHED",
                "motor_status": "STOPPED",
                "motor_was_running": True,
                "boot_epoch": 10,
                "uptime_ms": 9500,
                "readings": {
                    "commanded_rpm": 120.0,
                    "actual_rpm": 0.0,
                    "pwm_duty": 74,
                    "vibration_rms": 0.35,
                    "temperature_1": 31.2,
                    "temperature_2": 30.8,
                    "hall_pulse_count": 0,
                },
            }).json()
            assert off_missing_hall["status"] == "synced"
            assert off_missing_hall["category"] == "Sensor Fault"
    finally:
        _teardown_mock_esp32()


def test_serial_to_render_bridge_parsers_and_ingest():
    from scripts.serial_to_render_bridge import AsciiTableParser, build_signed_esp32_command, normalize_json_telemetry

    signed_line = build_signed_esp32_command(
        cmd="START_MOTOR",
        seq=3,
        boot_epoch=9,
        est_uptime_ms=15000,
        device_id=settings.device_id,
        auth_token="tok-123",
        hmac_secret="sec-456",
        params={"target_rpm": 120.0},
    )
    signed_obj = json.loads(signed_line)
    assert signed_obj["cmd"] == "START_MOTOR"
    assert len(signed_obj["hmac_signature"]) == 64

    parser = AsciiTableParser(device_id=settings.device_id)
    table_lines = [
        "| Parameter            | Value       | Unit      |",
        "| Motor Status         | RUN         | -         |",
        "| Motor PWM            | 180         | 0-255     |",
        "| Motor RPM            | 132.5       | RPM       |",
        "| Hall Pulses          | 24          | Count     |",
        "| Hall Pin             | HIGH        | -         |",
        "| Last Pulse Age       | 120         | ms        |",
        "| DS18B20 Count        | 2           | Count     |",
        "| Temperature 1        | 31.40       | C         |",
        "| Temperature 2        | 30.90       | C         |",
        "| MPU6500 Status       | OK          | -         |",
        "| WHO_AM_I             | 0x70        | HEX       |",
        "| Accel Config         | 0x08        | HEX       |",
        "| Acceleration X       | 0.12        | m/s^2     |",
        "| Acceleration Y       | -0.08       | m/s^2     |",
        "| Acceleration Z       | 9.81        | m/s^2     |",
        "| Total Acceleration   | 9.81        | m/s^2     |",
        "| Vibration RMS        | 0.085       | m/s^2     |",
    ]
    parsed = None
    for ln in table_lines:
        parsed = parser.feed_line(ln)
    assert parsed is not None
    assert parsed["motor_status"] == "RUNNING"
    assert parsed["pwm_duty"] == 71
    assert parsed["actual_rpm"] == 132.5
    assert parsed["temperature_1"] == 31.4
    assert parsed["temperature_2"] == 30.9
    assert parsed["mpu_who_am_i"] == "0x70"
    assert "auth_token" not in parsed

    norm = normalize_json_telemetry({"type": "telemetry", "sequence": 7, "actual_rpm": 120.0, "auth_token": "secret"}, settings.device_id)
    assert "type" not in norm and "auth_token" not in norm
    assert norm["source_mode"] == "HARDWARE"

    with TestClient(app) as client:
        client.post("/api/system/reset-all")
        res = client.post("/api/telemetry/ingest", json=parsed)
        assert res.status_code == 200
        body = res.json()
        assert body["operational_state"] == "NORMAL"
        assert body["db_persisted"] is True


def test_soft_start_ramp_and_tilted_inverted_imu_stay_normal():
    """Verify soft-start PWM ramping and tilted/inverted MPU6500 hardware stay NORMAL,
    while genuine post-ramp speed sag still raises Suspected mechanical fault."""
    mech = MechanicalDiagnostics()
    limits = {"max_safe_temp_c": 65.0, "max_safe_vibration_rms": 1.8}

    # 1. Idle -> soft-start ramp up to 50 RPM must NOT trigger Suspected mechanical fault
    assert not mech.evaluate(_normal_telemetry(commanded_rpm=0.0, actual_rpm=0.0, motor_status="STOPPED"), limits).fault_detected
    d_ramp1 = mech.evaluate(_normal_telemetry(commanded_rpm=50.0, actual_rpm=21.2, vibration_rms=0.14, pwm_duty=18), limits)
    assert not d_ramp1.fault_detected
    d_ramp2 = mech.evaluate(_normal_telemetry(commanded_rpm=50.0, actual_rpm=39.35, vibration_rms=0.17, pwm_duty=24), limits)
    assert not d_ramp2.fault_detected
    d_steady = mech.evaluate(_normal_telemetry(commanded_rpm=50.0, actual_rpm=48.1, vibration_rms=0.17, pwm_duty=29), limits)
    assert not d_steady.fault_detected

    # 2. Sudden RPM collapse AFTER reaching steady speed MUST still trigger Suspected mechanical fault
    d_sag = mech.evaluate(_normal_telemetry(commanded_rpm=50.0, actual_rpm=25.0, vibration_rms=0.17, pwm_duty=29), limits)
    assert d_sag.fault_detected
    assert d_sag.fault_subtype == "Suspected mechanical fault"

    # 3. End-to-end SafetyEngine / API ingest with inverted & tilted MPU6500 hardware at 50 RPM
    with TestClient(app) as client:
        client.post("/api/system/reset-all")
        common_hw = {
            "device_id": settings.device_id,
            "source_mode": "HARDWARE",
            "temperature": 26.84,
            "temperature_1": 26.81,
            "temperature_2": 26.88,
            "acceleration_x": -1.29,
            "acceleration_y": -0.25,
            "acceleration_z": -9.16,
            "sensor_health": {"MPU6500": "HEALTHY", "DS18B20_1": "HEALTHY", "DS18B20_2": "HEALTHY", "A3144": "HEALTHY"},
        }
        r0 = client.post("/api/telemetry/ingest", json={**common_hw, "sequence": 1, "commanded_rpm": 0.0, "actual_rpm": 0.0, "vibration_rms": 0.015, "pwm_duty": 0, "motor_status": "STOPPED"}).json()
        assert r0["operational_state"] == "NORMAL"
        assert r0["active_incident"] is None

        r1 = client.post("/api/telemetry/ingest", json={**common_hw, "sequence": 2, "commanded_rpm": 50.0, "actual_rpm": 21.2, "vibration_rms": 0.14, "pwm_duty": 18, "motor_status": "RUNNING"}).json()
        assert r1["operational_state"] == "NORMAL"
        assert r1["active_incident"] is None

        r2 = client.post("/api/telemetry/ingest", json={**common_hw, "sequence": 3, "commanded_rpm": 50.0, "actual_rpm": 48.1, "vibration_rms": 0.17, "pwm_duty": 29, "motor_status": "RUNNING"}).json()
        assert r2["operational_state"] == "NORMAL"
        assert r2["active_incident"] is None


def test_simulator_overspeed_report_mark_fixed_and_wifi_commands():
    """Verify 1-click Normal, Mechanical Fault (>50 RPM ramp + auto incident/PDF report),
    and Mark Fixed across both Software Simulator and Wi-Fi ESP32 command channel."""
    with TestClient(app) as client:
        client.post("/api/system/reset-all")

        # 1. Software Simulator: Normal (30-40 RPM)
        r_norm = client.post("/api/simulator/action", json={"action": "NORMAL", "mode": "SIMULATION"}).json()
        assert r_norm["accepted"] is True
        s_norm = client.post("/api/simulation/step").json()
        assert s_norm["operational_state"] == "NORMAL"
        assert 30.0 <= s_norm["telemetry"]["commanded_rpm"] <= 40.0

        # 2. Software Simulator: Mechanical Fault ramps past 50 RPM, logs incident & auto-generates PDF report
        r_fault = client.post("/api/simulator/action", json={"action": "MECHANICAL_FAULT", "mode": "SIMULATION"}).json()
        assert r_fault["accepted"] is True
        last_step = None
        for _ in range(10):
            last_step = client.post("/api/simulation/step").json()
            if last_step.get("active_incident"):
                break
        assert last_step is not None
        assert last_step["operational_state"] == "MECHANICAL_FAULT"
        assert last_step["active_incident"] is not None
        assert "OVERSPEED" in last_step["active_incident"]["probable_subtype"], (
            last_step["active_incident"],
            last_step.get("telemetry"),
            last_step.get("deterministic_evidence"),
            last_step.get("ai_prediction"),
        )
        inc_id = last_step["active_incident"]["incident_id"]
        assert last_step["active_incident"].get("report_id") is not None

        reps = client.get("/api/reports").json()["items"]
        matched_rep = next((r for r in reps if r["incident_id"] == inc_id and r["format"] == "PDF"), None)
        assert matched_rep is not None
        # Ephemeral-disk resilience: delete PDF on disk and verify download auto-regenerates it from MongoDB
        rep_path = settings.generated_reports_dir / matched_rep["file_name"]
        if rep_path.exists():
            rep_path.unlink()
        dl_regen = client.get(f"/api/reports/download/{matched_rep['report_id']}")
        assert dl_regen.status_code == 200
        assert len(dl_regen.content) > 1000

        # 3. Mark Fixed resolves incident and returns simulator back to Normal
        r_fix = client.post("/api/simulator/action", json={"action": "MARK_FIXED", "mode": "SIMULATION"}).json()
        assert r_fix["accepted"] is True
        assert inc_id in r_fix["resolved_incidents"]
        st_after = client.get("/api/state").json()
        assert st_after["live"]["operational_state"] == "NORMAL"
        assert st_after["live"]["active_incident"] is None
        client.post("/api/simulation/stop")

        # 4. Wi-Fi ESP32 Hardware Demo flow: ingest marks wifi_connected, queues TRIGGER_MECH_FAULT -> MARK_FIXED
        ing = client.post("/api/telemetry/ingest", json={
            "device_id": settings.device_id,
            "source_mode": "HARDWARE",
            "sequence": 1,
            "commanded_rpm": 35.0,
            "actual_rpm": 34.8,
            "temperature": 27.0,
            "temperature_1": 27.0,
            "temperature_2": 27.0,
            "vibration_rms": 0.14,
            "acceleration_x": -1.29,
            "acceleration_y": -0.25,
            "acceleration_z": -9.16,
            "pwm_duty": 22,
            "motor_status": "RUNNING",
        }).json()
        assert ing["hardware_demo"]["wifi_connected"] is True

        wf = client.post("/api/simulator/action", json={"action": "MECHANICAL_FAULT", "mode": "HARDWARE_DEMO"}).json()
        assert wf["accepted"] is True
        cmd_id = wf["wifi_command"]["cmd_id"]

        polled = client.get(f"/api/device/command?device_id={settings.device_id}").json()
        assert polled["command"] == "TRIGGER_MECH_FAULT"
        assert polled["cmd_id"] == cmd_id

        # Acknowledge and trigger overspeed trip packet -> incident + PDF report created
        trip = client.post("/api/telemetry/ingest", json={
            "device_id": settings.device_id,
            "source_mode": "HARDWARE",
            "sequence": 2,
            "commanded_rpm": 0.0,
            "actual_rpm": 0.0,
            "temperature": 27.1,
            "temperature_1": 27.1,
            "temperature_2": 27.1,
            "vibration_rms": 0.12,
            "acceleration_x": -1.29,
            "acceleration_y": -0.25,
            "acceleration_z": -9.16,
            "pwm_duty": 0,
            "motor_status": "FAULT_LATCHED",
            "fault_latched": True,
            "genuine_fault_active": True,
            "fault_reason": "OVERSPEED - RPM ABOVE 50",
            "last_ack_cmd_id": cmd_id,
            "last_ack_status": "APPLIED",
        }).json()
        assert trip["operational_state"] == "MECHANICAL_FAULT"
        assert trip["active_incident"] is not None
        hw_inc_id = trip["active_incident"]["incident_id"]

        # Mark Fixed clears incident and queues MARK_FIXED for ESP32
        wfix = client.post("/api/simulator/action", json={"action": "MARK_FIXED", "mode": "HARDWARE_DEMO"}).json()
        assert wfix["accepted"] is True
        assert hw_inc_id in wfix["resolved_incidents"]
        polled_fix = client.get(f"/api/device/command?device_id={settings.device_id}").json()
        assert polled_fix["command"] == "MARK_FIXED"

        # 5. Switching from SIMULATION (seq 1000+) back to HARDWARE (seq 25+) must NOT trigger Replay Attempt
        client.post("/api/simulator/action", json={"action": "NORMAL", "mode": "SIMULATION"})
        sim_tick = client.post("/api/simulation/step").json()
        assert sim_tick["telemetry"]["sequence"] >= 1000
        client.post("/api/simulation/stop")

        hw_after_sim = client.post("/api/telemetry/ingest", json={
            "device_id": settings.device_id,
            "source_mode": "HARDWARE",
            "sequence": 25,
            "commanded_rpm": 35.0,
            "actual_rpm": 34.5,
            "temperature": 27.1,
            "temperature_1": 27.1,
            "temperature_2": 27.1,
            "vibration_rms": 0.14,
            "acceleration_x": -1.29,
            "acceleration_y": -0.25,
            "acceleration_z": -9.16,
            "pwm_duty": 22,
            "motor_status": "RUNNING",
        }).json()
        assert hw_after_sim["operational_state"] == "NORMAL"
        assert hw_after_sim["security_verdict"]["detected"] is False

        # 6. Normal low-RPM (30-40 RPM) tilted-IMU packet must NOT trigger Isolation Forest false MECHANICAL_FAULT,
        # and clicking 1. Normal Operation (HARDWARE_DEMO) clears active incidents before queuing SET_NORMAL
        low_rpm_tilted = client.post("/api/telemetry/ingest", json={
            "device_id": settings.device_id,
            "source_mode": "HARDWARE",
            "sequence": 26,
            "commanded_rpm": 30.0,
            "actual_rpm": 35.27,
            "temperature": 27.3,
            "temperature_1": 27.2,
            "temperature_2": 27.4,
            "vibration_rms": 0.281,
            "acceleration_x": -5.27,
            "acceleration_y": 0.80,
            "acceleration_z": -7.65,
            "pwm_duty": 24,
            "motor_status": "RUNNING",
        }).json()
        assert low_rpm_tilted["operational_state"] == "NORMAL"
        assert low_rpm_tilted["active_incident"] is None

        # Even if a genuine fault created an active incident, clicking 1. Normal Operation clears it and queues SET_NORMAL
        trip2 = client.post("/api/telemetry/ingest", json={
            "device_id": settings.device_id,
            "source_mode": "HARDWARE",
            "sequence": 27,
            "commanded_rpm": 0.0,
            "actual_rpm": 0.0,
            "temperature": 27.4,
            "temperature_1": 27.3,
            "temperature_2": 27.5,
            "vibration_rms": 0.18,
            "acceleration_x": -5.27,
            "acceleration_y": 0.80,
            "acceleration_z": -7.65,
            "pwm_duty": 0,
            "motor_status": "FAULT_LATCHED",
            "fault_latched": True,
            "genuine_fault_active": True,
            "fault_reason": "OVERSPEED - RPM ABOVE 50",
        }).json()
        assert trip2["operational_state"] == "MECHANICAL_FAULT"
        assert trip2["active_incident"] is not None

        wnorm = client.post("/api/simulator/action", json={"action": "NORMAL", "mode": "HARDWARE_DEMO"}).json()
        assert wnorm["accepted"] is True
        assert trip2["active_incident"]["incident_id"] in wnorm["resolved_incidents"]
        st_norm = client.get("/api/state").json()
        assert st_norm["live"]["operational_state"] == "NORMAL"
        polled_norm = client.get(f"/api/device/command?device_id={settings.device_id}").json()
        assert polled_norm["command"] == "SET_NORMAL"
