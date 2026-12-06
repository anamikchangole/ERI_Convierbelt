import glob
import hashlib
import hmac
import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import serial
import serial.tools.list_ports

from backend.config import settings


@dataclass
class PendingAck:
    cmd_id: str
    event: threading.Event = field(default_factory=threading.Event)
    status: str = "TIMEOUT"
    detail: str = "No acknowledgement received within timeout"
    system_state: Optional[str] = None
    scenario_state: Optional[str] = None
    fault_latched: Optional[bool] = None
    sent_at: float = field(default_factory=time.perf_counter)
    latency_ms: float = 0.0


class SerialManager:
    """Manages macOS USB serial auto-discovery, manual port selection,
    non-blocking newline-delimited JSON telemetry reading, and validated
    command dispatch with ACK tracking and heartbeat monitoring.
    """

    def __init__(
        self,
        on_telemetry: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_boot: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_offline_incident: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_diagnostic_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.on_telemetry = on_telemetry
        self.on_boot = on_boot
        self.on_offline_incident = on_offline_incident
        self.on_diagnostic_event = on_diagnostic_event
        self._serial: Optional[serial.Serial] = None
        self._port: Optional[str] = None
        self._baud: int = settings.serial_baud_rate
        self._running = False
        self._reader_thread: Optional[threading.Thread] = None
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._write_lock = threading.Lock()
        self._ack_lock = threading.Lock()
        self._pending_acks: Dict[str, PendingAck] = {}
        self._cmd_seq: int = 0
        self._esp32_boot_epoch: int = 0
        self._last_esp_uptime_ms: int = 0
        self._last_esp_uptime_sync_ts: float = 0.0
        self._sync_event = threading.Event()
        self._last_rx_time: float = 0.0
        self._last_boot_time: Optional[float] = None
        self._last_ack: Optional[Dict[str, Any]] = None
        self._last_error: Optional[str] = None
        self._rx_count: int = 0
        self._raw_event_queue: queue.Queue = queue.Queue(maxsize=200)

    @staticmethod
    def discover_ports() -> List[Dict[str, str]]:
        """Discover macOS serial ports matching ESP32 USB-UART drivers."""
        matched_paths: List[str] = []
        for pattern in settings.serial_discovery_patterns:
            matched_paths.extend(sorted(glob.glob(pattern)))

        ports_info: List[Dict[str, str]] = []
        seen = set()
        for p in serial.tools.list_ports.comports():
            if p.device in seen:
                continue
            is_esp_candidate = any(
                p.device.startswith(pat.replace("*", ""))
                for pat in settings.serial_discovery_patterns
            )
            if is_esp_candidate or "USB" in (p.description or "").upper() or "UART" in (p.description or "").upper():
                seen.add(p.device)
                ports_info.append({
                    "port": p.device,
                    "description": p.description or "USB Serial Device",
                    "hwid": p.hwid or "",
                    "preferred": str(is_esp_candidate).lower(),
                })

        for path in matched_paths:
            if path not in seen:
                seen.add(path)
                ports_info.append({
                    "port": path,
                    "description": "macOS USB Serial Port",
                    "hwid": "",
                    "preferred": "true",
                })
        return ports_info

    @property
    def is_connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    @property
    def connected_port(self) -> Optional[str]:
        return self._port if self.is_connected else None

    @property
    def last_ack(self) -> Optional[Dict[str, Any]]:
        return self._last_ack

    @property
    def last_rx_age_sec(self) -> Optional[float]:
        if self._last_rx_time <= 0:
            return None
        return round(time.time() - self._last_rx_time, 3)

    def is_heartbeat_fresh(self, max_age_sec: Optional[float] = None) -> bool:
        age = self.last_rx_age_sec
        if age is None:
            return False
        limit = max_age_sec if max_age_sec is not None else settings.heartbeat_timeout_sec
        return age <= limit

    def get_status(self) -> Dict[str, Any]:
        return {
            "connected": self.is_connected,
            "port": self.connected_port,
            "baud_rate": self._baud,
            "rx_packets": self._rx_count,
            "last_rx_age_sec": self.last_rx_age_sec,
            "heartbeat_fresh": self.is_heartbeat_fresh(),
            "last_boot_at": self._last_boot_time,
            "last_ack": self._last_ack,
            "last_error": self._last_error,
        }

    def connect(self, port: Optional[str] = None, baud_rate: Optional[int] = None) -> Dict[str, Any]:
        self.disconnect()
        if baud_rate:
            self._baud = baud_rate

        target_port = port
        if not target_port or target_port.upper() == "AUTO":
            candidates = self.discover_ports()
            if not candidates:
                self._last_error = "No matching ESP32 USB serial port found (/dev/cu.usbserial*, SLAB_USBtoUART*, wchusbserial*, usbmodem*)"
                return {"connected": False, "error": self._last_error}
            target_port = candidates[0]["port"]

        try:
            self._serial = serial.Serial(
                port=target_port,
                baudrate=self._baud,
                timeout=0.25,
                write_timeout=1.0,
            )
            self._port = target_port
            self._last_error = None
            self._last_rx_time = time.time()
            self._esp32_boot_epoch = 0
            self._last_esp_uptime_ms = 0
            self._sync_event.clear()
            self._running = True

            self._reader_thread = threading.Thread(
                target=self._reader_loop, name="esp32-serial-reader", daemon=True
            )
            self._reader_thread.start()

            self._heartbeat_thread = threading.Thread(
                target=self._heartbeat_loop, name="esp32-heartbeat", daemon=True
            )
            self._heartbeat_thread.start()

            # Wait briefly for ESP32 boot/telemetry frame so boot_epoch & uptime clock sync cleanly
            self._sync_event.wait(timeout=1.5)
            if self._esp32_boot_epoch > 0:
                self.send_command("HEARTBEAT", wait_for_ack=False)

            return {"connected": True, "port": self._port, "baud_rate": self._baud}
        except Exception as exc:
            self._last_error = str(exc)
            self._serial = None
            self._port = None
            return {"connected": False, "error": self._last_error}

    def disconnect(self) -> None:
        self._running = False
        if self._reader_thread and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.0)
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            self._heartbeat_thread.join(timeout=1.0)
        if self._serial:
            try:
                if self._serial.is_open:
                    self._serial.close()
            except Exception:
                pass
        self._serial = None
        self._port = None

    @staticmethod
    def _canonical_param_str(val: Any) -> str:
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, (int, float)):
            return str(val)
        return str(val)

    @classmethod
    def build_canonical_params(cls, params: Optional[Dict[str, Any]] = None) -> str:
        if not params:
            return ""
        parts = []
        for k in sorted(params.keys()):
            v = params[k]
            if v is not None:
                parts.append(f"{k}={cls._canonical_param_str(v)}")
        return "&".join(parts)

    @classmethod
    def compute_serial_hmac(
        cls,
        cmd_id: str,
        cmd: str,
        seq: int,
        device_id: str,
        ttl_ms: int,
        boot_epoch: int,
        esp_deadline_ms: int,
        params: Optional[Dict[str, Any]] = None,
        secret: Optional[str] = None,
    ) -> str:
        """Compute HMAC-SHA256 hex digest over header + entire parameter payload matching ESP32 comms_protocol.h."""
        params_canonical = cls.build_canonical_params(params)
        hmac_msg = (
            f"{cmd_id}:{cmd}:{seq}:{device_id}:{ttl_ms}:{boot_epoch}:{esp_deadline_ms}:{params_canonical}"
        ).encode("utf-8")
        key = (secret if secret is not None else settings.command_hmac_secret).encode("utf-8")
        return hmac.new(key, hmac_msg, hashlib.sha256).hexdigest()

    def send_command(
        self,
        cmd: str,
        params: Optional[Dict[str, Any]] = None,
        auth_token: Optional[str] = None,
        wait_for_ack: bool = True,
        timeout_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        if not self.is_connected or self._serial is None:
            return {
                "cmd_id": None,
                "seq": self._cmd_seq,
                "status": "DISCONNECTED",
                "detail": "ESP32 serial port is not connected",
                "latency_ms": 0.0,
            }

        if self._esp32_boot_epoch <= 0 or self._last_esp_uptime_ms <= 0:
            self._sync_event.wait(timeout=0.5)
            if self._esp32_boot_epoch <= 0 or self._last_esp_uptime_ms <= 0:
                return {
                    "cmd_id": None,
                    "seq": self._cmd_seq,
                    "status": "SYNCING",
                    "detail": "Waiting for initial ESP32 telemetry sync (boot_epoch & uptime_ms) before dispatching signed command",
                    "latency_ms": 0.0,
                }

        self._cmd_seq += 1
        cmd_id = f"CMD-{uuid.uuid4().hex[:10].upper()}"
        ttl_ms = 10000
        device_id = settings.device_id
        boot_epoch = self._esp32_boot_epoch
        est_esp_ms = self._last_esp_uptime_ms + int(
            max(0.0, time.monotonic() - self._last_esp_uptime_sync_ts) * 1000.0
        )
        esp_deadline_ms = max(1, est_esp_ms + ttl_ms)

        hmac_sig = self.compute_serial_hmac(
            cmd_id=cmd_id,
            cmd=cmd,
            seq=self._cmd_seq,
            device_id=device_id,
            ttl_ms=ttl_ms,
            boot_epoch=boot_epoch,
            esp_deadline_ms=esp_deadline_ms,
            params=params,
        )

        effective_token = settings.operator_session_token if auth_token is None else auth_token
        payload: Dict[str, Any] = {
            "cmd_id": cmd_id,
            "device_id": device_id,
            "seq": self._cmd_seq,
            "cmd": cmd,
            "ttl_ms": ttl_ms,
            "boot_epoch": boot_epoch,
            "esp_deadline_ms": esp_deadline_ms,
            "auth_token": effective_token,
            "hmac_signature": hmac_sig,
        }
        if params:
            payload.update(params)

        pending = PendingAck(cmd_id=cmd_id)
        if wait_for_ack:
            with self._ack_lock:
                self._pending_acks[cmd_id] = pending

        raw_line = json.dumps(payload, separators=(",", ":")) + "\n"
        try:
            with self._write_lock:
                self._serial.write(raw_line.encode("utf-8"))
                self._serial.flush()
        except Exception as exc:
            with self._ack_lock:
                self._pending_acks.pop(cmd_id, None)
            self._last_error = str(exc)
            return {
                "cmd_id": cmd_id,
                "seq": self._cmd_seq,
                "status": "WRITE_ERROR",
                "detail": str(exc),
                "latency_ms": 0.0,
            }

        if not wait_for_ack:
            return {
                "cmd_id": cmd_id,
                "seq": self._cmd_seq,
                "status": "SENT",
                "detail": "Dispatched without blocking ACK",
                "latency_ms": 0.0,
            }

        wait_time = timeout_sec or settings.command_ack_timeout_sec
        pending.event.wait(timeout=wait_time)
        with self._ack_lock:
            self._pending_acks.pop(cmd_id, None)

        ack_result = {
            "cmd_id": cmd_id,
            "seq": self._cmd_seq,
            "status": pending.status,
            "detail": pending.detail,
            "system_state": pending.system_state,
            "scenario_state": pending.scenario_state,
            "fault_latched": pending.fault_latched,
            "latency_ms": round(pending.latency_ms, 2),
        }
        self._last_ack = ack_result
        return ack_result

    def _heartbeat_loop(self) -> None:
        while self._running and self.is_connected:
            time.sleep(1.5)
            if not self._running or not self.is_connected:
                break
            self.send_command("HEARTBEAT", wait_for_ack=False)

    def _reader_loop(self) -> None:
        while self._running and self._serial and self._serial.is_open:
            try:
                raw = self._serial.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("{"):
                    continue
                packet = json.loads(line)
                self._last_rx_time = time.time()
                pkt_type = packet.get("type", "telemetry")

                if pkt_type == "ack":
                    cmd_id = packet.get("cmd_id")
                    with self._ack_lock:
                        pending = self._pending_acks.get(cmd_id)
                        if pending:
                            pending.status = packet.get("status", "OK")
                            pending.detail = packet.get("detail", "")
                            pending.system_state = packet.get("system_state")
                            pending.scenario_state = packet.get("scenario_state")
                            pending.fault_latched = packet.get("fault_latched")
                            pending.latency_ms = (time.perf_counter() - pending.sent_at) * 1000.0
                            pending.event.set()
                elif pkt_type == "boot":
                    self._esp32_boot_epoch = int(packet.get("boot_epoch", self._esp32_boot_epoch) or 0)
                    self._cmd_seq = int(packet.get("last_cmd_seq", 0) or 0)
                    self._last_esp_uptime_ms = 0
                    self._last_boot_time = self._last_rx_time
                    if self.on_boot:
                        self.on_boot(packet)
                elif pkt_type == "offline_incident":
                    packet["_received_at"] = self._last_rx_time
                    packet["_esp_boot_epoch"] = self._esp32_boot_epoch
                    packet["_esp_uptime_ms"] = self._last_esp_uptime_ms
                    if self.on_offline_incident:
                        threading.Thread(
                            target=self.on_offline_incident,
                            args=(packet,),
                            daemon=True,
                            name="esp32-offline-sync",
                        ).start()
                elif pkt_type in ("startup_diagnostic", "diagnostic_report"):
                    packet["_received_at"] = self._last_rx_time
                    if self.on_diagnostic_event:
                        self.on_diagnostic_event(packet)
                elif pkt_type == "telemetry":
                    self._rx_count += 1
                    if "boot_epoch" in packet and packet.get("boot_epoch") is not None:
                        self._esp32_boot_epoch = int(packet.get("boot_epoch") or 0)
                    if "last_cmd_seq" in packet and packet.get("last_cmd_seq") is not None:
                        self._cmd_seq = max(self._cmd_seq, int(packet.get("last_cmd_seq") or 0))
                    if "uptime_ms" in packet and packet.get("uptime_ms") is not None:
                        self._last_esp_uptime_ms = int(packet.get("uptime_ms") or 0)
                        self._last_esp_uptime_sync_ts = time.monotonic()
                    if self._esp32_boot_epoch > 0 and self._last_esp_uptime_ms > 0:
                        self._sync_event.set()
                    packet["_received_at"] = self._last_rx_time
                    if self.on_telemetry:
                        self.on_telemetry(packet)
            except json.JSONDecodeError:
                continue
            except serial.SerialException as exc:
                self._last_error = f"Serial read error: {exc}"
                self._running = False
                break
            except Exception as exc:
                self._last_error = str(exc)
                time.sleep(0.05)
