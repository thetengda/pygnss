"""SINEX solution products and IGS satellite metadata."""

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError
from ...models.time import Epoch, TimeSystem
from .base import Block, Header, epoch, frame, header, number
from .writer import serialize_sinex


@dataclass(frozen=True, slots=True)
class Site:
    """One SITE/ID entry with optional angles in decimal degrees and height in metres."""

    code: str
    point: str
    domes: str
    technique: str
    description: str
    longitude_degrees: Decimal | None
    latitude_degrees: Decimal | None
    height_m: Decimal | None


@dataclass(frozen=True, slots=True)
class Estimate:
    """An estimate or a priori value and uncertainty in the declared source unit."""

    index: int
    parameter: str
    site: str
    point: str
    solution: str
    epoch: Epoch | None
    unit: str
    constraint: str
    value: Decimal
    standard_deviation: Decimal | None


@dataclass(frozen=True, slots=True)
class SiteEpoch:
    """Observation interval and mean epoch for a site solution; zero sentinels are None."""

    site: str
    point: str
    solution: str
    technique: str
    start: Epoch | None
    end: Epoch | None
    mean: Epoch | None


@dataclass(frozen=True, slots=True)
class SiteEquipment:
    """A receiver, antenna, or eccentricity validity record with optional metre offsets."""

    site: str
    point: str
    solution: str
    technique: str
    start: Epoch | None
    end: Epoch | None
    designation: str
    serial: str
    firmware: str
    eccentricity_m: tuple[Decimal, Decimal, Decimal] | None
    kind: str = ""


@dataclass(frozen=True, slots=True)
class MatrixRow:
    """Consecutive coefficients starting at the given one-based row and column."""

    row: int
    column: int
    values: tuple[Decimal, ...]


@dataclass(frozen=True, slots=True)
class Matrix:
    """A triangular SINEX matrix in its declared representation and source units."""

    block: str
    triangle: str
    representation: str
    rows: tuple[MatrixRow, ...]


@dataclass(frozen=True, slots=True)
class SatelliteMetadata:
    """An SVN record with kind-dependent fields in source units and optional validity."""

    kind: str
    svn: str
    start: Epoch | None
    end: Epoch | None
    values: tuple[object, ...]
    comment: str


@dataclass(frozen=True, slots=True)
class Sinex:
    """Typed site, solution, and satellite records alongside all raw source blocks."""

    version: str
    header: Header
    blocks: tuple[Block, ...]
    sites: tuple[Site, ...]
    estimates: tuple[Estimate, ...]
    apriori: tuple[Estimate, ...]
    epochs: tuple[SiteEpoch, ...]
    equipment: tuple[SiteEquipment, ...]
    matrices: tuple[Matrix, ...]
    statistics: tuple[tuple[str, Decimal], ...]
    satellites: tuple[SatelliteMetadata, ...]
    source_lines: tuple[str, ...] = field(default=(), compare=False, repr=False)


def _dec(value: str) -> Decimal:
    result = number(value, required=True)
    assert result is not None
    return result


def _dms(field: str) -> Decimal | None:
    if not field.strip():
        return None
    d, m, s = field.split()
    if not (0 <= _dec(m) < 60 and 0 <= _dec(s) < 60):
        raise ParseError("invalid angular minutes or seconds")
    return (-1 if d.startswith("-") else 1) * (abs(_dec(d)) + _dec(m) / 60 + _dec(s) / 3600)


def _site(line: str) -> Site:
    return Site(
        line[1:5].strip(),
        line[6:8].strip(),
        line[9:18].strip(),
        line[19:20],
        line[21:43].strip(),
        _dms(line[44:55]),
        _dms(line[56:67]),
        number(line[68:75]),
    )


def _estimate(line: str) -> Estimate:
    return Estimate(
        int(line[1:6]),
        line[7:13].strip(),
        line[14:18].strip(),
        line[19:21].strip(),
        line[22:26].strip(),
        epoch(line[27:39]),
        line[40:44].strip(),
        line[45:46],
        _dec(line[47:68]),
        number(line[69:80]),
    )


def _site_epoch(line: str) -> SiteEpoch:
    fields = line.split()
    return SiteEpoch(*fields[:4], *(epoch(value) for value in fields[4:7]))


def _equipment(line: str, kind: str) -> SiteEquipment:
    # Standard SINEX equipment prefix has fixed widths, including blank codes.
    common = (
        line[1:5].strip(),
        line[6:8].strip(),
        line[9:13].strip(),
        line[14:15],
        epoch(line[16:28]),
        epoch(line[29:41]),
    )
    if kind == "SITE/ECCENTRICITY":
        names = line[42:].split()
        return SiteEquipment(*common, names[0], "", "", tuple(_dec(v) for v in names[1:4]), kind)
    return SiteEquipment(
        *common,
        line[42:62].strip(),
        line[63:68].strip(),
        line[69:].strip() if kind == "SITE/RECEIVER" else "",
        None,
        kind,
    )


def _satellite(line: str, block: str) -> SatelliteMetadata:
    kind = block.partition("/")[2]
    svn = line[1:5].strip()
    if kind == "IDENTIFIER":
        # Satellite block names can contain spaces.
        norad = line[16:22].strip()
        values = (line[6:15].strip(), int(norad) if norad.isdigit() else None, line[23:38].strip())
        return SatelliteMetadata(kind, svn, None, None, values, line[39:].strip())
    if kind == "ECCENTRICITY":
        f = line[27:].split(maxsplit=4)
        return SatelliteMetadata(
            kind,
            svn,
            None,
            None,
            (line[6:26].strip(), f[0], *(_dec(v) for v in f[1:4])),
            f[4] if len(f) == 5 else "",
        )
    system = TimeSystem.UNKNOWN  # The public file does not label individual epoch scales.
    start, end = epoch(line[6:20], system), epoch(line[21:35], system)
    n = {"PLANE": 2, "PRN": 1, "FREQUENCY_CHANNEL": 1, "MASS": 1, "COM": 3, "TX_POWER": 1}[kind]
    fields = line[36:].split(maxsplit=n)
    values = tuple(fields[:n]) if kind in ("PLANE", "PRN") else tuple(_dec(v) for v in fields[:n])
    if len(values) != n:
        raise ParseError("incomplete satellite metadata record")
    return SatelliteMetadata(kind, svn, start, end, values, fields[n] if len(fields) > n else "")


class SinexReader(TextReader):
    """Read SINEX solution files and IGS satellite metadata into typed records."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> Sinex:
        """Parse a text stream; unknown blocks are retained and malformed known rows raise ParseError."""
        source: list[str] = []
        version, raw, blocks = frame(
            stream, "SNX", lambda v: v in ("2.01", "2.02", "1.10"), source_lines=source
        )
        rows: dict[str, list] = {}
        matrices = []
        sat = []
        sats = {
            "IDENTIFIER",
            "PLANE",
            "PRN",
            "FREQUENCY_CHANNEL",
            "MASS",
            "COM",
            "ECCENTRICITY",
            "TX_POWER",
        }
        for block in blocks:
            name = block.name
            parser = {
                "SITE/ID": _site,
                "SOLUTION/ESTIMATE": _estimate,
                "SOLUTION/APRIORI": _estimate,
                "SOLUTION/EPOCHS": _site_epoch,
            }.get(name)
            matrix = name in {
                "SOLUTION/MATRIX_ESTIMATE",
                "SOLUTION/MATRIX_APRIORI",
                "SOLUTION/NORMAL_EQUATION_MATRIX",
            }
            if name in {"SITE/ANTENNA", "SITE/RECEIVER", "SITE/ECCENTRICITY"}:
                parser = lambda line, name=name: _equipment(line, name)
            elif name.startswith("SATELLITE/") and name.partition("/")[2] in sats:
                parser = lambda line, name=name: _satellite(line, name)
            elif matrix:

                def parser(line):
                    fields = line.split()
                    return MatrixRow(
                        int(fields[0]), int(fields[1]), tuple(_dec(x) for x in fields[2:])
                    )
            elif name == "SOLUTION/STATISTICS":

                def parser(line):
                    label, value = line.strip().rsplit(maxsplit=1)
                    return label, _dec(value)

            if parser is None:
                continue
            data = []
            for line_no, line in block.records():
                try:
                    data.append(parser(line))
                except (ValueError, IndexError) as exc:
                    raise ParseError(f"{name} line {line_no}: {exc}") from exc
            if matrix:
                triangle, *remainder = block.arguments
                matrices.append(
                    Matrix(name, triangle, remainder[0] if remainder else "", tuple(data))
                )
            elif name.startswith("SATELLITE/"):
                sat.extend(data)
            else:
                rows.setdefault(name, []).extend(data)

        equipment = tuple(
            item
            for name in ("SITE/RECEIVER", "SITE/ANTENNA", "SITE/ECCENTRICITY")
            for item in rows.get(name, [])
        )
        return Sinex(
            version,
            header(raw),
            blocks,
            tuple(rows.get("SITE/ID", [])),
            tuple(rows.get("SOLUTION/ESTIMATE", [])),
            tuple(rows.get("SOLUTION/APRIORI", [])),
            tuple(rows.get("SOLUTION/EPOCHS", [])),
            equipment,
            tuple(matrices),
            tuple(rows.get("SOLUTION/STATISTICS", [])),
            tuple(sat),
            tuple(source),
        )


class SatelliteSinexReader(SinexReader):
    """IGS metadata extension; the actual envelope normally says SINEX 2.02."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> Sinex:
        """Parse the stream and reject files without any satellite metadata block."""
        data = super().parse(stream, **options)
        if not any(block.name.startswith("SATELLITE/") for block in data.blocks):
            raise ParseError("no satellite metadata blocks found")
        return data


class SinexWriter:
    """Export parsed SINEX solutions and preserve all raw blocks."""

    @classmethod
    def write(cls, data: Sinex, destination: str | Path | TextIO) -> None:
        """Write modeled block data in its source version."""
        if not isinstance(data, Sinex):
            raise ParseError("SINEX writer requires a Sinex product")
        serialize_sinex(data, destination, cls._reader)

    _reader = SinexReader


class SatelliteSinexWriter(SinexWriter):
    """Apply the satellite metadata profile before exporting SINEX."""

    _reader = SatelliteSinexReader
