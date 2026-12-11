
"""Gateway reliability policy — Parts B and C."""

from __future__ import annotations

import random
import threading
import time


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 3,
    "request_timeout_s": 10.0,

    "max_inflight": 12,
    "tenant_rate_per_s": 9.5,
    "tenant_burst": 13,

    "breaker_failure_threshold": 3,
    "breaker_reset_s": 2.0,
}


# --------------------------------------------------------------------------
# B1 - Retry with exponential backoff and full jitter
# --------------------------------------------------------------------------

def backoff_delay(
    attempt: int,
    retry_after_s: float | None,
    rng: random.Random
) -> float:
    """Calculate retry delay using exponential backoff and full jitter."""

    base = 0.1
    cap = 0.5

    exponential_delay = min(cap, base * (2 ** max(0, attempt - 1)))
    jitter_delay = rng.uniform(0.0, exponential_delay)

    if retry_after_s is not None:
        jitter_delay = max(
            jitter_delay,
            min(max(0.0, retry_after_s), cap)
        )

    return min(jitter_delay, cap)


def is_retryable(status: int) -> bool:
    """Retry transient server errors, but fail fast on quota limits."""

    return status in (502, 503, 504)


# --------------------------------------------------------------------------
# B2 - Circuit breaker
# --------------------------------------------------------------------------

class CircuitBreaker:
    """Thread-safe circuit breaker: closed -> open -> half-open."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s

        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.probe_in_flight = False

        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "closed":
                return True

            if self.state == "open":
                if time.monotonic() - self.opened_at < self.reset_s:
                    return False

                self.state = "half-open"
                self.probe_in_flight = True
                return True

            return False

    def record(self, success: bool) -> None:
        with self.lock:
            if self.state == "half-open":
                self.probe_in_flight = False

                if success:
                    self.state = "closed"
                    self.failures = 0
                else:
                    self.state = "open"
                    self.opened_at = time.monotonic()

                return

            if self.state == "closed":
                if success:
                    self.failures = 0
                else:
                    self.failures += 1

                    if self.failures >= self.failure_threshold:
                        self.state = "open"
                        self.opened_at = time.monotonic()


# --------------------------------------------------------------------------
# C1 - Per-tenant token bucket
# --------------------------------------------------------------------------

class TokenBucket:
    """Thread-safe token bucket rate limiter."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = max(0.0, float(rate_per_s))
        self.burst = max(0, int(burst))

        self.tokens = float(self.burst)
        self.last_refill = time.monotonic()

        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current_time = time.monotonic()
            elapsed = current_time - self.last_refill

            self.tokens = min(
                float(self.burst),
                self.tokens + elapsed * self.rate_per_s
            )

            self.last_refill = current_time

            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True

            return False


# --------------------------------------------------------------------------
# C2 - Admission control / Load shedding
# --------------------------------------------------------------------------

def should_shed(
    inflight: int,
    recent_p95_ttft_ms: float | None
) -> bool:
    """Shed excess load without permanently blocking recovery."""

    # Hard concurrency limit.
    if inflight >= CONFIG["max_inflight"]:
        return True

    # When latency is high, temporarily tighten admission.
    # Still allow requests when concurrency falls below 6.
    if (
        recent_p95_ttft_ms is not None
        and recent_p95_ttft_ms >= 800.0
        and inflight >= 6
    ):
        return True

    return False


# --------------------------------------------------------------------------
# Monotonic clock
# --------------------------------------------------------------------------

def now() -> float:
    return time.monotonic()
