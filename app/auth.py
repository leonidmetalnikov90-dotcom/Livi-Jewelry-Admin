from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, Request, Response

SESSION_COOKIE_NAME = "livi_admin_session"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(val: str) -> bytes:
    padding = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + padding)


def get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    xri = request.headers.get("x-real-ip", "").strip()
    if xri:
        return xri
    return request.client.host if request.client else "unknown"


def is_https_request(request: Request, cookie_secure_override: Optional[bool] = None) -> bool:
    if cookie_secure_override is not None:
        return cookie_secure_override
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    return request.url.scheme == "https"


@dataclass
class AttemptRecord:
    failures: list[float] = field(default_factory=list)
    locked_until: float = 0.0


class LoginRateLimiter:
    """Thread-safe sliding-window brute-force protector."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 15 * 60,
        lockout_seconds: int = 15 * 60,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._records: dict[str, AttemptRecord] = {}
        self._lock = threading.Lock()

    def check_allowed(self, key: str, now: Optional[float] = None) -> int:
        """Returns 0 if allowed, or remaining lockout seconds if blocked."""
        t = time.time() if now is None else now
        with self._lock:
            rec = self._records.get(key)
            if not rec:
                return 0
            if rec.locked_until > t:
                return max(1, int(rec.locked_until - t + 0.999))
            if rec.locked_until and rec.locked_until <= t:
                rec.locked_until = 0.0
                rec.failures = []
            return 0

    def record_failure(self, key: str, now: Optional[float] = None) -> int:
        """Records a failed login attempt. Returns lockout seconds if now locked, else 0."""
        t = time.time() if now is None else now
        with self._lock:
            rec = self._records.setdefault(key, AttemptRecord())
            cutoff = t - self.window_seconds
            rec.failures = [ts for ts in rec.failures if ts > cutoff]
            rec.failures.append(t)
            if len(rec.failures) >= self.max_attempts:
                rec.locked_until = t + self.lockout_seconds
                return self.lockout_seconds
            return 0

    def remaining_attempts(self, key: str, now: Optional[float] = None) -> int:
        t = time.time() if now is None else now
        with self._lock:
            rec = self._records.get(key)
            if not rec:
                return self.max_attempts
            cutoff = t - self.window_seconds
            recent = [ts for ts in rec.failures if ts > cutoff]
            return max(0, self.max_attempts - len(recent))

    def reset(self, key: str) -> None:
        with self._lock:
            self._records.pop(key, None)


class SessionManager:
    """Stateless HMAC-SHA256 HttpOnly session manager bound to ADMIN_PASSWORD."""

    def __init__(
        self,
        admin_password: str,
        secret_file: Path,
        ttl_seconds: int = 30 * 24 * 3600,
    ) -> None:
        self.admin_password = admin_password
        self.secret_file = secret_file
        self.ttl_seconds = ttl_seconds
        self._base_secret = self._load_or_create_secret()

    def _load_or_create_secret(self) -> str:
        env_secret = os.environ.get("SESSION_SECRET", "").strip()
        if env_secret:
            return env_secret
        if self.secret_file.exists():
            val = self.secret_file.read_text(encoding="utf-8").strip()
            if val:
                return val
        self.secret_file.parent.mkdir(parents=True, exist_ok=True)
        new_secret = secrets.token_hex(32)
        self.secret_file.write_text(new_secret, encoding="utf-8")
        try:
            os.chmod(self.secret_file, 0o600)
        except OSError:
            pass
        return new_secret

    def _signing_key(self) -> bytes:
        pw_hash = hashlib.sha256(self.admin_password.encode("utf-8")).hexdigest()
        material = f"{self._base_secret}:{pw_hash}".encode("utf-8")
        return hashlib.sha256(material).digest()

    def verify_password(self, candidate: str) -> bool:
        if not self.admin_password:
            return False
        return hmac.compare_digest(candidate.encode("utf-8"), self.admin_password.encode("utf-8"))

    def create_token(self, now: Optional[float] = None) -> str:
        t = int(time.time() if now is None else now)
        payload = {
            "iat": t,
            "exp": t + self.ttl_seconds,
            "jti": secrets.token_hex(12),
        }
        payload_b64 = _b64url_encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        sig = hmac.new(self._signing_key(), payload_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{payload_b64}.{_b64url_encode(sig)}"

    def verify_token(self, token: Optional[str], now: Optional[float] = None) -> bool:
        if not token or not self.admin_password or "." not in token:
            return False
        try:
            payload_b64, sig_b64 = token.split(".", 1)
            expected_sig = hmac.new(
                self._signing_key(), payload_b64.encode("ascii"), hashlib.sha256
            ).digest()
            got_sig = _b64url_decode(sig_b64)
            if not hmac.compare_digest(expected_sig, got_sig):
                return False
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
            t = int(time.time() if now is None else now)
            return int(payload.get("exp", 0)) > t
        except Exception:
            return False

    def set_session_cookie(
        self,
        response: Response,
        request: Request,
        cookie_secure_override: Optional[bool] = None,
    ) -> None:
        token = self.create_token()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=self.ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=is_https_request(request, cookie_secure_override),
            path="/",
        )

    def clear_session_cookie(
        self,
        response: Response,
        request: Request,
        cookie_secure_override: Optional[bool] = None,
    ) -> None:
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            httponly=True,
            samesite="lax",
            secure=is_https_request(request, cookie_secure_override),
            path="/",
        )

    def require_auth(self, request: Request) -> None:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if not self.verify_token(token):
            raise HTTPException(status_code=401, detail="Требуется авторизация")
