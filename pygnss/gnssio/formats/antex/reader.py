"""ANTEX calibrated antenna patterns; native units and axis ordering."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from math import isfinite
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem
from ..preserved import capture_lines

Field = tuple[str, str]
AngleGrid = tuple[Decimal, Decimal, Decimal]


@dataclass(frozen=True, slots=True)
class AntexHeader:
    """Declared version, legacy system and reference antenna, and raw header records.

    Version 2.0 has no file-level system declaration; it is recorded as None.
    """

    version: str
    system: str | None
    pcv_type: str | None
    reference_antenna: str | None
    reference_serial: str | None
    records: tuple[Field, ...]


@dataclass(frozen=True, slots=True)
class PatternRow:
    """Values along the off-boresight grid at one azimuth in degrees.

    An absent azimuth identifies a NOAZI row. Missing version 2.0 values are
    None; other values are in the enclosing pattern's native unit.
    """

    azimuth_deg: Decimal | None
    values: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class AntennaPattern:
    """One pattern for one or more band identifiers.

    Offsets and values are in native order and units, not converted between
    1.4 NEU and 2.0 antenna-frame XYZ. ANTEX 1.4 labels satellite offsets
    NORTH / EAST / UP as well, although their axes are body-frame X/Y/Z.
    """

    kind: str
    bands: tuple[str, ...]
    offset: tuple[float | None, ...] | None
    offset_label: str | None
    rows: tuple[PatternRow, ...]
    records: tuple[Field, ...]

    @property
    def unit(self) -> str:
        """Return dB for gain patterns and mm for phase, phase RMS, and code."""
        return "dB" if self.kind == "GAIN" else "mm"


@dataclass(frozen=True, slots=True)
class Calibration:
    """Calibration method, source, GPS validity interval, and frequency patterns.

    The angular grid is the lower limit, upper limit, and step in degrees.
    Missing validity endpoints and optional metadata are represented by None.
    """

    kind: str
    method: str | None
    agency: str | None
    sample_count: int | None
    date: str | None
    valid_from: Epoch | None
    valid_until: Epoch | None
    azimuth_step_deg: Decimal
    zenith_grid_deg: AngleGrid
    patterns: tuple[AntennaPattern, ...]
    records: tuple[Field, ...]


@dataclass(frozen=True, slots=True)
class Antenna:
    """Source antenna identity and its calibration records.

    Legacy satellite records may include PRN, SVN and COSPAR identifiers.
    Version 2.0 names satellites by SVN and identifies the origin as COM or ARP.
    Identifiers not present in the original are None.
    """

    name: str
    serial: str | None
    prn: str | None
    svn: str | None
    cospar: str | None
    is_satellite: bool
    origin: str | None
    calibrations: tuple[Calibration, ...]
    records: tuple[Field, ...]


@dataclass(frozen=True, slots=True)
class AntexData:
    """Collection of all antennas, header metadata, and noncalibration records."""

    version: str
    header: AntexHeader
    antennas: tuple[Antenna, ...]
    extra_records: tuple[Field, ...] = ()
    source_lines: tuple[str, ...] = field(default=(), compare=False, repr=False)


_STARTS_V1 = {"START OF FREQUENCY": "PHASE", "START OF FREQ RMS": "PHASE_RMS"}
_STARTS_V2 = {f"START OF {s}": s for s in ("PHASE", "CODE", "GAIN")}
_ENDS = {
    "PHASE": "END OF PHASE",
    "CODE": "END OF CODE",
    "GAIN": "END OF GAIN",
    "PHASE_RMS": "END OF FREQ RMS",
}
_OFFSET_LABELS = {"NORTH / EAST / UP", "X / Y / Z", "OFFSET"}


def _line(line: str) -> Field:
    s = line.rstrip("\r\n")
    return s[60:].strip(), s[:60]


def _epoch(data: str | None) -> Epoch | None:
    if data is None:
        return None
    items = data.split()
    if len(items) != 6:
        raise ParseError("ANTEX validity epoch must have six fields")
    return Epoch(*map(int, items[:5]), Decimal(items[5]), TimeSystem.GPS)


def _val(s: str) -> float | None:
    if not s.strip():
        return None
    value = float(s)
    if not isfinite(value):
        raise ParseError("nonfinite ANTEX calibration value")
    return value


def _grid(data: str) -> AngleGrid:
    return tuple(Decimal(data[i : i + 6]) for i in (2, 8, 14))


def _width(g: AngleGrid) -> int:
    lower, upper, step = g
    if upper == lower:
        return 1
    if not step or upper < lower or step < 0:
        raise ParseError("invalid ANTEX off-boresight grid")
    n = (upper - lower) / step
    if n != n.to_integral_value() or n > 10000:
        raise ParseError("invalid ANTEX off-boresight step")
    return int(n) + 1


def read_header(lines: Iterator[str]) -> AntexHeader:
    """Consume the file header without reading calibrations."""
    try:
        label, data = _line(next(lines))
        if label not in {"ANTEX VERSION", "ANTEX VERSION / SYST"}:
            raise ParseError("missing ANTEX version")
        version = data[:8].strip()
        if version not in ("1.4", "2.0"):
            raise UnsupportedFormatError(f"unsupported ANTEX version {version!r}")
        if (version == "1.4") != (label == "ANTEX VERSION / SYST"):
            raise ParseError("ANTEX version tag does not match version")
        system = data[20:21].strip() or None if version == "1.4" else None
        pcv_type = refant = refserial = None
        records = []
        started = version == "1.4"
        for line in lines:
            label, data = _line(line)
            if label == "START OF HEADER":
                if started:
                    raise ParseError("unexpected ANTEX START OF HEADER")
                started = True
            if label == "END OF HEADER":
                if not started:
                    raise ParseError("ANTEX 2.0 missing START OF HEADER")
                return AntexHeader(version, system, pcv_type, refant, refserial, tuple(records))
            if label == "PCV TYPE / REFANT":
                pcv_type = data[0:1].strip() or None
                refant = data[20:40].strip() or None
                refserial = data[40:60].strip() or None
            records.append((label, data.rstrip()))
    except StopIteration as exc:
        raise ParseError("empty ANTEX file") from exc
    raise ParseError("unterminated ANTEX header")


def _pattern(lines, label, data, version, grid, dazi, *, strict):
    v1 = version == "1.4"
    kind = (_STARTS_V1 if v1 else _STARTS_V2)[label]
    bands = tuple(data.split())
    if not bands:
        raise ParseError(f"missing ANTEX band for {label}")
    end = "END OF FREQUENCY" if v1 and kind == "PHASE" else _ENDS[kind]
    offset = offset_label = None
    rows = []
    extra = []
    n = _width(grid)
    seen = set()
    for line in lines:
        label, data = _line(line)
        if label == end:
            if data.strip() and tuple(data.split()) != bands:
                raise ParseError(f"mismatched ANTEX frequency end for {bands}")
            if not rows or (strict and offset is None and kind != "PHASE_RMS"):
                raise ParseError(f"incomplete ANTEX pattern for {bands}")
            if strict:
                required = set()
                if dazi:
                    steps = Decimal(360) / dazi
                    if steps != steps.to_integral_value() or steps < 1 or steps > 10000:
                        raise ParseError("invalid ANTEX azimuth increment")
                    required.update(i * dazi for i in range(int(steps) + 1))
                if v1:
                    required.add(None)
                if seen != required:
                    raise ParseError(f"incomplete ANTEX azimuth grid for {bands}")
            return AntennaPattern(kind, bands, offset, offset_label, tuple(rows), tuple(extra))
        if label in _OFFSET_LABELS:
            if offset is not None:
                raise ParseError(f"duplicate ANTEX offset for {bands}")
            expected_label = (
                "NORTH / EAST / UP" if v1 else ("OFFSET" if kind == "GAIN" else "X / Y / Z")
            )
            if strict and label != expected_label:
                raise ParseError(f"unexpected ANTEX offset label {label!r} for {bands}")
            if kind == "GAIN":
                offset = (_val(data[:10]),)
                if data[10:].strip():
                    extra.append((label, data.rstrip()))
            else:
                offset = tuple(_val(data[i : i + 10]) for i in (0, 10, 20))
                if data[30:].strip():
                    extra.append((label, data.rstrip()))
            offset_label = label
        elif label.startswith(("START OF ", "END OF ")):
            raise ParseError(f"unexpected ANTEX marker {label!r}")
        else:
            raw = line.rstrip("\r\n")
            name = raw[:8].strip()
            try:
                az = None if name == "NOAZI" else Decimal(name)
                if az is not None and not az.is_finite():
                    raise ArithmeticError
            except ArithmeticError:
                extra.append((label, data.rstrip()))
                continue
            if az in seen:
                raise ParseError(f"duplicate ANTEX row {az} for {bands}")
            seen.add(az)
            if raw[8 + 8 * n :].strip():
                raise ParseError(f"too many ANTEX grid values for {bands}")
            if v1 and len(raw.rstrip()) < (8 * n + 1):
                raise ParseError(f"truncated ANTEX pattern for {bands}")
            row = tuple(_val(raw[i : i + 8]) for i in range(8, 8 * (n + 1), 8))
            if v1 and any(x is None for x in row):
                raise ParseError(f"missing ANTEX 1.4 grid values for {bands}")
            rows.append(PatternRow(az, row))
    raise ParseError(f"unterminated ANTEX pattern for {bands}")


def _calibration(records, patterns, *, version, strict):
    fields = dict(records)
    meth = fields.get("METH / BY / # / DATE", "").ljust(60)
    date_start = 50
    if version == "1.4":
        kind = "PHASE"
        count = int(fields["# OF FREQUENCIES"])
    else:
        value = fields["TYPE / # OF FREQS"]
        kind, count = value[:10].strip(), int(value[10:16])
    actual = sum(x.kind == kind for x in patterns)
    if kind not in ("PHASE", "CODE", "GAIN") or count < 1 or (strict and count != actual):
        raise ParseError(f"unexpected ANTEX pattern count/type {count}/{kind}")
    if any(p.kind not in ({kind, "PHASE_RMS"} if version == "1.4" else {kind}) for p in patterns):
        raise ParseError("ANTEX pattern type does not match calibration type")
    return Calibration(
        kind,
        meth[:20].strip() or None,
        meth[20:40].strip() or None,
        int(meth[40:46]) if meth[40:46].strip() else None,
        meth[date_start:].strip() or None,
        _epoch(fields.get("VALID FROM")),
        _epoch(fields.get("VALID UNTIL")),
        Decimal(fields["DAZI"].strip()),
        _grid(fields["ZEN1 / ZEN2 / DZEN"]),
        tuple(patterns),
        tuple((key, value.rstrip()) for key, value in records),
    )


def _antenna(lines: Iterator[str], version: str, *, strict: bool) -> Antenna:
    v1 = version == "1.4"
    records, calibrations, patterns = [], [], []
    fields = {}
    cal_records = records if v1 else None
    starts = _STARTS_V1 if v1 else _STARTS_V2
    for line in lines:
        if not line.strip():
            continue
        label, data = _line(line)
        if label == "END OF ANTENNA":
            if v1:
                calibrations.append(_calibration(records, patterns, version=version, strict=strict))
            elif cal_records is not None:
                raise ParseError("unterminated ANTEX calibration")
            if not calibrations:
                raise ParseError("ANTEX antenna has no calibrations")
            antenna_fields = dict(records)
            if v1:
                value = antenna_fields["TYPE / SERIAL NO"].ljust(60)
                serial, svn, cospar = (
                    value[a:b].strip() or None for a, b in ((20, 40), (40, 50), (50, 60))
                )
                prn = serial if svn or cospar else None
                is_sat = bool(svn or cospar)
            elif "TYPE / SVN" in antenna_fields:
                value = antenna_fields["TYPE / SVN"].ljust(60)
                serial = cospar = prn = None
                svn = value[40:44].strip() or None
                is_sat = True
                if strict and antenna_fields.get("ORIGIN", "").strip() not in {"COM", "ARP"}:
                    raise ParseError("missing/invalid ANTEX 2.0 satellite ORIGIN")
            else:
                value = antenna_fields["TYPE / SN"].ljust(60)
                serial = value[20:40].strip() or None
                prn = svn = cospar = None
                is_sat = False
            return Antenna(
                value[:20].strip(),
                serial,
                prn,
                svn,
                cospar,
                is_sat,
                antenna_fields.get("ORIGIN", "").strip() or None,
                tuple(calibrations),
                tuple((key, val.rstrip()) for key, val in records),
            )
        if label == "START OF CALIB":
            if cal_records is not None:
                raise ParseError("nested or unexpected ANTEX calibration")
            cal_records, patterns, fields = [], [], {}
        elif label == "END OF CALIB":
            if v1 or cal_records is None:
                raise ParseError("unexpected ANTEX END OF CALIB")
            calibrations.append(_calibration(cal_records, patterns, version=version, strict=strict))
            cal_records = None
        elif label in starts:
            if cal_records is None:
                raise ParseError("ANTEX frequency outside calibration")
            grid = _grid(fields["ZEN1 / ZEN2 / DZEN"])
            dazi = Decimal(fields["DAZI"].strip())
            patterns.append(_pattern(lines, label, data, version, grid, dazi, strict=strict))
        elif label.startswith(("START OF ", "END OF ")):
            raise ParseError(f"unexpected ANTEX marker {label!r}")
        elif cal_records is None:
            records.append((label, data))
        else:
            cal_records.append((label, data))
            fields[label] = data
    raise ParseError("unterminated ANTEX antenna")


def _body(lines, header, extra=None, *, strict):
    try:
        for line in lines:
            if not line.strip():
                continue
            label, data = _line(line)
            if label == "START OF ANTENNA":
                yield _antenna(lines, header.version, strict=strict)
            elif label.startswith(("START OF ", "END OF ")):
                raise ParseError(f"unexpected ANTEX marker {label!r}")
            elif extra is not None:
                extra.append((label, data.rstrip()))
    except ParseError:
        raise
    except (ArithmeticError, ValueError, KeyError) as exc:
        raise ParseError(f"invalid ANTEX calibration: {exc}") from exc


class AntexReader(TextReader):
    """Read ANTEX files; calibration checks can be relaxed using strict=False."""

    @classmethod
    def parse_header(cls, stream: TextIO) -> AntexHeader:
        """Read header metadata without materializing the scientific records."""
        return read_header(iter(stream))

    @classmethod
    def parse(cls, stream: TextIO, *, strict: bool = True, **options) -> AntexData:
        """Read all antennas from a decoded stream without closing it.

        With strict checking enabled, enforce declared pattern counts, azimuth
        grid completeness, and required offsets. Invalid content raises ParseError.
        """
        if options:
            raise TypeError(f"unexpected ANTEX options: {', '.join(options)}")
        source: list[str] = []
        lines = capture_lines(stream, source)
        header = read_header(lines)
        extra: list[Field] = []
        antennas = tuple(_body(lines, header, extra, strict=strict))
        return AntexData(header.version, header, antennas, tuple(extra), tuple(source))

    @classmethod
    def iter_records(cls, stream: TextIO, *, strict: bool = True) -> Iterator[Antenna]:
        """Yield complete antennas in file order from a caller-owned text stream."""
        lines = iter(stream)
        yield from _body(lines, read_header(lines), strict=strict)
