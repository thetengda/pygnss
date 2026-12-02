"""Ocean loading coefficients in the BLQ convention of IERS Technical Note 36."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError

CONSTITUENTS = ("M2", "S2", "N2", "K2", "K1", "O1", "P1", "Q1", "Mf", "Mm", "Ssa")
AXES = ("up", "west", "south")


@dataclass(frozen=True, slots=True)
class BlqStation:
    """BLQ station coefficients: three rows each in up, west and south order."""

    name: str
    amplitude_m: tuple[tuple[Decimal, ...], ...]
    phase_lag_deg: tuple[tuple[Decimal, ...], ...]
    comments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BlqFile:
    """BLQ file with file-level comments and one or more station coefficient blocks."""

    version: None
    header: tuple[str, ...]
    stations: tuple[BlqStation, ...]


class BlqReader(TextReader):
    """BLQ: each station has 3×11 amplitudes (m), then 3×11 phase lags (degrees)."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> BlqFile:
        """Read 11 constituent amplitudes in meters and phase lags in degrees per component."""
        header: list[str] = []
        stations: list[BlqStation] = []
        comments: list[str] = []
        rows: list[tuple[Decimal, ...]] = []
        name: str | None = None
        for number, raw in enumerate(stream, 1):
            line = raw.strip()
            if not line:
                continue
            if line.startswith("$"):
                (comments if name is not None else header).append(raw.rstrip("\n\r"))
                continue
            if name is None:
                if line.upper().startswith(("END TABLE", "END OF TABLE")):
                    break
                if len(line.split()) != 1 or not line[0].isalpha():
                    raise ParseError(f"BLQ line {number}: expected station label")
                name = line
                continue
            try:
                row = tuple(Decimal(v) for v in line.split())
            except InvalidOperation as exc:
                raise ParseError(f"BLQ line {number}: invalid coefficient") from exc
            if len(row) != len(CONSTITUENTS) or not all(v.is_finite() for v in row):
                raise ParseError(f"BLQ line {number}: expected 11 finite coefficients")
            if len(rows) < 3 and any(v < 0 for v in row):
                raise ParseError(f"BLQ line {number}: displacement amplitude cannot be negative")
            rows.append(row)
            if len(rows) == 6:
                stations.append(BlqStation(name, tuple(rows[:3]), tuple(rows[3:]), tuple(comments)))
                name, comments, rows = None, [], []
        if name is not None:
            raise ParseError(f"BLQ station {name}: truncated coefficient block")
        if not stations:
            raise ParseError("BLQ file has no station coefficient data")
        return BlqFile(None, tuple(header), tuple(stations))
