"""Read NGS SP3-a and IGS SP3-c/d in native units."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import chain
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem


@dataclass(frozen=True, slots=True)
class Sp3Header:
    """Source SP3 metadata, including orbit frame, time system, and epoch grid."""

    version: str
    mode: str
    start: Epoch
    declared_epochs: int
    data_used: str
    coordinate_system: str
    orbit_type: str
    agency: str
    gps_week: int
    gps_tow: Decimal
    interval_s: Decimal
    mjd: int
    mjd_fraction: Decimal
    satellite_ids: tuple[str, ...]
    orbit_accuracy_exponents: tuple[int | None, ...]
    time_system_code: str | None
    file_type: str | None
    position_base: Decimal | None
    clock_base: Decimal | None
    comments: tuple[str, ...]
    raw_lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Sp3Record:
    """P uses km and µs; V uses dm/s and 1e-4 µs/s.

    EP/EV standard deviations are native integers; correlations divide by 1e7.
    The raw flag characters and optional-column tails remain available.
    """

    epoch: Epoch
    kind: str
    satellite: str
    xyz: tuple[Decimal | None, Decimal | None, Decimal | None]
    clock: Decimal | None
    accuracy_exponents: tuple[int | None, ...]
    clock_event: bool
    clock_predicted: bool
    orbit_maneuver: bool
    orbit_predicted: bool
    raw_tail: str
    correlation_stddev: tuple[int | None, ...] = ()
    correlation_scaled: tuple[int | None, ...] = ()
    raw_correlation: str | None = None

    @property
    def xyz_si(self) -> tuple[Decimal | None, ...]:
        """Return XYZ in meters for P or meters per second for V; keep missing values as None."""
        scale = Decimal(1000) if self.kind == "P" else Decimal("0.1")
        return tuple(None if value is None else value * scale for value in self.xyz)

    @property
    def clock_si(self) -> Decimal | None:
        """Return clock offset in seconds for P or clock rate in s/s for V, or None if missing."""
        scale = Decimal("0.000001") if self.kind == "P" else Decimal("0.0000000001")
        return None if self.clock is None else self.clock * scale


@dataclass(frozen=True, slots=True)
class Sp3Epoch:
    """One time tag with its P/V records and unrecognized lines in the epoch body."""

    time: Epoch
    records: tuple[Sp3Record, ...]
    unknown_lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Sp3Data:
    """A complete SP3 header and all parsed epoch blocks in file order."""

    header: Sp3Header
    epochs: tuple[Sp3Epoch, ...]

    @property
    def version(self) -> str:
        """Return the SP3 revision letter."""
        return self.header.version

    @property
    def records(self) -> Iterator[Sp3Record]:
        """Iterate the P/V records in file order without allocating a flat array."""
        return (record for epoch in self.epochs for record in epoch.records)


def _decimal(value: str) -> Decimal:
    result = Decimal(value.strip())
    if not result.is_finite():
        raise ValueError("non-finite numeric field")
    return result


def _optional_int(value: str) -> int | None:
    return int(value) if value.strip() else None


def _epoch(payload: str, system: TimeSystem) -> Epoch:
    fields = payload.split()
    if len(fields) != 6:
        raise ValueError("expected six calendar fields")
    return Epoch(*(int(item) for item in fields[:5]), _decimal(fields[5]), system=system)


def _satellite(field: str, version: str) -> str:
    name = field.strip()
    if version == "a" and name.isdecimal() and 1 <= int(name) <= 99:
        return f"G{int(name):02d}"
    if re.fullmatch(r"[A-Z][0-9]{2}", name):
        return name
    raise ValueError(f"invalid SP3 satellite identifier {name!r}")


def _read_header(lines: Iterator[str]) -> tuple[Sp3Header, str]:
    first = next(lines, "").rstrip("\r\n")
    if len(first) < 3 or not first.startswith("#"):
        raise ParseError("missing SP3 header")
    if first[1] not in "acd":
        raise UnsupportedFormatError(f"SP3-{first[1]} is not implemented")
    if len(first) < 39 or first[2] not in "PV":
        raise ParseError("invalid SP3 first header line")
    second = next(lines, "").rstrip("\r\n")
    if not second.startswith("##"):
        raise ParseError("missing SP3 ## header")
    raw = [first, second]
    satellites: list[str] = []
    accuracy: list[int | None] = []
    comments: list[str] = []
    time_code = file_type = None
    base: tuple[Decimal, Decimal] | None = None
    nsat: int | None = None
    ver = first[1]
    body = ""
    try:
        date = second[2:].split()
        if len(date) != 5:
            raise ValueError("expected five ## metadata fields")
        week, tow, interval, mjd, fraction = (
            int(date[0]),
            _decimal(date[1]),
            _decimal(date[2]),
            int(date[3]),
            _decimal(date[4]),
        )
        for value in lines:
            row = value.rstrip("\r\n")
            if row.startswith("*") or row.strip() == "EOF":
                body = row
                break
            raw.append(row)
            if row.startswith("++"):
                accuracy.extend(_optional_int(row[i : i + 3]) for i in range(9, len(row), 3))
            elif row.startswith("+"):
                if nsat is None:
                    nsat = int(row[3:6])
                for i in range(9, len(row), 3):
                    item = row[i : i + 3].strip()
                    if item not in ("", "0"):
                        satellites.append(_satellite(item, ver))
            elif row.startswith("%c") and time_code is None:
                time_code = row[9:12].strip()
                file_type = row[3:5].strip()
            elif row.startswith("%f") and base is None:
                base = _decimal(row[3:13]), _decimal(row[14:26])
            elif row.startswith("/*"):
                comments.append(row[3:].rstrip())
        if nsat is None or nsat <= 0 or nsat != len(satellites) or len(set(satellites)) != nsat:
            raise ValueError("declared satellite list disagrees with header")
        if ver in "ac" and nsat > 85:
            raise ValueError("more than 85 satellites in SP3-a/c")
        if ver == "d" and nsat > 999:
            raise ValueError("more than 999 satellites in SP3-d")
        code = "GPS" if ver == "a" else time_code
        system = TimeSystem.__members__.get(code or "", TimeSystem.UNKNOWN)
        count = int(first[32:39])
        if count <= 0 or interval < 0:
            raise ValueError("invalid declared epoch count or nominal interval")
        header = Sp3Header(
            ver,
            first[2],
            _epoch(first[3:31], system),
            count,
            first[40:45].strip(),
            first[46:51].strip(),
            first[52:55].strip(),
            first[56:60].strip(),
            week,
            tow,
            interval,
            mjd,
            fraction,
            tuple(satellites),
            tuple((accuracy + [None] * nsat)[:nsat]),
            code,
            file_type,
            base[0] if base is not None else None,
            base[1] if base is not None else None,
            tuple(comments),
            tuple(raw),
        )
    except (ValueError, InvalidOperation) as exc:
        raise ParseError(f"invalid SP3 header: {exc}") from exc
    if not body:
        raise ParseError("SP3 is truncated before its first epoch")
    return header, body


def _record(row: str, epoch: Epoch, version: str) -> Sp3Record:
    if len(row) < 60:
        raise ValueError("P/V record is fewer than 60 columns")
    xyz = tuple(_decimal(row[i : i + 14]) for i in (4, 18, 32))
    clock = _decimal(row[46:60])
    if int(clock) == 999999:
        clock = None
    tail = row[60:]
    padded = row.ljust(80)
    return Sp3Record(
        epoch,
        row[0],
        _satellite(row[1:4], version),
        tuple(None if not v else v for v in xyz),  # type: ignore[arg-type]
        clock,
        tuple(_optional_int(padded[i:j]) for i, j in ((61, 63), (64, 66), (67, 69), (70, 73))),
        padded[74] == "E",
        padded[75] == "P",
        padded[78] == "M",
        padded[79] == "P",
        tail,
    )


def _with_correlation(record: Sp3Record, row: str) -> Sp3Record:
    from dataclasses import replace

    std = tuple(_optional_int(row[i:j]) for i, j in ((4, 8), (9, 13), (14, 18), (19, 26)))
    corr = tuple(_optional_int(row[i : i + 8]) for i in (27, 36, 45, 54, 63, 72))
    if any(value is not None and abs(value) >= 10_000_000 for value in corr):
        raise ValueError("SP3 correlation outside the format range")
    return replace(record, correlation_stddev=std, correlation_scaled=corr, raw_correlation=row)


def _epochs(header: Sp3Header, lines: Iterator[str], *, strict: bool) -> Iterator[Sp3Epoch]:
    epoch: Epoch | None = None
    last_key: tuple[str, str] | None = None
    records: dict[tuple[str, str], Sp3Record] = {}
    unknown: list[str] = []
    allowed = set(header.satellite_ids)
    count = 0
    saw_eof = False
    for index, raw in enumerate(lines, start=len(header.raw_lines) + 1):
        row = raw.rstrip("\r\n")
        if not row.strip():
            continue
        try:
            if row.strip() == "EOF":
                saw_eof = True
                if strict and any(line.strip() for line in lines):
                    raise ValueError("nonblank records after EOF")
                break
            if row.startswith("*"):
                if epoch is not None:
                    count += 1
                    yield Sp3Epoch(epoch, tuple(records.values()), tuple(unknown))
                epoch = _epoch(row[1:], header.start.system)
                if count == 0 and strict and epoch != header.start:
                    raise ValueError("first data epoch disagrees with header")
                records = {}
                unknown = []
                last_key = None
            elif epoch is None:
                raise ValueError("data record outside epoch")
            elif row.startswith(("EP", "EV")):
                if (
                    last_key is None
                    or row[1] != last_key[0]
                    or records[last_key].raw_correlation is not None
                ):
                    raise ValueError("orphan or duplicate SP3 covariance record")
                records[last_key] = _with_correlation(records[last_key], row)
            elif row.startswith(("P", "V")):
                record = _record(row, epoch, header.version)
                key = record.kind, record.satellite
                if strict and record.satellite not in allowed:
                    raise ValueError("P/V satellite is absent from the header")
                if key in records:
                    raise ValueError("duplicate SP3 satellite record")
                if record.kind == "V" and ("P", record.satellite) not in records:
                    raise ValueError("velocity record has no prior position for its satellite")
                records[key] = record
                last_key = key
            else:
                unknown.append(row)
                last_key = None
        except (ValueError, InvalidOperation) as exc:
            raise ParseError(f"SP3 line {index}: {exc}") from exc
    if epoch is not None:
        count += 1
        yield Sp3Epoch(epoch, tuple(records.values()), tuple(unknown))
    if strict and not saw_eof:
        raise ParseError("SP3 is truncated: missing EOF marker")
    if strict and count != header.declared_epochs:
        raise ParseError(f"SP3 declares {header.declared_epochs} epochs but contains {count}")


class Sp3Reader(TextReader):
    """Decode SP3-a/c/d; call iter_epochs on an open text stream for bounded memory."""

    @classmethod
    def parse_header(cls, stream: TextIO) -> Sp3Header:
        """Read header metadata without materializing the scientific records."""
        return _read_header(iter(stream))[0]

    @classmethod
    def parse(cls, stream: TextIO, *, strict: bool = True) -> Sp3Data:
        """Read a decoded SP3 stream; strict mode checks declared epoch count and EOF."""
        lines = iter(stream)
        header, first = _read_header(lines)
        return Sp3Data(header, tuple(_epochs(header, chain((first,), lines), strict=strict)))

    @classmethod
    def iter_epochs(cls, stream: TextIO, *, strict: bool = True) -> Iterator[Sp3Epoch]:
        """Stream epoch blocks; exhaust the iterator to validate EOF and the epoch count."""
        lines = iter(stream)
        header, first = _read_header(lines)
        yield from _epochs(header, chain((first,), lines), strict=strict)
