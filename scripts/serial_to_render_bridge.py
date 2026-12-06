#!/usr/bin/env python3
"""USB Serial -> Render Cloud API -> MongoDB Atlas bridge for ConveyorGuard AI.

Allows the deployed Vercel dashboard (https://ericonvierbelt-frontend.vercel.app/)
and Render backend (https://eri-convierbelt.onrender.com/api) to receive live
readings from an ESP32 plugged into a local MacBook/PC USB port.

Supports BOTH:
  1. Newline-delimited JSON packets from firmware/ConveyorGuard/ConveyorGuard.ino
  2. The ASCII verification table printed by HardwareSensorMotorCheck.ino
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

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

    ser = serial.Serial(resolved_port, baudrate=baud, timeout=1.0)
    table_parser = AsciiTableParser(device_id=device_id)
    last_post_ts = 0.0
    posted = 0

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
                if pkt_type == "offline_incident":
                    try:
                        res = http_json(f"{api_base.rstrip('/')}/incidents/sync-offline", pkt, token=jwt_token)
                        print(f"[BRIDGE] Synced offline incident -> {res.get('status')} ({res.get('incident_id')})")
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
                    f"T1={ingest_payload.get('temperature_1')}C T2={ingest_payload.get('temperature_2')}C "
                    f"Vib={ingest_payload.get('vibration_rms')}"
                )
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="ignore")
                print(f"[BRIDGE] HTTP {exc.code} from {api_base}/telemetry/ingest: {body}")
                if exc.code == 401:
                    jwt_token = login_api(api_base, username, password)
            except Exception as exc:
                print(f"[BRIDGE] Ingest error: {exc}")
    finally:
        ser.close()


def main() -> None:
    env_defaults = load_dotenv_defaults()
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
            min_post_interval_sec=args.min_interval,
        )
    except KeyboardInterrupt:
        print("\n[BRIDGE] Stopped by operator.")
    except Exception as exc:
        print(f"[BRIDGE] Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
