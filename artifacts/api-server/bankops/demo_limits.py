"""Single-process usage limits for the shared public portfolio demo."""
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from math import ceil
from threading import Lock
import time


VISITOR_INVESTIGATIONS_PER_HOUR = 10
VISITOR_INVESTIGATION_WINDOW_SECONDS = 60 * 60
VISITOR_BATCH_COOLDOWN_SECONDS = 30 * 60
GLOBAL_BATCH_COOLDOWN_SECONDS = 10 * 60
VISITOR_RESET_COOLDOWN_SECONDS = 2 * 60
GLOBAL_DAILY_INVESTIGATION_LIMIT = 300


class DemoLimitReached(Exception):
    def __init__(self, message: str, retry_after_seconds: int):
        super().__init__(message)
        self.message = message
        self.retry_after_seconds = max(1, int(retry_after_seconds))


_lock = Lock()
_investigation_starts: dict[str, deque[float]] = defaultdict(deque)
_batch_started_by_visitor: dict[str, float] = {}
_last_global_batch: float | None = None
_last_reset_by_visitor: dict[str, float] = {}
_daily_count = 0
_daily_date = datetime.now(timezone.utc).date()


def visitor_ip(request) -> str:
    """Use the first proxy-forwarded address, falling back to the direct peer."""
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",", 1)[0].strip()
    if first:
        return first
    client = getattr(request, "client", None)
    return getattr(client, "host", None) or "unknown"


def _duration_text(seconds: int) -> str:
    minutes = ceil(max(1, seconds) / 60)
    if minutes <= 1:
        return "in less than a minute"
    return f"in {minutes} minutes"


def _refresh_daily_count_locked() -> None:
    global _daily_count, _daily_date
    today = datetime.now(timezone.utc).date()
    if today != _daily_date:
        _daily_count = 0
        _daily_date = today


def _seconds_until_utc_midnight() -> int:
    now_utc = datetime.now(timezone.utc)
    next_day = now_utc.date() + timedelta(days=1)
    midnight = datetime.combine(next_day, datetime.min.time(), tzinfo=timezone.utc)
    return max(1, ceil((midnight - now_utc).total_seconds()))


def _enforce_daily_cap_locked(count: int) -> None:
    _refresh_daily_count_locked()
    if _daily_count + count > GLOBAL_DAILY_INVESTIGATION_LIMIT:
        seconds = _seconds_until_utc_midnight()
        noun = "investigation" if GLOBAL_DAILY_INVESTIGATION_LIMIT == 1 else "investigations"
        raise DemoLimitReached(
            "Demo limit reached: "
            f"{GLOBAL_DAILY_INVESTIGATION_LIMIT} {noun} "
            f"{'has' if GLOBAL_DAILY_INVESTIGATION_LIMIT == 1 else 'have'} been started today. "
            "Try again after UTC midnight.",
            seconds,
        )


def consume_investigation(visitor: str) -> None:
    """Count one new single-case investigation or raise before its DB transaction commits."""
    global _daily_count
    now = time.monotonic()
    with _lock:
        starts = _investigation_starts[visitor]
        while starts and now - starts[0] >= VISITOR_INVESTIGATION_WINDOW_SECONDS:
            starts.popleft()
        if len(starts) >= VISITOR_INVESTIGATIONS_PER_HOUR:
            retry = ceil(VISITOR_INVESTIGATION_WINDOW_SECONDS - (now - starts[0]))
            noun = "investigation" if VISITOR_INVESTIGATIONS_PER_HOUR == 1 else "investigations"
            raise DemoLimitReached(
                "Demo limit reached: you can start "
                f"{VISITOR_INVESTIGATIONS_PER_HOUR} {noun} per hour. "
                f"Try again {_duration_text(retry)}.",
                retry,
            )
        _enforce_daily_cap_locked(1)
        starts.append(now)
        _daily_count += 1


def _batch_remaining_locked(visitor: str, now: float) -> tuple[int, bool]:
    visitor_last = _batch_started_by_visitor.get(visitor)
    visitor_remaining = max(
        0,
        ceil(VISITOR_BATCH_COOLDOWN_SECONDS - (now - visitor_last)),
    ) if visitor_last is not None else 0
    global_remaining = max(
        0,
        ceil(GLOBAL_BATCH_COOLDOWN_SECONDS - (now - _last_global_batch)),
    ) if _last_global_batch is not None else 0
    return max(visitor_remaining, global_remaining), visitor_remaining >= global_remaining


def batch_cooldown_remaining_seconds(visitor: str) -> int:
    with _lock:
        remaining, _ = _batch_remaining_locked(visitor, time.monotonic())
        return remaining


def ensure_batch_available(visitor: str) -> None:
    with _lock:
        remaining, visitor_limited = _batch_remaining_locked(visitor, time.monotonic())
        if remaining:
            if visitor_limited:
                message = (
                    "Demo limit reached: you can run Investigate all open once every "
                    f"{VISITOR_BATCH_COOLDOWN_SECONDS // 60} minutes. Try again "
                )
            else:
                message = (
                    "Demo limit reached: Investigate all open has a shared "
                    f"{GLOBAL_BATCH_COOLDOWN_SECONDS // 60}-minute cooldown. Try again "
                )
            raise DemoLimitReached(message + f"{_duration_text(remaining)}.", remaining)


def consume_batch(visitor: str, count: int) -> None:
    """Record an accepted non-empty batch and count every new investigation it starts."""
    global _daily_count, _last_global_batch
    if count <= 0:
        return
    now = time.monotonic()
    with _lock:
        remaining, visitor_limited = _batch_remaining_locked(visitor, now)
        if remaining:
            if visitor_limited:
                message = (
                    "Demo limit reached: you can run Investigate all open once every "
                    f"{VISITOR_BATCH_COOLDOWN_SECONDS // 60} minutes. Try again "
                )
            else:
                message = (
                    "Demo limit reached: Investigate all open has a shared "
                    f"{GLOBAL_BATCH_COOLDOWN_SECONDS // 60}-minute cooldown. Try again "
                )
            raise DemoLimitReached(message + f"{_duration_text(remaining)}.", remaining)
        _enforce_daily_cap_locked(count)
        _batch_started_by_visitor[visitor] = now
        _last_global_batch = now
        _daily_count += count


def ensure_reset_available(visitor: str) -> None:
    with _lock:
        last = _last_reset_by_visitor.get(visitor)
        if last is None:
            return
        remaining = max(
            0,
            ceil(VISITOR_RESET_COOLDOWN_SECONDS - (time.monotonic() - last)),
        )
        if remaining:
            raise DemoLimitReached(
                "Demo limit reached: you can reset the demo once every "
                f"{VISITOR_RESET_COOLDOWN_SECONDS // 60} minutes. "
                f"Try again {_duration_text(remaining)}.",
                remaining,
            )


def record_reset(visitor: str) -> None:
    with _lock:
        _last_reset_by_visitor[visitor] = time.monotonic()


def reset_for_tests() -> None:
    """Clear process-local counters so API tests do not share visitor history."""
    global _last_global_batch, _daily_count, _daily_date
    with _lock:
        _investigation_starts.clear()
        _batch_started_by_visitor.clear()
        _last_reset_by_visitor.clear()
        _last_global_batch = None
        _daily_count = 0
        _daily_date = datetime.now(timezone.utc).date()
