import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional, Tuple

from backend.config import settings


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def authenticate_credentials(username: str, password: str) -> bool:
    """Verify operator credentials in constant time against configured settings."""
    user_ok = hmac.compare_digest(username.strip(), settings.auth_username)
    pass_ok = hmac.compare_digest(password, settings.auth_password)
    return user_ok and pass_ok


def create_access_token(username: str) -> Tuple[str, int]:
    """Issue an HMAC-SHA256 signed session token and its Unix expiry timestamp."""
    exp = int(time.time()) + max(1, settings.auth_token_ttl_hours) * 3600
    payload = {"sub": username, "role": "Operator", "exp": exp}
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(
        settings.command_hmac_secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    token = f"{payload_b64}.{_b64url_encode(sig)}"
    return token, exp


def verify_access_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Validate token signature and expiry; return decoded claims or None."""
    if not token or "." not in token:
        return None
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            settings.command_hmac_secret.encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(claims.get("exp", 0)) <= int(time.time()):
            return None
        return claims
    except Exception:
        return None
