"""
Small date helpers for Stedi integrations.

We normalize UI dates from the frontend (MM/DD/YYYY or YYYY-MM-DD)
into the YYYYMMDD format that Stedi expects, and format dates back
into MM/DD/YYYY for UI display.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

def normalize_to_yyyymmdd(value: str) -> Optional[str]:
    """
    Convert a UI date string into YYYYMMDD.

    Supports:
    - MM/DD/YYYY (primary UI format)
    - YYYY-MM-DD (ISO-ish)
    - YYYYMMDD (already normalized)
    Returns None if parsing fails.
    """
    if not value:
        return None

    raw = value.strip()
    # Already normalized
    if len(raw) == 8 and raw.isdigit():
        return raw

    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.strftime("%Y%m%d")
        except ValueError:
            continue

    return None


def format_to_mmddyyyy(value: str | None) -> Optional[str]:
    """
    Convert YYYYMMDD into MM/DD/YYYY for UI display.
    Returns None if the input cannot be parsed.
    """
    if not value:
        return None

    raw = value.strip()
    try:
        dt = datetime.strptime(raw, "%Y%m%d")
        return dt.strftime("%m/%d/%Y")
    except ValueError:
        return None


