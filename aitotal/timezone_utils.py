"""Module 1 — Strict US Eastern Timezone management.

**Iron rule**: All timestamps, scheduling checks, and date comparisons MUST use ET.
Never use ``datetime.now()`` directly — always call ``get_et_now()``.

Handles EST (UTC-5) ↔ EDT (UTC-4) DST transitions automatically via ``pytz``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytz

_logger = logging.getLogger("aitotal.tz")

# ===========================================================================
# Lock the Eastern timezone ONCE at module level
# ===========================================================================

EASTERN = pytz.timezone("America/New_York")
"""The one and only timezone used for all time-sensitive logic."""

# US stock market holidays (month, day) — expand as needed
# These are days NYSE/Nasdaq are closed regardless of weekday.
_MARKET_HOLIDAYS: set[tuple[int, int]] = {
    (1, 1),    # New Year's Day
    (7, 4),    # Independence Day
    (12, 25),  # Christmas Day
}

# ---------------------------------------------------------------------------
# Core time helpers
# ---------------------------------------------------------------------------


def get_et_now() -> datetime:
    """Return **current wall-clock time in US Eastern Timezone**.

    This is the ONLY function allowed to produce "now" in the codebase.
    """
    return datetime.now(pytz.utc).astimezone(EASTERN)


def to_et(dt: datetime) -> datetime:
    """Convert any timezone-aware datetime to Eastern Time."""
    if dt.tzinfo is None:
        raise ValueError("to_et() requires a timezone-aware datetime, got naive")
    return dt.astimezone(EASTERN)


def et_now_iso() -> str:
    """Current ET time as ISO-8601 string with timezone offset."""
    return get_et_now().isoformat(timespec="seconds")


def et_date_str() -> str:
    """Current ET date as ``YYYY-MM-DD`` string."""
    return get_et_now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# Trading calendar
# ---------------------------------------------------------------------------


def _is_weekend(dt: datetime) -> bool:
    """Saturday (5) or Sunday (6)."""
    return dt.weekday() >= 5


def _is_fixed_holiday(dt: datetime) -> bool:
    """Check against the hard-coded holiday set."""
    return (dt.month, dt.day) in _MARKET_HOLIDAYS


def is_trading_day(dt: datetime | None = None) -> bool:
    """Return True if *dt* (default: ET now) falls on a US stock trading day.

    Covers weekends and major fixed-date holidays. Does NOT attempt to handle
    floating holidays (Good Friday, Thanksgiving, etc.) — extend
    ``_MARKET_HOLIDAYS`` as needed.
    """
    et = to_et(dt) if dt else get_et_now()
    if _is_weekend(et):
        return False
    if _is_fixed_holiday(et):
        return False
    return True


# ---------------------------------------------------------------------------
# Execution window checks
# ---------------------------------------------------------------------------


def is_prediction_window(dt: datetime | None = None) -> bool:
    """True if *dt* is within a **prediction window** (08:00–09:25 or 16:15–16:30 ET)."""
    et = to_et(dt) if dt else get_et_now()
    t = et.hour * 60 + et.minute
    return (8 * 60 <= t <= 9 * 60 + 25) or (16 * 60 + 15 <= t <= 16 * 60 + 30)


def is_verification_window(dt: datetime | None = None) -> bool:
    """True if *dt* is within the **post-open verification window** (09:35–09:50 ET)."""
    et = to_et(dt) if dt else get_et_now()
    t = et.hour * 60 + et.minute
    return 9 * 60 + 35 <= t <= 9 * 60 + 50  # 09:35–09:50


def is_extended_prediction_window(dt: datetime | None = None) -> bool:
    """Relaxed check — 07:30–09:25 or 16:05–17:30 ET."""
    et = to_et(dt) if dt else get_et_now()
    t = et.hour * 60 + et.minute
    return (7 * 60 + 30 <= t <= 9 * 60 + 25) or (16 * 60 + 5 <= t <= 17 * 60 + 30)


def is_extended_verification_window(dt: datetime | None = None) -> bool:
    """Relaxed check — 09:30–10:15 ET (for manual runs + scheduling tolerance)."""
    et = to_et(dt) if dt else get_et_now()
    t = et.hour * 60 + et.minute
    return 9 * 60 + 30 <= t <= 10 * 60 + 15


# ---------------------------------------------------------------------------
# Convenience
# ---------------------------------------------------------------------------


def describe_now() -> str:
    """One-line diagnostic describing the current ET state."""
    now = get_et_now()
    tz_name = now.tzname()  # "EST" or "EDT"
    utc_offset = now.strftime("%z")
    parts = [
        f"ET now: {now.isoformat(timespec='seconds')}",
        f"zone={tz_name}",
        f"offset={utc_offset}",
        f"trading_day={'yes' if is_trading_day(now) else 'no'}",
        f"weekday={now.strftime('%A')}",
    ]
    if is_prediction_window(now):
        parts.append("window=predict")
    elif is_verification_window(now):
        parts.append("window=verify")
    else:
        parts.append("window=none")
    return " | ".join(parts)


def format_et(dt: datetime) -> str:
    """Pretty-print a datetime in ET, e.g. ``2026-06-05 16:20 EDT``."""
    et = to_et(dt)
    tz_name = et.tzname() or ""
    return et.strftime(f"%Y-%m-%d %H:%M {tz_name}")
