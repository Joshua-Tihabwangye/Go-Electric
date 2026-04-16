"""
SHARED UTILITIES (HELPERS)
This file contains small "Helper Functions" that are used in many different 
places throughout the project. 
Instead of writing the same code twice, we put it here and "Import" it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def utcnow() -> datetime:
    """Gets the current time in UTC (Universal Time)."""
    return datetime.now(timezone.utc)


def to_ocpp_datetime(value: datetime | None = None) -> str:
    """
    CONVERT: Python datetime object -> OCPP string format ("2023-10-27T12:00:00Z").
    OCPP requires a very specific text format for dates.
    """
    dt = value or utcnow()
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_ocpp_datetime(value: str | None) -> datetime:
    """
    CONVERT: OCPP string -> Python datetime object.
    We do this so we can perform math on dates or store them in the database.
    """
    if not value:
        return utcnow()
    normalized = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return utcnow()


def to_float(value: Any, default: float = 0.0) -> float:
    """
    SAFE CONVERT: String/None -> Float (Decimal number).
    If the value is broken, it returns 0.0 instead of crashing.
    """
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def to_int(value: Any, default: int = 0) -> int:
    """
    SAFE CONVERT: String/None -> Integer (Whole number).
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
