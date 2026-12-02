"""Block framing common to the SINEX family."""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem


@dataclass(frozen=True, slots=True)
class Block:
    """One named SINEX block with its opening line number and unchanged interior lines."""

    name: str
    arguments: tuple[str, ...]
    lines: tuple[str, ...]
    line_number: int

    def records(self):
        """Yield line number and unchanged record, omitting comments."""
        for number, line in enumerate(self.lines, self.line_number + 1):
            if line.strip() and not line.startswith("*"):
                yield number, line


@dataclass(frozen=True, slots=True)
class Header:
    """Header tokens and validity epochs; an all-zero epoch is represented by None."""

    raw: str
    tokens: tuple[str, ...]
    creation_agency: str
    creation_epoch: Epoch | None
    data_agency: str
    start_epoch: Epoch | None
    end_epoch: Epoch | None
    trailing: tuple[str, ...]


TIME_SYSTEMS = {
    "G": "GPS",
    "GPS": "GPS",
    "U": "UTC",
    "UTC": "UTC",
    "R": "GLO",
    "GLO": "GLO",
    "E": "GAL",
    "GAL": "GAL",
    "C": "BDT",
    "BDT": "BDT",
    "J": "QZS",
    "QZS": "QZS",
    "I": "IRN",
    "IRN": "IRN",
}
_EPOCH = re.compile(r"([0-9]{2}|[0-9]{4}):([0-9]{3}):([0-9]{5}(?:\.[0-9]+)?)")


def system_of(value: str) -> TimeSystem:
    """Map a declaration to a known time scale, or UNKNOWN without guessing."""
    return getattr(TimeSystem, TIME_SYSTEMS.get(value.strip().upper(), "UNKNOWN"))


def epoch(
    value: str, system: TimeSystem = TimeSystem.UNKNOWN, *, gps_end_of_day: bool = False
) -> Epoch | None:
    """Parse an epoch, allowing 86400 as next midnight only for opted-in GPS ends."""
    match = _EPOCH.fullmatch(value.strip())
    if match is None:
        raise ParseError(f"invalid SINEX epoch: {value!r}")
    raw_year, raw_doy, raw_seconds = match.groups()
    year, doy, seconds = int(raw_year), int(raw_doy), Decimal(raw_seconds)
    if (year, doy, seconds) == (0, 0, 0):
        return None
    if len(raw_year) == 2:
        year += 1900 if year >= 50 else 2000
    try:
        if gps_end_of_day and system is TimeSystem.GPS and seconds == 86400:
            day = Epoch.from_year_doy(year, doy, 0, system)
            following = date(day.year, day.month, day.day) + timedelta(days=1)
            return Epoch(following.year, following.month, following.day, system=system)
        return Epoch.from_year_doy(year, doy, seconds, system=system)
    except (ValueError, OverflowError) as exc:
        raise ParseError(f"invalid SINEX epoch: {value!r}") from exc


def number(value: str, *, required: bool = False) -> Decimal | None:
    """Read a finite decimal with optional FORTRAN exponent; only optional blanks return None."""
    value = value.strip()
    if not value and not required:
        return None
    try:
        result = Decimal(value.upper().replace("D", "E"))
    except InvalidOperation as exc:
        raise ParseError(f"invalid numeric SINEX field: {value!r}") from exc
    if not result.is_finite():
        raise ParseError(f"non-finite numeric SINEX field: {value!r}")
    return result


def frame(
    stream: TextIO, magic: str, supported, *, source_lines: list[str] | None = None
) -> tuple[str, str, tuple[Block, ...]]:
    """Validate framing, optionally retaining source lines outside and inside blocks."""
    raw = stream.readline().rstrip("\r\n").lstrip("\ufeff")
    if source_lines is not None:
        source_lines.append(raw)
    tokens = raw.split()
    beginnings = {f"%={magic}"}
    if magic == "TRO":
        beginnings.add("%TRO")
    if len(tokens) < 2 or tokens[0] not in beginnings:
        raise ParseError(f"expected %={magic} SINEX header")
    version = tokens[1]
    if not supported(version):
        raise UnsupportedFormatError(f"unsupported {magic} version {version}")
    blocks: list[Block] = []
    name = None
    args = ()
    lines: list[str] = []
    first = 0
    ended = False
    endings = {f"%END{magic}", f"%=END{magic}"}
    for index, source in enumerate(stream, 2):
        line = source.rstrip("\r\n")
        if source_lines is not None:
            source_lines.append(line)
        marker = line[1:].split()
        if ended:
            if line.strip():
                raise ParseError(f"line {index}: data after {magic} end marker")
        elif line.startswith("%"):
            if name is not None or line.strip() not in endings:
                raise ParseError(f"line {index}: invalid {magic} end marker")
            ended = True
        elif line.startswith("+") and marker and name != "FILE/COMMENT":
            if name is not None:
                raise ParseError(f"line {index}: nested block inside {name}")
            name, *arguments = marker
            first, args, lines = index, tuple(arguments), []
        elif line.startswith("-") and marker and name == marker[0]:
            blocks.append(Block(name, args, tuple(lines), first))
            name = None
        elif name is not None:
            if line.startswith("-") and marker and name != "FILE/COMMENT":
                raise ParseError(f"line {index}: expected -{name}, found {line}")
            lines.append(line)
        elif line.strip() and not line.startswith("*"):
            raise ParseError(f"line {index}: record outside a block")
    if not ended or name is not None:
        raise ParseError(f"truncated {magic} file: missing closing block or end marker")
    return version, raw, tuple(blocks)


def header(
    raw: str, system: TimeSystem = TimeSystem.UNKNOWN, *, gps_end_of_day: bool = False
) -> Header:
    """Decode common header fields without applying the data time scale to creation time."""
    parts = raw.split()
    if len(parts) < 7:
        raise ParseError("truncated SINEX header")
    return Header(
        raw,
        tuple(parts),
        parts[2],
        epoch(parts[3]),
        parts[4],
        epoch(parts[5], system),
        epoch(parts[6], system, gps_end_of_day=gps_end_of_day),
        tuple(parts[7:]),
    )
