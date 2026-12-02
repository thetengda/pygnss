"""Reader for ORBEX 0.09 orbit, clock and attitude products."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software
from ...core.text_output import check_lines, write_text
from ...models.time import Epoch, TimeSystem
from ..preserved import capture_lines

_RECORD_COUNTS = {
    "ATT": {4},
    "POS": {3},
    "VEL": {3},
    "CLK": {1},
    "CRT": {1},
    "PCS": {3, 4, 7, 8},
    "VCS": {3, 4, 7, 8},
    "CPC": {4, 6},
    "CVC": {4, 6},
}


@dataclass(frozen=True, slots=True)
class OrbexHeader:
    """Retain product declarations, satellite descriptions, optional blocks and time scale."""

    description: dict[str, str]
    satellites: dict[str, str]
    optional_blocks: dict[str, tuple[str, ...]]
    time_system: TimeSystem


@dataclass(frozen=True, slots=True)
class OrbexRecord:
    """One satellite and record type, with flags and decimal values in declared units."""

    type: str
    satellite: str
    flags: str
    values: tuple[Decimal, ...]

    @property
    def quaternion_scalar_first(self) -> tuple[Decimal, ...] | None:
        """ATT rotation from terrestrial (or declared input frame) to body."""
        return self.values if self.type == "ATT" else None


@dataclass(frozen=True, slots=True)
class OrbexEpoch:
    """Group orbit, clock and attitude records by an exact calendar epoch."""

    epoch: Epoch
    satellite_count: int
    records: tuple[OrbexRecord, ...]


@dataclass(frozen=True, slots=True)
class OrbexFile:
    """Materialized ORBEX header and ephemeris epochs."""

    version: str
    header: OrbexHeader
    epochs: tuple[OrbexEpoch, ...]
    source_lines: tuple[str, ...] = field(default=(), compare=False, repr=False)


def _start(rows):
    _, first = next(rows, (1, ""))
    _, second = next(rows, (2, ""))
    fields = first.split()
    if len(fields) < 2 or fields[0] != "%=ORBEX" or not second.startswith("%%"):
        raise ParseError("ORBEX missing header lines")
    version = fields[1]
    if version != "0.09":
        raise UnsupportedFormatError(f"Unsupported ORBEX version {version}")
    blocks = {}
    for line_no, line in rows:
        if not line.strip() or line.startswith("*"):
            continue
        if not line.startswith("+"):
            raise ParseError(f"ORBEX line {line_no}: expected a block")
        block = line[1:].strip()
        if block in blocks:
            raise ParseError(f"ORBEX line {line_no}: duplicate {block} block")
        if block == "EPHEMERIS/DATA":
            break
        lines = []
        for line_no, line in rows:
            if line.startswith("-"):
                if line[1:].strip() != block:
                    raise ParseError(f"ORBEX line {line_no}: unmatched block marker")
                break
            if line.startswith(("+", "%END_ORBEX")):
                raise ParseError(f"ORBEX line {line_no}: missing close marker for {block}")
            if line.strip() and not line.startswith("*"):
                lines.append(line)
        else:
            raise ParseError(f"ORBEX truncated {block} block")
        blocks[block] = tuple(lines)
    else:
        raise ParseError("ORBEX missing EPHEMERIS/DATA")
    try:
        desc, satellites = {}, {}
        for line in blocks.pop("FILE/DESCRIPTION"):
            fields = line.split(maxsplit=1)
            if fields[0] in desc:
                raise ValueError(f"duplicate FILE/DESCRIPTION field {fields[0]}")
            desc[fields[0]] = fields[1] if len(fields) == 2 else ""
        for line in blocks.pop("SATELLITE/ID_AND_DESCRIPTION"):
            fields = line.split(maxsplit=1)
            if fields[0] in satellites:
                raise ValueError(f"duplicate satellite {fields[0]}")
            satellites[fields[0]] = fields[1] if len(fields) == 2 else ""
        label = desc["TIME_SYSTEM"].strip()
        aliases = {
            "GAL": "GAL",
            "GLO": "GLO",
            "GPS": "GPS",
            "UTC": "UTC",
            "QZS": "QZS",
            "BDT": "BDT",
            "BDS": "BDT",
        }
        system = TimeSystem(aliases.get(label, "UNKNOWN"))
    except (KeyError, ValueError) as exc:
        raise ParseError(f"ORBEX invalid header: {exc}") from exc
    return version, OrbexHeader(desc, satellites, blocks, system)


def _group(epoch, count, records):
    if len({record.satellite for record in records.values()}) != count:
        raise ParseError(f"ORBEX epoch {epoch}: declared satellite count does not match records")
    return OrbexEpoch(epoch, count, tuple(records.values()))


def _read_epochs(rows, header):
    epoch, count, records = None, 0, {}
    previous = None
    for line_no, line in rows:
        if not line.strip() or line.startswith("*"):
            continue
        try:
            if line.startswith("##"):
                if epoch is not None:
                    yield _group(epoch, count, records)
                fields = line[2:].split()
                if len(fields) < 7:
                    raise ValueError("incomplete epoch tag")
                y, mo, d, h, mi = map(int, fields[:5])
                secs = Decimal(fields[5])
                label = (y, mo, d, h, mi, secs)
                if previous is not None and label <= previous:
                    raise ValueError("ephemeris epochs are out of order")
                epoch = Epoch(y, mo, d, h, mi, secs, header.time_system)
                previous = label
                count, records = int(fields[6]), {}
            elif line.strip() == "-EPHEMERIS/DATA":
                if epoch is not None:
                    yield _group(epoch, count, records)
                break
            else:
                if epoch is None:
                    raise ValueError("data record before epoch tag")
                kind, satellite = line[1:4], line[5:8]
                if kind not in _RECORD_COUNTS:
                    raise UnsupportedFormatError(f"unsupported ORBEX record {kind!r}")
                flags, n = line[8:22], int(line[22])
                values = tuple(
                    Decimal(t.replace("D", "E").replace("d", "e")) for t in line[23:].split()
                )
                if (
                    n not in _RECORD_COUNTS[kind]
                    or n != len(values)
                    or not all(x.is_finite() for x in values)
                ):
                    raise ValueError(f"{kind} bad value count or nonfinite data")
                if satellite not in header.satellites:
                    raise ValueError(f"{kind} has unknown satellite {satellite!r}")
                if (kind, satellite) in records:
                    raise ValueError(f"duplicate {kind} {satellite}")
                records[kind, satellite] = OrbexRecord(kind, satellite, flags, values)
        except ParseError:
            raise
        except (ValueError, InvalidOperation, IndexError) as exc:
            raise ParseError(f"ORBEX line {line_no}: {exc}") from exc
    else:
        raise ParseError("ORBEX missing EPHEMERIS/DATA close marker")
    for _, line in rows:
        if line.strip() and not line.startswith("*"):
            if line.strip() == "%END_ORBEX":
                return
            break
    raise ParseError("ORBEX missing %END_ORBEX")


class OrbexReader(TextReader):
    """Records retain the document's units, flags and decimal precision."""

    @classmethod
    def iter_records(cls, stream: TextIO):
        """Yield ephemeris epochs incrementally, preserving file time and record precision."""
        rows = enumerate((line.rstrip("\r\n") for line in stream), 1)
        _, header = _start(rows)
        yield from _read_epochs(rows, header)

    @classmethod
    def parse(cls, stream: TextIO, **options) -> OrbexFile:
        """Read an ORBEX 0.09 product into a header and tuple of epochs."""
        source: list[str] = []
        rows = enumerate((line.rstrip("\r\n") for line in capture_lines(stream, source)), 1)
        version, header = _start(rows)
        epochs = tuple(_read_epochs(rows, header))
        if any(line.strip() and not line.startswith("*") for _, line in rows):
            raise ParseError("ORBEX data following %END_ORBEX")
        return OrbexFile(version, header, epochs, tuple(source))


__all__ = ["OrbexEpoch", "OrbexFile", "OrbexHeader", "OrbexReader", "OrbexRecord", "OrbexWriter"]


def _orbex_header(data):
    header = data.header
    marker = "+EPHEMERIS/DATA"
    source = data.source_lines
    # Preserve only the header framing and comments, never source ephemerides.
    if marker in source:
        lines = source[:source.index(marker) + 1]
    else:
        def block(name, values):
            return (f"+{name}", *values, f"-{name}")

        lines = (
            "%=ORBEX  0.09", "%%",
            *block("FILE/DESCRIPTION", (f" {k:<19} {v}" for k, v in header.description.items())),
            *block("SATELLITE/ID_AND_DESCRIPTION", (f" {k:3}    {v}" for k, v in header.satellites.items())),
            *(row for key, values in header.optional_blocks.items() for row in block(key, values)),
            marker,
        )
    check_lines(lines)
    if _start(iter(enumerate(lines, 1))) != (data.version, header):
        raise ParseError("ORBEX source header conflicts with the model")
    stamp = f"* Written by {writer_software()}"
    return lines if stamp in lines else (*lines[:2], stamp, *lines[2:])


def _orbex_number(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite() or abs(value.adjusted()) > 99:
        raise ParseError("ORBEX expects bounded finite Decimal values")
    token = str(value)
    if len(token) > 19:
        token = f"{value:.12E}"
    if len(token) > 19 or Decimal(token) != value:
        raise ParseError("ORBEX value does not fit the native field exactly")
    return f"{token:>19}"


def _orbex_body(data):
    previous = None
    previous_time = None
    times = []
    cadence = data.header.description.get("EPOCH_INTERVAL")
    interval = None
    if cadence is not None and cadence.strip() != "IRREGULAR":
        try:
            numeric = Decimal(cadence.strip())
            if not numeric.is_finite() or numeric <= 0:
                raise ValueError("interval must be positive")
            interval = Fraction(numeric)
        except (InvalidOperation, ValueError) as exc:
            raise ParseError("ORBEX invalid EPOCH_INTERVAL declaration") from exc
    for block in data.epochs:
        epoch = block.epoch
        key = (epoch.year, epoch.month, epoch.day, epoch.hour, epoch.minute, epoch.second)
        seconds = f"{epoch.second:15.12f}"
        if (
            epoch.system != data.header.time_system or len(seconds) != 15
            or Decimal(seconds) != epoch.second or (previous is not None and key <= previous)
        ):
            raise ParseError("ORBEX epoch is not ordered, exact or in the header time scale")
        if interval is not None:
            day = date(epoch.year, epoch.month, epoch.day).toordinal()
            now = day * 86400 + epoch.hour * 3600 + epoch.minute * 60 + Fraction(epoch.second)
            if previous_time is not None and now - previous_time != interval:
                raise ParseError("ORBEX epoch spacing disagrees with EPOCH_INTERVAL")
            previous_time = now
        times.append(key)
        previous = key
        keys = {(r.type, r.satellite) for r in block.records}
        if (
            not 1 <= block.satellite_count <= 999
            or len({r.satellite for r in block.records}) != block.satellite_count
            or len(keys) != len(block.records)
        ):
            raise ParseError("ORBEX invalid satellite count or duplicate record")
        yield (
            f"## {epoch.year:04d} {epoch.month:02d} {epoch.day:02d} {epoch.hour:02d} "
            f"{epoch.minute:02d} {seconds} {block.satellite_count:3d}"
        )
        for row in block.records:
            if (
                len(row.values) not in _RECORD_COUNTS.get(row.type, ())
                or len(row.satellite) != 3 or row.satellite not in data.header.satellites
                or not row.satellite.isascii() or not row.satellite.isalnum()
                or len(row.flags) != 14 or not row.flags.isascii()
                or any(ord(c) < 32 for c in row.flags)
            ):
                raise ParseError("ORBEX invalid record type, count, satellite or flags")
            yield f" {row.type} {row.satellite}{row.flags}{len(row.values)} " + " ".join(
                _orbex_number(v) for v in row.values
            )
    if times:
        for label, actual in zip(("START_TIME", "END_TIME"), (times[0], times[-1]), strict=True):
            if label in data.header.description:
                parts = data.header.description[label].split()[:6]
                try:
                    expected = (*map(int, parts[:5]), Decimal(parts[5]))
                except (ValueError, InvalidOperation, IndexError) as exc:
                    raise ParseError(f"ORBEX invalid {label} declaration") from exc
                if expected != actual:
                    raise ParseError(f"ORBEX epoch bounds conflict with {label}")
    yield "-EPHEMERIS/DATA"
    yield "%END_ORBEX"


class OrbexWriter:
    """Write ORBEX 0.09 ephemerides from exact typed epoch and data records."""

    @staticmethod
    def write(data: OrbexFile, destination: str | Path | TextIO) -> None:
        """Write native-unit records while preserving their declared source context."""
        if not isinstance(data, OrbexFile) or data.version != "0.09" or not data.epochs:
            raise ParseError("ORBEX writer requires a supported product with ephemerides")
        header = _orbex_header(data)
        # Validate before writing to a caller-owned stream; paths remain atomic.
        body = tuple(_orbex_body(data))
        write_text(destination, lambda stream: stream.writelines(
            row + "\n" for row in (*header, *body)
        ))
