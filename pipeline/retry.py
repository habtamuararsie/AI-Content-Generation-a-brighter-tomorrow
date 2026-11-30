"""Retry helper with exponential backoff and fail-fast auth handling."""

from __future__ import annotations

import json
import random
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

T = TypeVar("T")

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
NON_RETRYABLE_STATUS_CODES = {400, 401, 403, 404, 422}
MAX_RETRY_AFTER_SEC = 60.0

_PERMANENT_QUOTA_BILLING_MARKERS = (
    "insufficient_quota",
    "exceeded your current quota",
    "billing",
    "payment required",
    "payment_required",
    "spending limit",
    "account suspended",
    "daily limit",
    "requestsperday",
    "per_day",
    "perday",
    "monthly limit",
    "monthly quota",
)


class RetryableError(RuntimeError):
    """Raised for transient network/rate-limit failures safe to retry."""

    def __init__(self, message: str, *, retry_after_sec: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_sec = retry_after_sec


class NonRetryableError(RuntimeError):
    """Raised for auth, permission, or malformed input errors (fail fast)."""


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse an HTTP `Retry-After` header (seconds or HTTP-date) into positive seconds."""
    if not header_value:
        return None
    raw = str(header_value).strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return seconds if seconds > 0 else None
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delta = (target - datetime.now(timezone.utc)).total_seconds()
        return round(delta, 3) if delta > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _is_permanent_quota_or_billing(
    message: str,
    provider_status: str | None = None,
    payload: Any = None,
) -> bool:
    """Return True only when explicit billing or daily/hard quota exhaustion evidence exists."""
    parts = [message]
    if provider_status:
        parts.append(provider_status)
    if payload is not None:
        try:
            parts.append(json.dumps(payload) if not isinstance(payload, str) else payload)
        except TypeError:
            parts.append(str(payload))
    combined = " ".join(parts).lower()
    if any(marker in combined for marker in _PERMANENT_QUOTA_BILLING_MARKERS):
        return True
    if '"quota_limit_value": "0"' in combined or '"limit": 0' in combined:
        return True
    return False


def classify_http_status(
    status_code: int,
    message: str,
    *,
    retry_after_sec: float | None = None,
    provider_status: str | None = None,
    payload: Any = None,
) -> RuntimeError:
    """Map an HTTP status code and provider evidence to RetryableError or NonRetryableError."""
    if status_code == 429:
        if _is_permanent_quota_or_billing(message, provider_status=provider_status, payload=payload):
            return NonRetryableError(
                f"Non-retryable HTTP {status_code} (quota/billing exhausted): {message}"
            )
        return RetryableError(
            f"Transient HTTP {status_code}: {message}",
            retry_after_sec=retry_after_sec,
        )

    is_transient_5xx = 500 <= status_code < 600 and status_code not in {501, 505}
    if status_code in RETRYABLE_STATUS_CODES or is_transient_5xx:
        return RetryableError(
            f"Transient HTTP {status_code}: {message}",
            retry_after_sec=retry_after_sec,
        )
    return NonRetryableError(f"Non-retryable HTTP {status_code}: {message}")


def run_with_retry(
    operation: Callable[[], T],
    max_attempts: int = 3,
    base_delay_sec: float = 1.5,
    max_delay_sec: float = 16.0,
    jitter_ratio: float = 0.2,
    sleep_fn: Callable[[float], None] | None = None,
) -> T:
    """Execute `operation` with exponential backoff on transient failures."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")

    active_sleep = time.sleep if sleep_fn is None else sleep_fn
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except NonRetryableError:
            raise
        except (RetryableError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            if attempt >= max_attempts:
                break
            delay = min(base_delay_sec * (2 ** (attempt - 1)), max_delay_sec)
            jitter = delay * jitter_ratio * random.uniform(0.0, 1.0)
            wait_sec = delay + jitter
            retry_after = getattr(exc, "retry_after_sec", None)
            if isinstance(retry_after, (int, float)) and retry_after > 0:
                capped_retry_after = min(float(retry_after), max(max_delay_sec, MAX_RETRY_AFTER_SEC))
                wait_sec = max(wait_sec, capped_retry_after)
            active_sleep(wait_sec)

    assert last_error is not None
    raise last_error
