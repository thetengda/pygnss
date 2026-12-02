"""RINEX meteorological observations in the native data units."""

from dataclasses import dataclass
from decimal import InvalidOperation

from ...models.time import Epoch, TimeSystem
from .base import Lines, RinexHeader, calendar, number

_UNITS = {
    "PR": "hPa",
    "TD": "degC",
    "HR": "%",
    "ZW": "mm",
    "ZD": "mm",
    "ZT": "mm",
    "WD": "deg",
    "WS": "m/s",
    "RI": "0.1 mm",
    "HI": "indicator",
}


@dataclass(frozen=True, slots=True)
class MeteorologicalSample:
    """A native-unit weather observation; a blank numerical field is None."""

    code: str
    value: float | None

    @property
    def unit(self) -> str | None:
        """Return the RINEX physical unit, or None for an unrecognized code."""
        return _UNITS.get(self.code)


@dataclass(frozen=True, slots=True)
class MeteorologicalRecord:
    """One GPS-time weather epoch with samples in the declared header order."""

    epoch: Epoch
    samples: tuple[MeteorologicalSample, ...]


def _short_year(version: str) -> bool:
    """Use the two-digit MET year through RINEX 3.01."""
    return version.startswith("2.") or version in {"3.00", "3.01"}


def iter_meteorology(lines: Lines, header: RinexHeader):
    """Yield native-unit weather samples, handling pre-3.02 dates and continuations."""
    short = _short_year(header.version)
    prefix = 18 if short else 20
    codes = header.observation_types["*"]
    for line in lines:
        if not line.strip():
            continue
        try:
            epoch = calendar(line[:prefix].split(), TimeSystem.GPS, short_year=short)
            row = line
            start = prefix
            fields = []
            for j, code in enumerate(codes):
                if j == 8 or (j > 8 and (j - 8) % 10 == 0):
                    if row[start:].strip():
                        raise ValueError("too many meteorological data fields")
                    row = lines.require("meteorological continuation")
                    if row[:4].strip():
                        raise ValueError("invalid meteorological continuation")
                    start = 4
                fields.append(MeteorologicalSample(code, number(row[start : start + 7])))
                start += 7
            if row[start:].strip():
                raise ValueError("extra meteorological data fields")
            yield MeteorologicalRecord(epoch, tuple(fields))
        except (ValueError, InvalidOperation) as exc:
            raise lines.error(str(exc)) from exc
