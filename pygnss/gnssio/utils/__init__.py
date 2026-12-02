"""Explicit physical unit conversions; no implicit scientific normalization."""

from decimal import Decimal

__all__ = ["convert_units"]

_LINEAR = {
    "m": ("length", "1"),
    "mm": ("length", "0.001"),
    "km": ("length", "1000"),
    "cm": ("length", "0.01"),
    "dm": ("length", "0.1"),
    "s": ("time", "1"),
    "ms": ("time", "0.001"),
    "us": ("time", "0.000001"),
    "µs": ("time", "0.000001"),
    "ns": ("time", "0.000000001"),
    "ps": ("time", "0.000000000001"),
    "tecu": ("electron-column", "1"),
    "m/s": ("speed", "1"),
    "dm/s": ("speed", "0.1"),
    "arcsec": ("small-angle", "1"),
    "mas": ("small-angle", "0.001"),
    "cycle": ("phase", "1"),
    "cycles": ("phase", "1"),
}


def convert_units(value, source: str, destination: str) -> Decimal | None:
    """Convert same-dimension units exactly; missing stays None. No phase-to-range inference."""
    if source not in _LINEAR or destination not in _LINEAR:
        raise ValueError(f"unknown unit: {source!r} or {destination!r}")
    source_dim, source_scale = _LINEAR[source]
    dest_dim, dest_scale = _LINEAR[destination]
    if source_dim != dest_dim:
        raise ValueError(f"incompatible units: {source!r} and {destination!r}")
    if value is None:
        return None
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("cannot convert a non-finite value")
    return number * Decimal(source_scale) / Decimal(dest_scale)
