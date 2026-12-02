"""RINEX navigation messages with fixed-grid values in source order and units."""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ...models.time import Epoch
from .base import _NAV_SYSTEMS, Lines, RinexHeader, calendar, number
from .nav_fields import NavigationField, describe_navigation


@dataclass(frozen=True, slots=True)
class NavigationRecord:
    """A broadcast ephemeris, clock/correction message, or opaque future message.

    Time is expressed in the source constellation's RINEX time system. The
    clock and continuation grids preserve source order, native message units,
    and blanks as None; field semantics depend on message family and version.
    Raw lines preserve additional text fields and unrecognized payloads."""

    record_type: str
    source: str
    message_type: str | None
    subtype: str | None
    epoch: Epoch | None
    clock_fields: tuple[float | None, ...]
    orbit_lines: tuple[tuple[float | None, ...], ...]
    raw_lines: tuple[str, ...] = field(default=(), compare=False)
    rinex_version: str | None = field(default=None, kw_only=True, compare=False)

    sto_labels: tuple[str, ...] = ()

    @property
    def named_fields(self) -> tuple[NavigationField, ...]:
        """Return named native-unit fields for supported navigation layouts."""
        return describe_navigation(self)

    @property
    def satellite(self) -> str | None:
        """Return the satellite ID, or None when the source is constellation-wide."""
        return self.source if len(self.source) == 3 else None


def _fields(row: str, start: int, n: int) -> tuple[float | None, ...]:
    if row[start + 19 * n :].strip():
        raise ValueError("unrecognized data after navigation fields")
    return tuple(number(row[start + 19 * i : start + 19 * (i + 1)]) for i in range(n))


def _normalized_prn(prn: str, version: str) -> str:
    """Zero-pad the space-padded satellite fields allowed by legacy layouts."""
    if version == "2.12" and re.fullmatch(r"[EJ] [0-9]", prn):
        return prn[0] + "0" + prn[2]
    if version.startswith("3.") and re.fullmatch(r"J [0-9]", prn):
        return "J0" + prn[2]
    return prn


def _eph(src, message, subtype, rows, *, version, legacy=False, header_line=None):
    first = rows[0]
    prefix = 22 if legacy else 23
    start = 2 if legacy else 3
    short_year = legacy or (version == "2.12" and src[0] == "J")
    epoch = calendar(first[start:prefix].split(), _NAV_SYSTEMS[src[0]], short_year=short_year)
    prefix_id = _normalized_prn(first[:start], version)
    if not legacy and prefix_id != src:
        raise ValueError(f"epoch satellite {prefix_id!r} differs from {src}")
    clock = _fields(first, prefix, 3)
    if any(v is None for v in clock):
        raise ValueError("missing ephemeris clock field")
    indent = 3 if legacy else 4
    if any(row[:indent].strip() for row in rows[1:]):
        raise ValueError("expected fixed-column ephemeris continuation")
    orbits = tuple(_fields(row, indent, 4) for row in rows[1:])
    raw = tuple(rows) if header_line is None else (header_line, *rows)
    return NavigationRecord(
        "EPH", src, message, subtype, epoch, clock, orbits, raw, rinex_version=version
    )


def _iter_legacy(lines: Lines, header: RinexHeader):
    short = header.version[0] == "2"
    for first in lines:
        if not first.strip():
            continue
        try:
            prefixed_v2 = (
                header.version == "2.12" and header.system in {"E", "J"}
                and first[:1] == header.system
            )
            numeric_prn = short and not prefixed_v2
            if numeric_prn:
                if not header.system or header.system not in _NAV_SYSTEMS:
                    raise ValueError("missing RINEX 2 navigation system")
                src = f"{header.system}{int(first[:2]):02d}"
            else:
                src = _normalized_prn(first[:3], header.version)
            if not re.fullmatch(r"[GRECJIS]\d{2}", src):
                raise ValueError(f"invalid ephemeris satellite {src!r}")
            if src[0] == "R":
                count = 4 if Decimal(header.version) >= Decimal("3.05") else 3
            else:
                count = 3 if src[0] == "S" else 7
            rows = [first]
            rows.extend(lines.require("ephemeris continuation") for _ in range(count))
            yield _eph(src, None, None, rows, version=header.version, legacy=numeric_prn)
        except (ValueError, InvalidOperation) as exc:
            raise lines.error(str(exc)) from exc


def _iter_modern(lines: Lines, version: str):
    line = next(lines, None)
    while line is not None:
        if not line.strip():
            line = next(lines, None)
            continue
        try:
            fields = line[1:].split()
            if not line.startswith(">") or len(fields) not in {3, 4}:
                raise ValueError("invalid RINEX 4 navigation message header")
            kind, src, message = fields[:3]
            subtype = fields[3] if len(fields) == 4 else None
            if not re.fullmatch(r"[GRECJIS](\d{2})?", src):
                raise ValueError(f"invalid navigation source {src!r}")
            rows = []
            marker = line
            line = next(lines, None)
            while line is not None and not line.startswith(">"):
                if line.strip():
                    rows.append(line)
                line = next(lines, None)
            if not rows:
                raise ValueError(f"missing payload for {kind}/{message}")
            if kind == "EPH":
                # Legacy and established modern messages for which minimum row
                # counts can be checked. Unlisted variants remain inspectable.
                minimum = {
                    "LNAV": 8,
                    "INAV": 8,
                    "FNAV": 8,
                    "D1": 8,
                    "D2": 8,
                    "FDMA": 5,
                    "SBAS": 4,
                }.get(message, 2)
                if len(src) != 3 or len(rows) < minimum:
                    raise ValueError(f"truncated or invalid EPH {src}/{message}")
                yield _eph(src, message, subtype, rows, version=version, header_line=marker)
            elif kind in {"STO", "EOP", "ION"}:
                if (kind, src[0], message, subtype) == ("ION", "R", "LXOC", None):
                    if len(rows) != 1:
                        raise ValueError("GLONASS LXOC ION requires one payload line")
                elif len(rows) < {"STO": 2, "EOP": 3, "ION": 2}[kind]:
                    raise ValueError(f"truncated {kind} payload")
                system = _NAV_SYSTEMS[src[0]]
                fields0 = rows[0][:23].split()
                epoch = calendar(fields0, system)
                # STO has text time-system fields in row 0, preserved verbatim.
                values0 = () if kind == "STO" else _fields(rows[0], 23, 3)
                other = tuple(_fields(row, 4, 4) for row in rows[1:])
                yield NavigationRecord(
                    kind, src, message, subtype, epoch, values0, other, (marker, *rows),
                    rinex_version=version,
                    sto_labels=tuple(rows[0][i:i + 19].strip() for i in (23, 42, 61))
                    if kind == "STO" else (),
                )
            else:
                yield NavigationRecord(
                    kind, src, message, subtype, None, (), (), (marker, *rows),
                    rinex_version=version,
                )
        except (ValueError, InvalidOperation) as exc:
            raise lines.error(str(exc)) from exc


def iter_navigation(lines: Lines, header: RinexHeader):
    """Yield raw-and-typed navigation messages using their version's framing."""
    if header.version[0] == "4":
        yield from _iter_modern(lines, header.version)
    else:
        yield from _iter_legacy(lines, header)
