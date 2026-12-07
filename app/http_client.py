import time
from typing import Any

import httpx


class ApiError(Exception):
    def __init__(self, message: str, status_code: int | None = None, classification: str = "permanent"):
        super().__init__(message)
        self.status_code = status_code
        self.classification = classification


class RetryableApiError(ApiError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message, status_code=status_code, classification="retryable")


class PermanentApiError(ApiError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message, status_code=status_code, classification="permanent")


def request_with_retry(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json: Any = None,
    data: dict[str, Any] | None = None,
    auth: tuple[str, str] | None = None,
    max_attempts: int = 4,
    timeout: float = 15.0,
    transport: httpx.BaseTransport | None = None,
    sleep_fn=time.sleep,
) -> tuple[httpx.Response, int]:
    """Execute HTTP request with 429 Retry-After, bounded exponential backoff, and error classification."""
    client_kwargs: dict[str, Any] = {"timeout": timeout}
    if transport is not None:
        client_kwargs["transport"] = transport

    retries = 0
    last_exc: Exception | None = None
    with httpx.Client(**client_kwargs) as client:
        for attempt in range(max_attempts):
            try:
                resp = client.request(method, url, headers=headers, params=params, json=json, data=data, auth=auth)
                if 200 <= resp.status_code < 300:
                    return resp, retries
                if resp.status_code == 429:
                    if attempt == max_attempts - 1:
                        raise RetryableApiError("Rate limit exceeded (HTTP 429)", status_code=429)
                    ra = resp.headers.get("retry-after")
                    delay = min(max(float(ra), 0.1), 60.0) if ra and ra.replace(".", "", 1).isdigit() else min(1.0 * (2**attempt), 30.0)
                    retries += 1
                    sleep_fn(delay)
                    continue
                if resp.status_code >= 500:
                    if attempt == max_attempts - 1:
                        raise RetryableApiError(f"Upstream server error HTTP {resp.status_code}", status_code=resp.status_code)
                    retries += 1
                    sleep_fn(min(0.5 * (2**attempt), 15.0))
                    continue
                raise PermanentApiError(f"Permanent API error HTTP {resp.status_code}", status_code=resp.status_code)
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                last_exc = exc
                if attempt == max_attempts - 1:
                    raise RetryableApiError(f"Network error: {exc}") from exc
                retries += 1
                sleep_fn(min(0.5 * (2**attempt), 15.0))

    raise RetryableApiError(f"Request failed after retries: {last_exc}")
