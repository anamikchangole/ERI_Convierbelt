#!/usr/bin/env python3
"""USB Serial -> Render Cloud API -> MongoDB Atlas bridge for ConveyorGuard AI.

Allows the deployed Vercel dashboard (https://ericonvierbelt-frontend.vercel.app/)
and Render backend (https://eri-convierbelt.onrender.com/api) to receive live
readings from an ESP32 plugged into a local MacBook/PC USB port, while keeping
ESP32 HMAC-signed HEARTBEAT fresh and supporting explicit operator terminal commands.

Supports BOTH:
  1. Newline-delimited JSON packets from firmware/ConveyorGuard/ConveyorGuard.ino
  2. The ASCII verification table printed by HardwareSensorMotorCheck.ino
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import hmac
import json
import os
import re
import select
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import serial
import serial.tools.list_ports

DEFAULT_API_BASE = "https://eri-convierbelt.onrender.com/api"
MAC_PATTERNS = (
    "/dev/cu.usbserial*",
    "/dev/cu.SLAB_USBtoUART*",
    "/dev/cu.wchusbserial*",
    "/dev/cu.usbmodem*",
)

TABLE_KV_RE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|$")


def load_dotenv_defaults() -> Dict[str, str]:
    env_vals: Dict[str, str] = {}
    root = Path(__file__).resolve().parent.parent
    for fname in (".env", ".env.example"):
        p = root / fname
        if not p.is_file():
            continue
        for raw in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_vals.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env_vals


def load_esp32_secrets(env_defaults: Dict[str, str]) -> Tuple[str, str]:
    """Read DEFAULT_AUTH_TOKEN & DEFAULT_HMAC_SECRET matching the ESP32 firmware binary."""
    root = Path(__file__).resolve().parent.parent
    sec_file = root / "firmware" / "ConveyorGuard" / "secrets.h"
    auth_token = env_defaults.get("OPERATOR_SESSION_TOKEN", "")
    hmac_secret = env_defaults.get("COMMAND_HMAC_SECRET", "")
    if sec_file.is_file():
        txt = sec_file.read_text(encoding="utf-8", errors="ignore")
        m_tok = re.search(r'DEFAULT_AUTH_TOKEN\s+"([^"]+)"', txt)
        m_hmac = re.search(r'DEFAULT_HMAC_SECRET\s+"([^"]+)"', txt)
        if m_tok:
            auth_token = m_tok.group(1)
        if m_hmac:
            hmac_secret = m_hmac.group(1)
    return auth_token, hmac_secret


def discover_esp32_port(requested: str = "AUTO") -> Optional[str]:
    if requested and requested.upper() != "AUTO":
        return requested
    for pat in MAC_PATTERNS:
        matches = sorted(glob.glob(pat))
        if matches:
            return matches[0]
    for p in serial.tools.list_ports.comports():
        desc = (p.description or "").upper()
        if any(tok in desc for tok in ("USB", "UART", "CP210", "CH340", "FTDI")):
            return p.device
    return None


def http_json(
    url: str,
    payload: Dict[str, Any],
    token: Optional[str] = None,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def stop_cloud_simulation(api_base: str, token: Optional[str]) -> None:
    try:
        http_json(f"{api_base.rstrip('/')}/simulation/stop", {}, token=token, timeout=10.0)
        print(f"[BRIDGE] Cloud simulation stopped on {api_base} so hardware telemetry stays primary.")
    except Exception:
        pass


def login_api(api_base: str, username: str, password: str) -> Optional[str]:
    try:
        res = http_json(
            f"{api_base.rstrip('/')}/auth/login",
            {"username": username, "password": password},
            timeout=15.0,
        )
        return res.get("token")
    except Exception as exc:
        print(f"[BRIDGE] Login skipped/failed ({exc}); continuing with public/tokenless attempt...")
        return None


def build_signed_esp32_command(
    cmd: str,
    seq: int,
    boot_epoch: int,
    est_uptime_ms: int,
    device_id: str,
    auth_token: str,
    hmac_secret: str,
    params: Optional[Dict[str, Any]] = None,
    ttl_ms: int = 10000,
) -> str:
    """Build newline-terminated signed JSON command matching firmware/ConveyorGuard/comms_protocol.h."""
    cmd_id = f"BRG-{uuid.uuid4().hex[:8].upper()}"
    esp_deadline_ms = max(1, est_uptime_ms + ttl_ms)
    params = params or {}
    canon_parts = []
    for k in sorted(params.keys()):
        v = params[k]
        if v is None:
            continue
        if isinstance(v, bool):
            s = "true" if v else "false"
        else:
            s = str(v)
        canon_parts.append(f"{k}={s}")
    params_canonical = "&".join(canon_parts)
    msg = f"{cmd_id}:{cmd}:{seq}:{device_id}:{ttl_ms}:{boot_epoch}:{esp_deadline_ms}:{params_canonical}".encode("utf-8")
    sig = hmac.new(hmac_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()

    payload: Dict[str, Any] = {
        "cmd_id": cmd_id,
        "device_id": device_id,
        "seq": seq,
        "cmd": cmd,
        "ttl_ms": ttl_ms,
        "boot_epoch": boot_epoch,
        "esp_deadline_ms": esp_deadline_ms,
        "auth_token": auth_token,
        "hmac_signature": sig,
    }
    payload.update({k: v for k, v in params.items() if v is not None})
    return json.dumps(payload, separators=(",", ":")) + "\n"


def _safe_float(val: str) -> Optional[float]:
    txt = val.strip()
    if txt.lower() in ("nan", "inf", "-inf", "none", "unavailable", "-"):
        return None
    try:
        return float(txt)
    except ValueError:
        return None


class AsciiTableParser:
    """Stateful parser converting the 10-second verification table into TelemetryIngestRequest."""

    def __init__(self, device_id: str = "CONVEYOR-01") -> None:
        self.device_id = device_id
        self.seq = 0
        self._buf: Dict[str, str] = {}

    def feed_line(self, line: str) -> Optional[Dict[str, Any]]:
        m = TABLE_KV_RE.match(line.strip())
        if not m:
            return None
        key, val, _unit = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        if key == "Parameter":
            self._buf.clear()
            return None
        self._buf[key] = val
        if key == "Vibration RMS":
            return self._build_payload()
        return None

    def _build_payload(self) -> Dict[str, Any]:
        self.seq += 1
        b = self._buf
        motor_run = b.get("Motor Status", "STOP").upper().startswith("RUN")
        pwm_raw = int(_safe_float(b.get("Motor PWM", "0")) or 0)
        pwm_pct = max(0, min(100, round((pwm_raw / 255.0) * 100.0)))
        actual_rpm = _safe_float(b.get("Motor RPM", "0")) or 0.0
        hall_pulses = int(_safe_float(b.get("Hall Pulses", "0")) or 0)
        t1 = _safe_float(b.get("Temperature 1", "nan"))
        t2 = _safe_float(b.get("Temperature 2", "nan"))
        valid_temps = [t for t in (t1, t2) if t is not None]
        agg_temp = round(sum(valid_temps) / len(valid_temps), 2) if valid_temps else None
        t_diff = round(abs(t1 - t2), 2) if (t1 is not None and t2 is not None) else None
        mpu_ok = b.get("MPU6500 Status", "FAIL").upper() == "OK"
        who = b.get("WHO_AM_I", "0x70")
        cfg_hex = b.get("Accel Config", "0x08")
        ax = _safe_float(b.get("Acceleration X", "0")) or 0.0
        ay = _safe_float(b.get("Acceleration Y", "0")) or 0.0
        az = _safe_float(b.get("Acceleration Z", "9.81")) or 9.81
        amag = _safe_float(b.get("Total Acceleration", "9.81"))
        vib = _safe_float(b.get("Vibration RMS", "0")) or 0.0

        motor_status = "RUNNING" if motor_run else "STOPPED"
        cmd_rpm = round(actual_rpm, 2) if (motor_run and actual_rpm >= 0.5) else (120.0 if motor_run else 0.0)
        t1_status = "HEALTHY" if t1 is not None else "DISCONNECTED"
        t2_status = "HEALTHY" if t2 is not None else "DISCONNECTED"

        return {
            "device_id": self.device_id,
            "source_mode": "HARDWARE",
            "sequence": self.seq,
            "commanded_rpm": cmd_rpm,
            "actual_rpm": round(actual_rpm, 2),
            "temperature": agg_temp,
            "temperature_1": t1,
            "temperature_2": t2,
            "temperature_difference": t_diff,
            "temperature_1_status": t1_status,
            "temperature_2_status": t2_status,
            "mpu_who_am_i": who,
            "mpu_accel_config_reg": cfg_hex,
            "mpu_accel_range_g": 4 if cfg_hex.lower() == "0x08" else 2,
            "mpu_config_valid": mpu_ok,
            "vibration_rms": round(vib, 4),
            "acceleration_x": round(ax, 3),
            "acceleration_y": round(ay, 3),
            "acceleration_z": round(az, 3),
            "accel_magnitude": round(amag, 3) if amag is not None else None,
            "pwm_duty": pwm_pct,
            "calculated_pwm_duty": pwm_pct,
            "applied_pwm_duty": pwm_pct,
            "pwm_initialized": True,
            "r_en_state": motor_run,
            "l_en_state": motor_run,
            "hall_pulse_count": hall_pulses,
            "hall_operation_established": hall_pulses > 0,
            "motor_status": motor_status,
            "system_state": "NORMAL_RUNNING" if motor_run else "STOPPED",
            "operating_mode": "STANDALONE",
            "standalone_enabled": motor_run,
            "fault_latched": False,
            "genuine_fault_active": False,
            "sensor_health": {
                "MPU6500": "HEALTHY" if mpu_ok else "INIT_FAILED",
                "DS18B20_1": t1_status,
                "DS18B20_2": t2_status,
                "A3144": "HEALTHY",
            },
            "heartbeat_age_ms": 200,
        }


def normalize_json_telemetry(packet: Dict[str, Any], default_device_id: str) -> Dict[str, Any]:
    """Map firmware JSON telemetry packet into TelemetryIngestRequest schema."""
    payload = dict(packet)
    payload.pop("type", None)
    payload.pop("auth_token", None)
    payload.setdefault("device_id", default_device_id)
    payload["source_mode"] = "HARDWARE"
    return payload


def run_bridge(
    api_base: str,
    port: str,
    baud: int,
    username: str,
    password: str,
    device_id: str,
    auth_token: str,
    hmac_secret: str,
    min_post_interval_sec: float = 0.5,
) -> None:
    resolved_port = discover_esp32_port(port)
    if not resolved_port:
        raise RuntimeError(
            "No ESP32 USB serial port found (/dev/cu.*). Close Arduino Serial Monitor and check USB cable."
        )

    print(f"[BRIDGE] Target API   : {api_base}")
    print(f"[BRIDGE] Serial Port  : {resolved_port} @ {baud} baud")

    jwt_token = login_api(api_base, username, password)
    if jwt_token:
        print(f"[BRIDGE] Authenticated as '{username}' on {api_base}")
    stop_cloud_simulation(api_base, jwt_token)

    ser = serial.Serial(resolved_port, baudrate=baud, timeout=0.5)
    write_lock = threading.Lock()
    state_lock = threading.Lock()
    esp_state = {"boot_epoch": 0, "last_uptime_ms": 0, "sync_mono": 0.0, "cmd_seq": 0}
    running = True

    def send_esp_cmd(cmd: str, params: Optional[Dict[str, Any]] = None) -> bool:
        with state_lock:
            epoch = esp_state["boot_epoch"]
            base_up = esp_state["last_uptime_ms"]
            sync_m = esp_state["sync_mono"]
            if epoch <= 0 or base_up <= 0:
                return False
            esp_state["cmd_seq"] += 1
            seq = esp_state["cmd_seq"]
            est_up = base_up + int(max(0.0, time.monotonic() - sync_m) * 1000.0)
        line_out = build_signed_esp32_command(
            cmd=cmd,
            seq=seq,
            boot_epoch=epoch,
            est_uptime_ms=est_up,
            device_id=device_id,
            auth_token=auth_token,
            hmac_secret=hmac_secret,
            params=params,
        )
        with write_lock:
            ser.write(line_out.encode("utf-8"))
            ser.flush()
        return True

    def heartbeat_worker() -> None:
        while running:
            time.sleep(1.5)
            if not running:
                break
            try:
                send_esp_cmd("HEARTBEAT")
            except Exception:
                pass

    def console_worker() -> None:
        print("[BRIDGE] Commands: 'start [rpm]' | 'stop' | 'reset' | 'speed <rpm>' | 'diag digital' | 'diag pwm'")
        while running:
            try:
                ready, _, _ = select.select([sys.stdin], [], [], 0.5)
                if not ready:
                    continue
                line_in = sys.stdin.readline()
                if not line_in:
                    break
                parts = line_in.strip().lower().split()
                if not parts:
                    continue
                verb = parts[0]
                if verb in ("s", "start"):
                    rpm = float(parts[1]) if len(parts) > 1 else 120.0
                    ok = send_esp_cmd("START_MOTOR", {"target_rpm": rpm})
                    print(f"[CMD] Sent START_MOTOR target_rpm={rpm}" if ok else "[CMD] Waiting for ESP32 sync...")
                elif verb in ("x", "stop"):
                    ok = send_esp_cmd("STOP_MOTOR")
                    print("[CMD] Sent STOP_MOTOR" if ok else "[CMD] Waiting for ESP32 sync...")
                elif verb in ("r", "reset"):
                    ok = send_esp_cmd("RESET_FAULT")
                    print("[CMD] Sent RESET_FAULT" if ok else "[CMD] Waiting for ESP32 sync...")
                elif verb == "speed" and len(parts) > 1:
                    rpm = float(parts[1])
                    ok = send_esp_cmd("SET_SPEED", {"target_rpm": rpm})
                    print(f"[CMD] Sent SET_SPEED target_rpm={rpm}" if ok else "[CMD] Waiting for ESP32 sync...")
                elif verb == "diag":
                    mode = "PWM" if (len(parts) > 1 and parts[1] == "pwm") else "DIGITAL_FULL"
                    ok = send_esp_cmd("START_OUTPUT_DIAGNOSTIC", {"mode": mode, "duration_ms": 2500})
                    print(f"[CMD] Sent START_OUTPUT_DIAGNOSTIC mode={mode}" if ok else "[CMD] Waiting for ESP32 sync...")
            except Exception as exc:
                print(f"[CMD] Error: {exc}")

    threading.Thread(target=heartbeat_worker, daemon=True).start()
    threading.Thread(target=console_worker, daemon=True).start()

    table_parser = AsciiTableParser(device_id=device_id)
    last_post_ts = 0.0
    posted = 0
    offline_endpoint_missing_logged = False

    try:
        while True:
            raw = ser.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            if line.startswith("{"):
                try:
                    pkt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                pkt_type = pkt.get("type", "telemetry")
                if pkt_type in ("boot", "telemetry"):
                    with state_lock:
                        if pkt.get("boot_epoch"):
                            esp_state["boot_epoch"] = int(pkt["boot_epoch"])
                        if pkt.get("last_cmd_seq") is not None:
                            esp_state["cmd_seq"] = max(esp_state["cmd_seq"], int(pkt["last_cmd_seq"]))
                        if pkt.get("uptime_ms"):
                            esp_state["last_uptime_ms"] = int(pkt["uptime_ms"])
                            esp_state["sync_mono"] = time.monotonic()
                if pkt_type == "ack":
                    print(f"[ESP32 ACK] {pkt.get('status')} | {pkt.get('detail')} (state={pkt.get('system_state')})")
                    continue
                if pkt_type in ("startup_diagnostic", "diagnostic_report"):
                    print(f"[ESP32 DIAG] {line}")
                    continue
                if pkt_type == "offline_incident":
                    try:
                        res = http_json(f"{api_base.rstrip('/')}/incidents/sync-offline", pkt, token=jwt_token)
                        print(f"[BRIDGE] Synced offline incident -> {res.get('status')} ({res.get('incident_id')})")
                        off_id = pkt.get("offline_incident_id")
                        if off_id and res.get("status") in ("synced", "duplicate_acknowledged"):
                            send_esp_cmd("ACK_OFFLINE_INCIDENT", {"offline_incident_id": off_id})
                    except urllib.error.HTTPError as exc:
                        if exc.code in (404, 405):
                            if not offline_endpoint_missing_logged:
                                offline_endpoint_missing_logged = True
                                print(
                                    f"[BRIDGE] Note: Cloud API returned HTTP {exc.code} on /incidents/sync-offline "
                                    "(Render needs branch deployment for offline sync; live telemetry continues normally)."
                                )
                        else:
                            print(f"[BRIDGE] Offline incident sync HTTP {exc.code}")
                    except Exception as exc:
                        print(f"[BRIDGE] Offline incident sync error: {exc}")
                    continue
                if pkt_type != "telemetry":
                    continue
                if (time.monotonic() - last_post_ts) < min_post_interval_sec:
                    continue
                ingest_payload = normalize_json_telemetry(pkt, device_id)
            else:
                ingest_payload = table_parser.feed_line(line)
                if ingest_payload is None:
                    continue

            try:
                res = http_json(
                    f"{api_base.rstrip('/')}/telemetry/ingest",
                    ingest_payload,
                    token=jwt_token,
                )
                last_post_ts = time.monotonic()
                posted += 1
                print(
                    f"[BRIDGE] #{posted} -> DB OK | State={res.get('operational_state')} "
                    f"Motor={ingest_payload.get('motor_status')} RPM={ingest_payload.get('actual_rpm')} "
                    f"PWM={ingest_payload.get('applied_pwm_duty', ingest_payload.get('pwm_duty'))}% "
                    f"T1={ingest_payload.get('temperature_1')}C T2={ingest_payload.get('temperature_2')}C "
                    f"Vib={ingest_payload.get('vibration_rms')} Reason={ingest_payload.get('fault_reason', 'NONE')}"
                )
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="ignore")
                print(f"[BRIDGE] HTTP {exc.code} from {api_base}/telemetry/ingest: {body}")
                if exc.code == 401:
                    jwt_token = login_api(api_base, username, password)
            except Exception as exc:
                print(f"[BRIDGE] Ingest error: {exc}")
    finally:
        running = False
        ser.close()


def main() -> None:
    env_defaults = load_dotenv_defaults()
    auth_token, hmac_secret = load_esp32_secrets(env_defaults)
    ap = argparse.ArgumentParser(description="Forward ESP32 USB serial telemetry to Render/MongoDB Atlas.")
    ap.add_argument("--api-base", default=os.getenv("CONVEYOR_API_BASE", DEFAULT_API_BASE))
    ap.add_argument("--port", default=os.getenv("SERIAL_PORT", "AUTO"))
    ap.add_argument("--baud", type=int, default=int(os.getenv("SERIAL_BAUD_RATE", "115200")))
    ap.add_argument("--device-id", default=env_defaults.get("DEVICE_ID", "CONVEYOR-01"))
    ap.add_argument("--username", default=os.getenv("AUTH_USERNAME") or env_defaults.get("AUTH_USERNAME", "admin"))
    ap.add_argument("--password", default=os.getenv("AUTH_PASSWORD") or env_defaults.get("AUTH_PASSWORD", ""))
    ap.add_argument("--min-interval", type=float, default=0.5, help="Min seconds between cloud telemetry POSTs")
    args = ap.parse_args()

    try:
        run_bridge(
            api_base=args.api_base,
            port=args.port,
            baud=args.baud,
            username=args.username,
            password=args.password,
            device_id=args.device_id,
            auth_token=auth_token,
            hmac_secret=hmac_secret,
            min_post_interval_sec=args.min_interval,
        )
    except KeyboardInterrupt:
        print("\n[BRIDGE] Stopped by operator.")
    except Exception as exc:
        print(f"[BRIDGE] Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
