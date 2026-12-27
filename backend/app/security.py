"""API keys, payload signing and the SSRF guard."""

import hashlib
import hmac
import ipaddress
import secrets
import socket
import time
from urllib.parse import urlparse

API_KEY_PREFIX = "whk_"
SECRET_PREFIX = "whsec_"


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    # API keys are 256-bit random values, so a fast hash is safe (no brute-force risk
    # that would call for bcrypt/argon2) and lets us look tenants up by an indexed hash.
    return hashlib.sha256(key.encode()).hexdigest()


def generate_signing_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def _mac(secret: str, timestamp: int, body: bytes) -> str:
    msg = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def signature_header(secret: str, body: bytes, timestamp: int | None = None) -> str:
    """Stripe-style header: ``t=<unix ts>,v1=<hex hmac-sha256 of "<ts>.<body>">``."""
    ts = int(time.time()) if timestamp is None else timestamp
    return f"t={ts},v1={_mac(secret, ts, body)}"


def verify_signature(
    secret: str, header: str, body: bytes, tolerance: int = 300, now: float | None = None
) -> bool:
    """Receiver-side check. The timestamp is part of the signed message, so a captured
    request cannot be replayed outside the tolerance window."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
        provided = parts["v1"]
    except (KeyError, ValueError):
        return False
    current = time.time() if now is None else now
    if abs(current - ts) > tolerance:
        return False
    return hmac.compare_digest(provided, _mac(secret, ts, body))


def validate_target_url(url: str, allow_private: bool = False) -> None:
    """Reject URLs that could be used to reach internal services (SSRF).

    Called at registration *and* again before every delivery, so DNS that starts
    pointing at a private address later (DNS rebinding) is still caught.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("URL must be http(s) with a hostname")
    if parsed.username or parsed.password:
        raise ValueError("credentials in URL are not allowed")
    if allow_private:
        return
    host = parsed.hostname
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve host {host!r}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError("target resolves to a non-public address")
