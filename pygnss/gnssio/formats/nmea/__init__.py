"""Standard GNSS NMEA sentences with validated checksums and raw fields."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from ...core.base import TextReader
from ...core.exceptions import ParseError
from ...models.time import Epoch, TimeSystem

_ID = re.compile(r"^[A-Z0-9]{5}$")


@dataclass(frozen=True, slots=True)
class Sentence:
    """Talker, sentence type, source fields, typed values and optional XOR checksum."""

    talker: str
    kind: str
    fields: tuple[str, ...]
    values: dict[str, Any]
    checksum: int | None
    raw: str


@dataclass(frozen=True, slots=True)
class NmeaData:
    """Ordered sentences from a single NMEA stream."""

    records: tuple[Sentence, ...]
    version: str | None = None
    header: None = None


def _decimal(field):
    if not field:
        return None
    val = Decimal(field)
    if not val.is_finite():
        raise ValueError("non-finite numeric field")
    return val


def _int(field):
    return int(field) if field else None


def _time(field):
    if not field:
        return None
    if not re.fullmatch(r"\d{6}(?:\.\d+)?", field):
        raise ValueError("invalid UTC time")
    h, m, s = int(field[:2]), int(field[2:4]), Decimal(field[4:])
    Epoch(2000, 1, 1, h, m, s, TimeSystem.UTC)
    return h, m, s


def _coord(value, hemisphere, lat):
    if not value and not hemisphere:
        return None
    n = 2 if lat else 3
    if not re.fullmatch(r"\d{" + str(n + 2) + r"}(?:\.\d+)?", value):
        raise ValueError("invalid degrees/minutes coordinate")
    allowed = "NS" if lat else "EW"
    if hemisphere not in allowed or len(hemisphere) != 1:
        raise ValueError("invalid hemisphere")
    degrees, minutes = int(value[:n]), Decimal(value[n:])
    limit = 90 if lat else 180
    if minutes >= 60 or degrees > limit or (degrees == limit and minutes):
        raise ValueError("coordinate outside valid range")
    coord = Decimal(degrees) + minutes / 60
    return -coord if hemisphere in "SW" else coord


def _positions(a, i):
    return {
        "latitude_deg": _coord(a[i], a[i + 1], True),
        "longitude_deg": _coord(a[i + 2], a[i + 3], False),
    }


def _decode(code, a):
    if code == "GGA":
        return {
            **_positions(a, 1),
            "utc": _time(a[0]),
            "quality": _int(a[5]),
            "satellites": _int(a[6]),
            "hdop": _decimal(a[7]),
            "altitude_msl_m": _decimal(a[8]),
            "geoid_separation_m": _decimal(a[10]),
            "differential_age_s": _decimal(a[12]),
            "station_id": a[13] or None,
        }
    if code == "GLL":
        return {**_positions(a, 0), "utc": _time(a[4]), "status": a[5]}
    if code == "RMC":
        clock = _time(a[0])
        stamp = a[8]
        epoch = None
        if stamp:
            if not re.fullmatch(r"\d{6}", stamp):
                raise ValueError("invalid RMC date")
            yy = int(stamp[4:])
            day = date(2000 + yy if yy < 80 else 1900 + yy, int(stamp[2:4]), int(stamp[:2]))
            if clock:
                epoch = Epoch(day.year, day.month, day.day, *clock, TimeSystem.UTC)
        return {
            **_positions(a, 2),
            "utc": clock,
            "epoch": epoch,
            "status": a[1],
            "speed_knots": _decimal(a[6]),
            "track_true_deg": _decimal(a[7]),
        }
    if code == "ZDA":
        clock = _time(a[0])
        y, m, d = int(a[3]), int(a[2]), int(a[1])
        return {
            "epoch": Epoch(y, m, d, *clock, TimeSystem.UTC),
            "zone_hours": _int(a[4]),
            "zone_minutes": _int(a[5]),
        }
    if code == "VTG":
        return {
            "track_true_deg": _decimal(a[0]),
            "track_magnetic_deg": _decimal(a[2]),
            "speed_knots": _decimal(a[4]),
            "speed_kmh": _decimal(a[6]),
        }
    if code == "GSA":
        return {
            "mode": a[0],
            "fix_type": _int(a[1]),
            "satellites": tuple(x for x in a[2:14] if x),
            "pdop": _decimal(a[14]),
            "hdop": _decimal(a[15]),
            "vdop": _decimal(a[16]),
            "system_id": _int(a[17]) if len(a) > 17 else None,
        }
    if code == "GSV":
        n, page, total = int(a[0]), int(a[1]), int(a[2])
        if not 1 <= page <= n or total < 0:
            raise ValueError("invalid GSV page")
        tail = a[3:]
        if len(tail) % 4 not in (0, 1):
            raise ValueError("invalid GSV satellite field group")
        nsat = len(tail) // 4
        return {
            "pages": n,
            "page": page,
            "in_view": total,
            "satellites": tuple(
                (tail[4 * i] or None, *(_int(x) for x in tail[4 * i + 1 : 4 * i + 4]))
                for i in range(nsat)
            ),
            "signal_id": _int(tail[-1]) if len(tail) % 4 else None,
        }
    return {}


class NmeaReader(TextReader):
    """Read GNSS NMEA 0183 sentences and check their XOR checksums."""

    @classmethod
    def iter_records(cls, stream, *, require_checksum=True):
        """Yield GGA/GLL/GSA/GSV/RMC/VTG/ZDA and preserve unknown sentences as raw fields."""
        for n, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            try:
                if not line.startswith("$"):
                    raise ValueError("expected dollar sign")
                body, star, tail = line[1:].partition("*")
                checksum = None
                if star:
                    if not re.fullmatch(r"[0-9A-Fa-f]{2}", tail):
                        raise ValueError("invalid checksum field")
                    checksum = int(tail, 16)
                    check = 0
                    for b in body.encode("ascii"):
                        check ^= b
                    if check != checksum:
                        raise ValueError("checksum mismatch")
                elif require_checksum:
                    raise ValueError("missing checksum")
                tag, *fields = body.split(",")
                if not _ID.fullmatch(tag) and not re.fullmatch(r"P[A-Z0-9]{3,}", tag):
                    raise ValueError("invalid NMEA identifier")
                talker, kind = ("P", tag[1:]) if tag.startswith("P") else (tag[:2], tag[2:])
                yield Sentence(
                    talker,
                    kind,
                    tuple(fields),
                    _decode(kind, fields) if talker != "P" else {},
                    checksum,
                    line,
                )
            except (ValueError, IndexError, InvalidOperation, TypeError) as exc:
                raise ParseError(f"NMEA line {n}: {exc}") from exc

    @classmethod
    def parse(cls, stream, **options):
        """Materialize all sentences; UTC epochs are tagged only when a date is available."""
        records = tuple(cls.iter_records(stream, **options))
        if not records:
            raise ParseError("no NMEA sentences")
        return NmeaData(records)
