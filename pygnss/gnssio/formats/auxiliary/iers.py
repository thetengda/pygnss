"""IERS finals2000A (Bulletin A/B daily series) and modern EOP 20 C04 tables."""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError

_MJD_ORIGIN = date(1858, 11, 17)
_A = (
    (18, 27),
    (27, 36),
    (37, 46),
    (46, 55),
    (58, 68),
    (68, 78),
    (79, 86),
    (86, 93),
    (97, 106),
    (106, 115),
    (116, 125),
    (125, 134),
)
_B = ((134, 144), (144, 154), (154, 165), (165, 175), (175, 185))
_C04_FORMAT = re.compile(r"(?:EOP\s*(?:\(IERS\)\s*)?)?(20u\d\d|20)\s*C04", re.IGNORECASE)


def _number(value: str) -> Decimal | None:
    if not value.strip():
        return None
    x = Decimal(value)
    if not x.is_finite():
        raise ValueError("nonfinite number")
    return x


@dataclass(frozen=True, slots=True)
class FinalsRecord:
    """Daily UTC Earth-orientation record; unavailable source fields remain None, flags I or P."""

    date_utc: date
    mjd_utc: Decimal
    polar_motion_flag: str | None
    ut1_flag: str | None
    nutation_flag: str | None
    x_arcsec: Decimal | None
    sigma_x_arcsec: Decimal | None
    y_arcsec: Decimal | None
    sigma_y_arcsec: Decimal | None
    ut1_utc_s: Decimal | None
    sigma_ut1_utc_s: Decimal | None
    lod_ms: Decimal | None
    sigma_lod_ms: Decimal | None
    dx_mas: Decimal | None
    sigma_dx_mas: Decimal | None
    dy_mas: Decimal | None
    sigma_dy_mas: Decimal | None
    bulletin_b_x_arcsec: Decimal | None
    bulletin_b_y_arcsec: Decimal | None
    bulletin_b_ut1_utc_s: Decimal | None
    bulletin_b_dx_mas: Decimal | None
    bulletin_b_dy_mas: Decimal | None


@dataclass(frozen=True, slots=True)
class FinalsProduct:
    """Machine-readable finals2000A daily Earth-orientation series."""

    version: str
    header: tuple[str, ...]
    records: tuple[FinalsRecord, ...]


class IersFinalsReader(TextReader):
    """Read the machine-readable finals2000A format, not the bulletin text PDF."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> FinalsProduct:
        """Read Bulletin A and Bulletin B columns in their published fixed-width units."""
        records: list[FinalsRecord] = []
        for number, raw in enumerate(stream, 1):
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            try:
                mjd = Decimal(line[7:15])
                day = _MJD_ORIGIN + timedelta(days=int(mjd))
                if (day.year % 100, day.month, day.day) != tuple(
                    int(line[i : i + 2]) for i in (0, 2, 4)
                ):
                    raise ValueError("calendar date inconsistent with MJD")
                flags = tuple(line[i : i + 1].strip() or None for i in (16, 57, 95))
                if not all(v in ("I", "P", None) for v in flags):
                    raise ValueError("invalid IERS I/P flag")
                values = tuple(_number(line[start:end]) for start, end in _A + _B)
            except (InvalidOperation, ValueError, OverflowError) as exc:
                raise ParseError(f"IERS finals2000A line {number}: {exc}") from exc
            records.append(FinalsRecord(day, mjd, *flags, *values))
        if not records:
            raise ParseError("IERS finals2000A has no date records")
        return FinalsProduct("finals2000A", (), tuple(records))


@dataclass(frozen=True, slots=True)
class C04Record:
    """Modern C04 daily or midday EOP in arcseconds and seconds, referenced to UTC."""

    date_utc: date
    hour_utc: int
    mjd_utc: Decimal
    x_arcsec: Decimal
    y_arcsec: Decimal
    ut1_utc_s: Decimal
    cpo1_arcsec: Decimal
    cpo2_arcsec: Decimal
    xp_rate_arcsec_per_day: Decimal
    yp_rate_arcsec_per_day: Decimal
    lod_s: Decimal
    sigma_x_arcsec: Decimal
    sigma_y_arcsec: Decimal
    sigma_ut1_utc_s: Decimal
    sigma_cpo1_arcsec: Decimal
    sigma_cpo2_arcsec: Decimal
    sigma_xp_rate_arcsec_per_day: Decimal
    sigma_yp_rate_arcsec_per_day: Decimal
    sigma_lod_s: Decimal


@dataclass(frozen=True, slots=True)
class C04Product:
    """IERS C04 series with an explicit dX/dY or dPsi/dEps convention."""

    version: str
    header: tuple[str, ...]
    celestial_pole_columns: tuple[str, str]
    records: tuple[C04Record, ...]


class IersC04Reader(TextReader):
    """Read EOP 20 C04 and 20uNN C04 dX/dY or dPsi/dEps modern text series."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> C04Product:
        """Read C04 rows and validate agreement between their UTC calendar and MJD fields."""
        header: list[str] = []
        records: list[C04Record] = []
        version = None
        columns = None
        for number, raw in enumerate(stream, 1):
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                header.append(raw.rstrip("\r\n"))
                if match := _C04_FORMAT.search(line):
                    version = match[1]
                low = line.casefold()
                if "dpsi" in low and "deps" in low:
                    columns = ("dPsi", "dEps")
                elif re.search(r"\bdx\b", low) and re.search(r"\bdy\b", low):
                    columns = ("dX", "dY")
                continue
            if version is None:
                raise UnsupportedFormatError(
                    "unrecognized IERS C04 layout (expected EOP 20/20uNN C04)"
                )
            try:
                tokens = line.split()
                if len(tokens) != 21:
                    raise ValueError("expected 21 fields")
                y, m, d, h = (int(v) for v in tokens[:4])
                day = date(y, m, d)
                mjd, *values = (Decimal(v) for v in tokens[4:])
                if h not in (0, 12) or mjd != (day - _MJD_ORIGIN).days + Decimal(h) / 24:
                    raise ValueError("calendar date/hour inconsistent with MJD")
                if not all(v.is_finite() for v in values):
                    raise ValueError("nonfinite parameter")
            except (ValueError, InvalidOperation) as exc:
                raise ParseError(f"IERS C04 line {number}: {exc}") from exc
            records.append(C04Record(day, h, mjd, *values))
        if not records or not columns:
            raise ParseError(
                "IERS C04 lacks records or an explicit celestial-pole column declaration"
            )
        return C04Product(version, tuple(header), columns, tuple(records))
