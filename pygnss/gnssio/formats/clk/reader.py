"""Read RINEX clock data; bias, rate, and acceleration keep native SI units."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem

_DATA_TYPES = {"AS", "AR", "CR", "DR", "MS"}
_SYSTEMS = {
    "G": "GPS",
    "GPS": "GPS",
    "R": "GLO",
    "GLO": "GLO",
    "E": "GAL",
    "GAL": "GAL",
    "J": "QZS",
    "QZS": "QZS",
}
_VERSIONS = {"2.00", "3.00", "3.02", "3.04"}


@dataclass(frozen=True, slots=True)
class ClockHeader:
    """Clock header with source labels, record types and the declared time code.

    Unknown codes and header records remain available without conversion.
    """

    version: str
    satellite_system: str | None
    time_system_code: str | None
    data_types: tuple[str, ...]
    entries: tuple[tuple[str, str], ...]
    raw_lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClockRecord:
    """Clock bias in seconds, rate in s/s, and acceleration in s/s².

    Unreported values and sigmas are None; numeric zeros are retained.
    The epoch keeps its source time scale rather than converting to UTC.
    """

    data_type: str
    identifier: str
    epoch: Epoch
    bias_s: Decimal
    bias_sigma_s: Decimal | None = None
    rate_s_per_s: Decimal | None = None
    rate_sigma_s_per_s: Decimal | None = None
    acceleration_per_s: Decimal | None = None
    acceleration_sigma_per_s: Decimal | None = None


@dataclass(frozen=True, slots=True)
class ClockData:
    """Decoded clock header and immutable records in source order."""

    header: ClockHeader
    records: tuple[ClockRecord, ...]

    @property
    def version(self) -> str:
        """Return the RINEX CLK version string."""
        return self.header.version


def _time_system(code: str | None) -> TimeSystem:
    return TimeSystem.__members__.get(code or "", TimeSystem.UNKNOWN)


def _header(lines: Iterator[tuple[int, str]], *, strict: bool) -> ClockHeader:
    _, raw = next(lines, (0, ""))
    first = raw.rstrip("\r\n")
    version = first[:9].strip()
    type_slice = first[20:22] if version == "3.04" else first[20:21]
    if "RINEX VERSION / TYPE" not in first[59:] or type_slice.strip() != "C":
        raise ParseError("missing RINEX CLK header")
    if version not in _VERSIONS:
        raise UnsupportedFormatError(f"RINEX CLK {version!r} is not implemented")
    # 3.04 widened all header payloads to 65 columns; some products crop
    # one trailing payload blank but still put the END label on its own.
    width = first.index("RINEX VERSION / TYPE", 59)
    system_code = None
    declared: int | None = None
    types: list[str] = []
    entries: list[tuple[str, str]] = []
    rows = [first]
    for i, raw in lines:
        row = raw.rstrip("\r\n")
        rows.append(row)
        payload = row[:width].strip()
        label = row[width:].strip()
        if label == "END OF HEADER":
            if declared is not None and declared != len(types):
                raise ParseError("CLK declared record-type count disagrees with header")
            satellite_system_field = (first[42:43] if version == "3.04" else first[40:43]).strip()
            if system_code is None:
                if version == "3.04" and strict:
                    raise ParseError("CLK 3.04 requires TIME SYSTEM ID")
                if version != "3.04":
                    system_code = _SYSTEMS.get(satellite_system_field)
            return ClockHeader(
                version,
                satellite_system_field or None,
                system_code,
                tuple(types),
                tuple(entries),
                tuple(rows),
            )
        entries.append((label, payload))
        if label == "TIME SYSTEM ID" and payload:
            system_code = payload.split()[0]
        elif label == "# / TYPES OF DATA" and payload:
            fields = payload.split()
            if declared is None:
                try:
                    declared = int(fields.pop(0))
                except ValueError as exc:
                    raise ParseError(f"CLK line {i}: invalid type count") from exc
            types.extend(fields)
    raise ParseError("CLK is truncated: missing END OF HEADER")


def _dec(input_value: str) -> Decimal:
    value = Decimal(input_value.replace("d", "e").replace("D", "E"))
    if not value.is_finite():
        raise ValueError("non-finite clock quantity")
    return value


def _records(
    lines: Iterator[tuple[int, str]], header: ClockHeader, *, strict: bool
) -> Iterator[ClockRecord]:
    system = _time_system(header.time_system_code)
    for i, raw in lines:
        fields = raw.split()
        if not fields:
            continue
        try:
            if len(fields) < 10:
                raise ValueError("incomplete or orphaned CLK data line")
            kind, identifier = fields[:2]
            if strict and kind not in _DATA_TYPES:
                raise ValueError(f"unknown CLK record type {kind!r}")
            if strict and header.data_types and kind not in header.data_types:
                raise ValueError(f"undeclared CLK record type {kind!r}")
            if not identifier or len(identifier) > (9 if header.version == "3.04" else 4):
                raise ValueError("clock identifier does not fit this version")
            epoch = Epoch(*(int(x) for x in fields[2:7]), _dec(fields[7]), system=system)
            count = int(fields[8])
            values = fields[9:]
            if not 1 <= count <= 6 or len(values) != min(count, 2):
                raise ValueError("value count or first-line CLK field count is invalid")
            if count > 2:
                _, continuation = next(lines, (0, ""))
                # The first E19.12 value may fill its field from column one.
                extra = continuation.split()
                if not extra:
                    raise ValueError("missing CLK continuation line")
                values.extend(extra)
                if len(values) != count:
                    raise ValueError("incomplete CLK continuation line")
            yield ClockRecord(kind, identifier, epoch, *(_dec(value) for value in values))
        except (ValueError, InvalidOperation) as exc:
            raise ParseError(f"CLK line {i}: {exc}") from exc


class ClockReader(TextReader):
    """Read RINEX CLK 2.00/3.00/3.02/3.04, including receiver-only and AS-only data."""

    @classmethod
    def parse_header(cls, stream: TextIO, *, strict: bool = True) -> ClockHeader:
        """Read version, time system, and station metadata without reading clock data."""
        return _header(enumerate(stream, 1), strict=strict)

    @classmethod
    def parse(cls, stream: TextIO, *, strict: bool = True) -> ClockData:
        """Read a decoded stream; strict mode enforces declared types and CLK 3.04 time scale."""
        lines = enumerate(stream, start=1)
        header = _header(lines, strict=strict)
        records = tuple(_records(lines, header, strict=strict))
        if strict and not records:
            raise ParseError("CLK contains no clock records")
        return ClockData(header, records)

    @classmethod
    def iter_records(cls, stream: TextIO, *, strict: bool = True) -> Iterator[ClockRecord]:
        """Yield clock records lazily from a decoded stream, consuming continuations."""
        lines = enumerate(stream, start=1)
        yield from _records(lines, _header(lines, strict=strict), strict=strict)
