"""Reader for ORBEX 0.09 orbit, clock and attitude products."""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem
from ..preserved import capture_lines, write_preserved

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


class OrbexWriter:
    """Export parsed ORBEX 0.09 without modifying ephemeris records."""

    @staticmethod
    def write(data: OrbexFile, destination: str | Path | TextIO) -> None:
        """Write the source product and add a comment below the two magic records."""
        write_preserved(data, destination, OrbexFile, OrbexReader, comment="* {stamp}", index=2)
