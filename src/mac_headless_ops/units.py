"""Byte arithmetic shared by the doctor and the governor.

Binary units (KiB/MiB/GiB/TiB) are used everywhere, because that is what
``vm_stat``, ``df`` and the unified memory sizing of Apple Silicon report.
"""

from __future__ import annotations

import re

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
TIB = 1024 * GIB

_UNITS = {
    "": 1,
    "b": 1,
    "k": KIB,
    "kb": KIB,
    "kib": KIB,
    "m": MIB,
    "mb": MIB,
    "mib": MIB,
    "g": GIB,
    "gb": GIB,
    "gib": GIB,
    "t": TIB,
    "tb": TIB,
    "tib": TIB,
}

_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]*)\s*$")


def parse_size(text: str) -> int:
    """Parse a size such as ``"32"``, ``"512MB"`` or ``"1.5GiB"`` into bytes.

    A bare number is read as bytes. Suffixes are case-insensitive and treated
    as binary multiples (``GB`` means GiB here, matching ``vm_stat`` output).
    """
    match = _SIZE_RE.match(text)
    if not match:
        raise ValueError(f"not a size: {text!r}")
    value = float(match.group(1))
    unit = match.group(2).lower()
    if unit not in _UNITS:
        raise ValueError(f"unknown size unit {match.group(2)!r} in {text!r}")
    return int(round(value * _UNITS[unit]))


def gib(value: float) -> int:
    """Convert gibibytes to bytes."""
    return int(round(value * GIB))


def to_gib(value: int) -> float:
    """Convert bytes to gibibytes."""
    return value / GIB


def human_bytes(value: int) -> str:
    """Format a byte count with a binary unit, e.g. ``'4.85 GiB'``."""
    sign = "-" if value < 0 else ""
    remaining = abs(int(value))
    for unit, size in (("TiB", TIB), ("GiB", GIB), ("MiB", MIB), ("KiB", KIB)):
        if remaining >= size:
            return f"{sign}{remaining / size:.2f} {unit}"
    return f"{sign}{remaining} B"
