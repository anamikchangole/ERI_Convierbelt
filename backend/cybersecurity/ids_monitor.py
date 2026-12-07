import hashlib
import hmac
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional

from backend.config import settings


@dataclass
class SecurityVerdict:
    detected: bool
    attack_type: str
    classification: str  # NORMAL | VERIFIED_SECURITY_VIOLATION | SUSPECTED_ATTACK | COMM_FAILURE
    severity: str  # NONE | LOW | MEDIUM | HIGH | CRITICAL
    blocked: bool
    description: str
    evidence: Dict[str, Any]
    requires_shutdown: bool


class CyberSecurityMonitor:
    """Defensive cyber-physical Intrusion Detection System (IDS).
    Validates command authenticity, anti-replay sequences, command allowlists,
    telemetry integrity (False Data Injection), communication rates, and heartbeat health.
    Explicitly distinguishes verified security violations, suspected attacks, and ordinary comm failures.
    """

    ALLOWLISTED_COMMANDS = {
        "START_MOTOR",
        "STOP_MOTOR",
        "SET_SPEED",
        "RESET_FAULT",
        "EMERGENCY_FAULT",
        "SET_CALIBRATION",
        "SET_OPERATING_MODE",
        "START_OUTPUT_DIAGNOSTIC",
        "HEARTBEAT",
        "ARM_HARDWARE",
        "START_DEMO",
        "STOP_DEMO",
        "QUERY_DEMO_STATE",
        "ACK_OFFLINE_INCIDENT",
        "SYNC_OFFLINE_INCIDENTS",
    }

    def __init__(self):
        self._last_cmd_seq_by_session: Dict[str, int] = {}
        self._last_telemetry_seq: Optional[int] = None
        self._last_telemetry_seq_by_mode: Dict[str, int] = {}
        self._cmd_timestamps: Deque[float] = deque(maxlen=100)
        self._telemetry_timestamps: Deque[float] = deque(maxlen=200)
        self._seen_cmd_ids: Deque[str] = deque(maxlen=500)
        self._last_telemetry_rx: float = 0.0
        self._db_hydrated: bool = False

    def reset(self) -> None:
        self._last_cmd_seq_by_session.clear()
        self._last_telemetry_seq = None
        self._last_telemetry_seq_by_mode.clear()
        self._cmd_timestamps.clear()
        self._telemetry_timestamps.clear()
        self._seen_cmd_ids.clear()
        self._last_telemetry_rx = 0.0
        self._db_hydrated = False

    def hydrate_from_db(self, db: Any) -> None:
        """Restore sequence watermarks and recent cmd_ids from MongoDB after backend restart."""
        if db is None or self._db_hydrated:
            return
        try:
            rows = list(db["command_logs"].find({"auth_verified": True}).sort("timestamp", -1).limit(200))
            for r in rows:
                cid = str(r.get("cmd_id") or "")
                if cid and cid not in self._seen_cmd_ids:
                    self._seen_cmd_ids.append(cid)
                sess = str(r.get("session_id") or "default")
                seq_val = int(r.get("sequence", 0) or 0)
                if seq_val > self._last_cmd_seq_by_session.get(sess, 0):
                    self._last_cmd_seq_by_session[sess] = seq_val
            self._db_hydrated = True
        except Exception:
            pass

    @staticmethod
    def sign_command(cmd_id: str, cmd: str, seq: int, session_id: str) -> str:
        msg = f"{cmd_id}:{cmd}:{seq}:{session_id}".encode("utf-8")
        return hmac.new(
            settings.command_hmac_secret.encode("utf-8"),
            msg,
            hashlib.sha256,
        ).hexdigest()

    def inspect_incoming_command(self, payload: Dict[str, Any]) -> SecurityVerdict:
        now = time.time()
        self._cmd_timestamps.append(now)

        cmd_id = str(payload.get("cmd_id") or f"CMD-{uuid.uuid4().hex[:8]}")
        cmd = str(payload.get("cmd") or "")
        token = payload.get("auth_token")
        session_id = str(payload.get("session_id") or "default")
        seq = payload.get("seq")
        signature = payload.get("hmac_signature")
        params = payload.get("params") or {}
        expires_at = payload.get("expires_at")
        issued_at = payload.get("issued_at")
        ttl_ms = payload.get("ttl_ms")

        # 0. Command expiry check (if timestamp / expiry bounds supplied)
        if expires_at is not None and now > float(expires_at):
            return SecurityVerdict(
                detected=True,
                attack_type="REPLAY_ATTEMPT",
                classification="VERIFIED_SECURITY_VIOLATION",
                severity="HIGH",
                blocked=True,
                description=f"Expired command '{cmd}' ({cmd_id}) rejected.",
                evidence={"cmd_id": cmd_id, "cmd": cmd, "expires_at": expires_at, "now": now},
                requires_shutdown=False,
            )
        if issued_at is not None and ttl_ms is not None:
            if now > float(issued_at) + float(ttl_ms) / 1000.0:
                return SecurityVerdict(
                    detected=True,
                    attack_type="REPLAY_ATTEMPT",
                    classification="VERIFIED_SECURITY_VIOLATION",
                    severity="HIGH",
                    blocked=True,
                    description=f"Command '{cmd}' ({cmd_id}) exceeded TTL ({ttl_ms} ms).",
                    evidence={"cmd_id": cmd_id, "cmd": cmd, "issued_at": issued_at, "ttl_ms": ttl_ms},
                    requires_shutdown=False,
                )

        # 1. Rate limiting / Command Flooding check
        recent_cmds = [t for t in self._cmd_timestamps if now - t <= 1.0]
        if len(recent_cmds) > settings.max_command_rate_per_sec:
            return SecurityVerdict(
                detected=True,
                attack_type="ABNORMAL_COMMAND_RATE_DOS",
                classification="VERIFIED_SECURITY_VIOLATION",
                severity="HIGH",
                blocked=True,
                description=f"Command flood blocked: {len(recent_cmds)} cmds/sec exceeds limit {settings.max_command_rate_per_sec}/sec.",
                evidence={"rate_per_sec": len(recent_cmds), "cmd": cmd, "session_id": session_id},
                requires_shutdown=True,
            )

        # 2. Authentication check
        if token != settings.operator_session_token:
            return SecurityVerdict(
                detected=True,
                attack_type="UNAUTHORIZED_CONTROL_REQUEST",
                classification="VERIFIED_SECURITY_VIOLATION",
                severity="CRITICAL",
                blocked=True,
                description=f"Unauthorized control request '{cmd}' rejected: invalid session token.",
                evidence={"cmd": cmd, "session_id": session_id, "cmd_id": cmd_id},
                requires_shutdown=True,
            )

        # 3. HMAC integrity check if signature provided (or enforce when flagged)
        if signature is not None:
            expected_sig = self.sign_command(cmd_id, cmd, int(seq or 0), session_id)
            if not hmac.compare_digest(str(signature), expected_sig):
                return SecurityVerdict(
                    detected=True,
                    attack_type="COMMAND_MANIPULATION",
                    classification="VERIFIED_SECURITY_VIOLATION",
                    severity="CRITICAL",
                    blocked=True,
                    description=f"HMAC signature mismatch on command '{cmd}' (possible MiTM tampering).",
                    evidence={"cmd": cmd, "cmd_id": cmd_id, "session_id": session_id},
                    requires_shutdown=True,
                )

        # 4. Command allowlist
        if cmd not in self.ALLOWLISTED_COMMANDS:
            return SecurityVerdict(
                detected=True,
                attack_type="COMMAND_MANIPULATION",
                classification="VERIFIED_SECURITY_VIOLATION",
                severity="HIGH",
                blocked=True,
                description=f"Non-allowlisted command '{cmd}' rejected before hardware dispatch.",
                evidence={"cmd": cmd, "session_id": session_id},
                requires_shutdown=False,
            )

        # 5. Replay / stale sequence detection
        if cmd_id in self._seen_cmd_ids:
            return SecurityVerdict(
                detected=True,
                attack_type="REPLAY_ATTEMPT",
                classification="VERIFIED_SECURITY_VIOLATION",
                severity="HIGH",
                blocked=True,
                description=f"Duplicate cmd_id '{cmd_id}' rejected (replay attempt).",
                evidence={"cmd_id": cmd_id, "cmd": cmd, "seq": seq},
                requires_shutdown=True,
            )

        if seq is not None:
            seq_num = int(seq)
            last_seq = self._last_cmd_seq_by_session.get(session_id, 0)
            if seq_num <= last_seq:
                return SecurityVerdict(
                    detected=True,
                    attack_type="REPLAY_ATTEMPT",
                    classification="VERIFIED_SECURITY_VIOLATION",
                    severity="HIGH",
                    blocked=True,
                    description=f"Stale sequence {seq_num} <= last seen {last_seq} for session '{session_id}'.",
                    evidence={"seq": seq_num, "last_seq": last_seq, "cmd": cmd},
                    requires_shutdown=True,
                )
            self._last_cmd_seq_by_session[session_id] = seq_num

        # 6. Unsafe parameter manipulation check
        if cmd in ("START_MOTOR", "SET_SPEED"):
            rpm = float(params.get("target_rpm", 0))
            if rpm > settings.max_safe_rpm * 1.25 or rpm < 0:
                return SecurityVerdict(
                    detected=True,
                    attack_type="COMMAND_MANIPULATION",
                    classification="VERIFIED_SECURITY_VIOLATION",
                    severity="HIGH",
                    blocked=True,
                    description=f"Unsafe speed payload ({rpm} RPM) exceeds physical safety envelope.",
                    evidence={"cmd": cmd, "target_rpm": rpm, "max_safe_rpm": settings.max_safe_rpm},
                    requires_shutdown=True,
                )

        self._seen_cmd_ids.append(cmd_id)
        return SecurityVerdict(
            detected=False,
            attack_type="NONE",
            classification="NORMAL",
            severity="NONE",
            blocked=False,
            description="Command authenticated and verified.",
            evidence={"cmd_id": cmd_id, "cmd": cmd, "seq": seq},
            requires_shutdown=False,
        )

    def inspect_telemetry(
        self,
        telemetry: Dict[str, Any],
        is_simulated_attack: Optional[str] = None,
        source_mode: str = "HARDWARE",
    ) -> SecurityVerdict:
        now = time.time()
        self._telemetry_timestamps.append(now)
        self._last_telemetry_rx = now

        # Explicit cyber simulation vector handling (same pipeline, strictly isolated)
        if is_simulated_attack:
            attack_map = {
                "unauthorized_command": (
                    "UNAUTHORIZED_CONTROL_REQUEST",
                    "VERIFIED_SECURITY_VIOLATION",
                    "CRITICAL",
                    "Simulated unauthenticated START_MOTOR command intercepted and blocked before BTS7960 execution.",
                ),
                "command_manipulation": (
                    "COMMAND_MANIPULATION",
                    "VERIFIED_SECURITY_VIOLATION",
                    "CRITICAL",
                    "Simulated command payload tampering (HMAC mismatch & over-speed RPM=420) blocked.",
                ),
                "false_data_injection": (
                    "FALSE_DATA_INJECTION",
                    "SUSPECTED_ATTACK",
                    "CRITICAL",
                    "False Data Injection detected: telemetry speed/PWM values contradict motor driver state and sequence continuity.",
                ),
                "replay_attempt": (
                    "REPLAY_ATTEMPT",
                    "VERIFIED_SECURITY_VIOLATION",
                    "HIGH",
                    "Stale sequence number replay packet detected and rejected by anti-replay filter.",
                ),
                "dos_flood": (
                    "ABNORMAL_COMMUNICATION_RATE",
                    "SUSPECTED_ATTACK",
                    "HIGH",
                    "Abnormal packet flood (>25 Hz burst) detected on telemetry/control channel.",
                ),
                "heartbeat_loss": (
                    "HEARTBEAT_LOSS",
                    "COMM_FAILURE",
                    "HIGH",
                    "Communication heartbeat lost (>5.0s). Distinguished as communication failure unless paired with intrusion indicators.",
                ),
            }
            if is_simulated_attack in attack_map:
                atype, cls, sev, desc = attack_map[is_simulated_attack]
                return SecurityVerdict(
                    detected=True,
                    attack_type=atype,
                    classification=cls,
                    severity=sev,
                    blocked=True,
                    description=desc,
                    evidence={
                        "sequence": telemetry.get("sequence"),
                        "heartbeat_age_ms": telemetry.get("heartbeat_age_ms"),
                        "commanded_rpm": telemetry.get("commanded_rpm"),
                        "actual_rpm": telemetry.get("actual_rpm"),
                        "pwm_duty": telemetry.get("pwm_duty"),
                    },
                    requires_shutdown=True,
                )

        # 1. Telemetry packet rate DoS check
        recent = [t for t in self._telemetry_timestamps if now - t <= 1.0]
        if len(recent) > settings.max_telemetry_rate_hz:
            return SecurityVerdict(
                detected=True,
                attack_type="ABNORMAL_COMMUNICATION_RATE",
                classification="SUSPECTED_ATTACK",
                severity="HIGH",
                blocked=True,
                description=f"Abnormal telemetry burst rate ({len(recent)} Hz > {settings.max_telemetry_rate_hz} Hz threshold).",
                evidence={"observed_hz": len(recent), "threshold_hz": settings.max_telemetry_rate_hz},
                requires_shutdown=False,
            )

        # 2. Sequence replay / jump detection on telemetry (isolated per source_mode so SIMULATION 1000+ never collides with HARDWARE 1..N)
        mode_key = str(telemetry.get("source_mode") or source_mode or "HARDWARE").upper()
        seq = telemetry.get("sequence")
        if seq is not None:
            seq_int = int(seq)
            prev_seq = self._last_telemetry_seq_by_mode.get(mode_key)
            if prev_seq is not None and seq_int <= prev_seq:
                # Small counter (<=5) or sharp reset after a longer run is a microcontroller reboot/reconnect, not replay
                is_reboot_reset = seq_int <= 5 or (mode_key == "HARDWARE" and prev_seq > 20 and seq_int <= 10)
                if not is_reboot_reset:
                    return SecurityVerdict(
                        detected=True,
                        attack_type="REPLAY_ATTEMPT",
                        classification="VERIFIED_SECURITY_VIOLATION",
                        severity="HIGH",
                        blocked=True,
                        description=f"Telemetry sequence rollback ({seq_int} <= {prev_seq}) indicates packet replay.",
                        evidence={"sequence": seq_int, "previous_sequence": prev_seq, "source_mode": mode_key},
                        requires_shutdown=True,
                    )
            self._last_telemetry_seq_by_mode[mode_key] = seq_int
            self._last_telemetry_seq = seq_int

        # 3. Heartbeat timeout check (ONLY enforced when NOT in STANDALONE mode;
        # STANDALONE motor operation intentionally runs independently of website/backend heartbeats)
        op_mode = str(telemetry.get("operating_mode") or "").upper()
        if op_mode != "STANDALONE":
            hb_age = float(telemetry.get("heartbeat_age_ms", 0.0) or 0.0)
            if hb_age > settings.heartbeat_timeout_sec * 1000.0:
                return SecurityVerdict(
                    detected=True,
                    attack_type="HEARTBEAT_LOSS",
                    classification="COMM_FAILURE",
                    severity="HIGH",
                    blocked=True,
                    description=f"ESP32 heartbeat age ({hb_age:.0f} ms) exceeded timeout ({settings.heartbeat_timeout_sec*1000:.0f} ms).",
                    evidence={"heartbeat_age_ms": hb_age},
                    requires_shutdown=True,
                )

        # 4. False Data Injection (FDI) cross-check: physical impossibility with spoofed status
        cmd_rpm = float(telemetry.get("commanded_rpm", 0.0) or 0.0)
        act_rpm = float(telemetry.get("actual_rpm", 0.0) or 0.0)
        pwm_duty = int(telemetry.get("pwm_duty", 0) or 0)
        motor_status = str(telemetry.get("motor_status", "STOPPED"))

        if motor_status == "STOPPED" and act_rpm > 30.0 and cmd_rpm == 0.0:
            return SecurityVerdict(
                detected=True,
                attack_type="FALSE_DATA_INJECTION",
                classification="SUSPECTED_ATTACK",
                severity="HIGH",
                blocked=True,
                description="Telemetry reports high shaft RPM while motor driver is STOPPED and commanded RPM=0.",
                evidence={"motor_status": motor_status, "actual_rpm": act_rpm, "commanded_rpm": cmd_rpm},
                requires_shutdown=True,
            )

        if pwm_duty == 0 and act_rpm > 30.0 and cmd_rpm == 0.0:
            return SecurityVerdict(
                detected=True,
                attack_type="FALSE_DATA_INJECTION",
                classification="SUSPECTED_ATTACK",
                severity="HIGH",
                blocked=True,
                description="Telemetry reports high shaft RPM while PWM duty is 0% and commanded RPM=0.",
                evidence={"pwm_duty": pwm_duty, "actual_rpm": act_rpm, "commanded_rpm": cmd_rpm},
                requires_shutdown=True,
            )

        return SecurityVerdict(
            detected=False,
            attack_type="NONE",
            classification="NORMAL",
            severity="NONE",
            blocked=False,
            description="Telemetry integrity and communication timing nominal.",
            evidence={},
            requires_shutdown=False,
        )
