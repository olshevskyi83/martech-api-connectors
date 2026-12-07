import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from threading import Lock

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.config import get_settings

security = HTTPBasic(auto_error=False)
_rate_lock = Lock()
_failed_attempts: dict[str, list[float]] = defaultdict(list)
_MAX_ATTEMPTS = 10
_WINDOW_SECONDS = 60.0


def reset_auth_rate_limit() -> None:
    with _rate_lock:
        _failed_attempts.clear()


def _check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    with _rate_lock:
        recent = [t for t in _failed_attempts[client_ip] if now - t < _WINDOW_SECONDS]
        _failed_attempts[client_ip] = recent
        if len(recent) >= _MAX_ATTEMPTS:
            retry_after = max(1, int(_WINDOW_SECONDS - (now - recent[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many authentication attempts",
                headers={"Retry-After": str(retry_after)},
            )


def _record_failure(client_ip: str) -> None:
    with _rate_lock:
        _failed_attempts[client_ip].append(time.monotonic())


def require_admin(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
) -> str:
    settings = get_settings()
    if not settings.admin_username or not settings.admin_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin authentication is not configured",
        )

    client_ip = request.client.host if request.client else "unknown"
    _check_rate_limit(client_ip)

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Basic"},
        )

    user_ok = secrets.compare_digest(credentials.username.encode("utf-8"), settings.admin_username.encode("utf-8"))
    pass_ok = secrets.compare_digest(credentials.password.encode("utf-8"), settings.admin_password.encode("utf-8"))
    if not (user_ok and pass_ok):
        _record_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )

    return credentials.username


def create_oauth_state(provider: str, workspace_slug: str) -> str:
    key = (get_settings().token_encryption_key or get_settings().admin_password or "dev-state").encode("utf-8")
    nonce = secrets.token_hex(8)
    ts = str(int(time.time()))
    payload = f"{provider}:{workspace_slug}:{ts}:{nonce}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    return f"{payload}:{sig}"


def verify_oauth_state(state: str, expected_provider: str, max_age_seconds: int = 600) -> tuple[str, str]:
    key = (get_settings().token_encryption_key or get_settings().admin_password or "dev-state").encode("utf-8")
    parts = state.split(":")
    if len(parts) != 5:
        raise ValueError("Malformed OAuth state")
    provider, workspace_slug, ts_str, nonce, sig = parts
    if provider != expected_provider:
        raise ValueError("OAuth state provider mismatch")
    payload = f"{provider}:{workspace_slug}:{ts_str}:{nonce}"
    expected_sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    if not secrets.compare_digest(sig, expected_sig):
        raise ValueError("Invalid OAuth state signature")
    if time.time() - int(ts_str) > max_age_seconds:
        raise ValueError("Expired OAuth state")
    return provider, workspace_slug
