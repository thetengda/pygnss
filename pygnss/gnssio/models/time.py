"""Exact calendar seconds and explicit time-scale conversion."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import TextIO

from ..core.exceptions import ParseError

_DAY = Decimal(86400)
_WEEK = 7 * _DAY
_NTP_ORIGIN = date(1900, 1, 1)


class TimeSystem(StrEnum):
    """Reference time-scale tags carried with scientific epochs."""

    GPS = "GPS"
    UTC = "UTC"
    GAL = "GAL"
    BDT = "BDT"
    GLO = "GLO"
    QZS = "QZS"
    IRN = "IRN"
    UNKNOWN = "UNKNOWN"


def _split(value: Decimal, modulus: Decimal) -> tuple[int, Decimal]:
    n = int(value // modulus)
    remainder = value - n * modulus
    return (n - 1, remainder + modulus) if remainder < 0 else (n, remainder)


@dataclass(frozen=True, slots=True)
class Epoch:
    """Calendar label; second is Decimal and may be 60 on a leap-minute."""

    year: int
    month: int
    day: int
    hour: int = 0
    minute: int = 0
    second: Decimal = Decimal(0)
    system: TimeSystem = TimeSystem.UNKNOWN

    def __post_init__(self):
        """Validate and normalize the constructed time label or leap table."""
        date(self.year, self.month, self.day)
        second = Decimal(str(self.second))
        system = TimeSystem(self.system)
        if not 0 <= self.hour <= 23 or not 0 <= self.minute <= 59:
            raise ValueError("invalid clock label")
        limit = 61 if system in (TimeSystem.UTC, TimeSystem.GLO, TimeSystem.UNKNOWN) else 60
        if not second.is_finite() or not 0 <= second < limit:
            raise ValueError("invalid second for time system")
        if second >= 60 and (self.hour, self.minute) != (23, 59):
            raise ValueError("a UTC-style leap second must be at 23:59")
        object.__setattr__(self, "second", second)
        object.__setattr__(self, "system", system)

    @classmethod
    def from_year_doy(
        cls, year: int, doy: int, seconds=0, system: TimeSystem = TimeSystem.UNKNOWN
    ) -> Epoch:
        """Interpret day of year as one-based; day 000 is never a date."""
        d = date(year, 1, 1) + timedelta(days=doy - 1)
        seconds = Decimal(str(seconds))
        if d.year != year or not seconds.is_finite() or not 0 <= seconds < 86401:
            raise ValueError("invalid day of year or seconds of day")
        if seconds >= 86400:
            return cls(year, d.month, d.day, 23, 59, 60 + seconds - _DAY, system)
        hour, rest = _split(seconds, Decimal(3600))
        minute, second = _split(rest, Decimal(60))
        return cls(year, d.month, d.day, hour, minute, second, system)

    def _naive_seconds(self) -> Decimal:
        return (
            Decimal(date(self.year, self.month, self.day).toordinal()) * _DAY
            + self.hour * 3600
            + self.minute * 60
            + self.second
        )

    @classmethod
    def _from_seconds(cls, seconds: Decimal, system: TimeSystem) -> Epoch:
        ordinal, sod = _split(seconds, _DAY)
        d = date.fromordinal(ordinal)
        return cls.from_year_doy(d.year, d.timetuple().tm_yday, sod, system)

    @classmethod
    def from_week_tow(cls, week: int, tow, system: TimeSystem = TimeSystem.GPS) -> Epoch:
        """Build a label from a full GNSS week and Decimal seconds of week."""
        system = TimeSystem(system)
        start = _week_origin(system)
        tow = Decimal(str(tow))
        if not isinstance(week, int) or week < 0 or not tow.is_finite() or not 0 <= tow < _WEEK:
            raise ValueError("invalid week or time of week")
        return cls._from_seconds(start + week * _WEEK + tow, system)

    def to_week_tow(self) -> tuple[int, Decimal]:
        """Return full week and seconds elapsed from the named system's week origin."""
        elapsed = self._naive_seconds() - _week_origin(self.system)
        if elapsed < 0:
            raise ValueError("epoch is before this system's week origin")
        return _split(elapsed, _WEEK)

    def to_mjd(self) -> Decimal:
        """Calendar MJD in this epoch's scale; UTC leap days need a leap table."""
        if self.second >= 60:
            raise ValueError("use a leap table to represent the UTC leap-second instant")
        return self._naive_seconds() / _DAY - date(1858, 11, 17).toordinal()

    def to_jd(self) -> Decimal:
        """Return Julian Date using this epoch's calendar scale."""
        return self.to_mjd() + Decimal("2400000.5")

    @classmethod
    def from_mjd(cls, mjd, system: TimeSystem = TimeSystem.UNKNOWN) -> Epoch:
        """Convert a calendar MJD into an epoch without transforming between scales."""
        value = Decimal(str(mjd))
        if not value.is_finite():
            raise ValueError("invalid MJD")
        return cls._from_seconds(
            (value + date(1858, 11, 17).toordinal()) * _DAY, TimeSystem(system)
        )

    @classmethod
    def from_jd(cls, jd, system: TimeSystem = TimeSystem.UNKNOWN) -> Epoch:
        """Convert a calendar JD into an epoch without transforming between scales."""
        return cls.from_mjd(Decimal(str(jd)) - Decimal("2400000.5"), system)


def _week_origin(system: TimeSystem) -> Decimal:
    origins = {
        TimeSystem.GPS: date(1980, 1, 6),
        TimeSystem.QZS: date(1980, 1, 6),
        TimeSystem.GAL: date(1999, 8, 22),
        TimeSystem.BDT: date(2006, 1, 1),
        TimeSystem.IRN: date(1999, 8, 22),
    }
    if system not in origins:
        raise ValueError(f"{system} has no continuous GNSS week origin here")
    return Decimal(origins[system].toordinal()) * _DAY


@dataclass(frozen=True, slots=True)
class LeapSecondTable:
    """UTC step table (effective UTC date, TAI-UTC seconds)."""

    entries: tuple[tuple[date, int], ...]
    expires: date | None = None

    def __post_init__(self):
        """Validate and normalize the constructed time label or leap table."""
        if not self.entries:
            raise ValueError("empty leap-second table")
        if any(
            b[0] <= a[0] or abs(b[1] - a[1]) != 1 for a, b in zip(self.entries, self.entries[1:])
        ):
            raise ValueError("unordered dates or non-unit leap step")
        if self.expires and self.expires <= self.entries[-1][0]:
            raise ValueError("table expires before the last entry")

    @classmethod
    def read(cls, source: str | Path | TextIO) -> LeapSecondTable:
        """Read the IETF/IANA/NIST leap-seconds.list representation."""
        if not hasattr(source, "read"):
            with Path(source).open(encoding="ascii") as stream:
                return cls.read(stream)
        entries = []
        expires = None
        try:
            for line in source:
                line = line.strip()
                if not line:
                    continue
                if line.startswith("#@"):
                    expires = _ntp_date(line[2:].split()[0])
                elif not line.startswith("#"):
                    ntp, offset = line.split("#", 1)[0].split()
                    entries.append((_ntp_date(ntp), int(offset)))
            return cls(tuple(entries), expires)
        except (ValueError, OverflowError, IndexError) as exc:
            raise ParseError(f"invalid leap-second table: {exc}") from exc

    def _offset(self, d: date) -> int:
        if self.expires is not None and d >= self.expires:
            raise ValueError("leap-second table expired for the requested UTC epoch")
        n = bisect_right(self.entries, (d, float("inf"))) - 1
        if n < 0:
            raise ValueError("epoch predates leap-second table")
        return self.entries[n][1]

    def instant(self, epoch: Epoch) -> Decimal:
        """TAI seconds on the ordinal calendar, for cross-scale comparison."""
        naive = epoch._naive_seconds()
        if epoch.system in (TimeSystem.UTC, TimeSystem.GLO):
            day = date(epoch.year, epoch.month, epoch.day)
            offset = self._offset(day)
            if epoch.second >= 60 and self._offset(day + timedelta(days=1)) != offset + 1:
                raise ValueError("label names a leap second not in the table")
            if (epoch.hour, epoch.minute) == (23, 59) and 59 <= epoch.second < 60:
                next_day = day + timedelta(days=1)
                if any(d == next_day and o == offset - 1 for d, o in self.entries):
                    raise ValueError("label falls in a deleted UTC second")
            return naive + offset
        return naive + _tai_scale_offset(epoch.system)

    def convert(self, epoch: Epoch, target: TimeSystem) -> Epoch:
        """Convert nominal scales; GLO here is UTC(SU)-style, not UTC+3h."""
        target = TimeSystem(target)
        instant = self.instant(epoch)
        if target not in (TimeSystem.UTC, TimeSystem.GLO):
            return Epoch._from_seconds(instant - _tai_scale_offset(target), target)
        for (prev_day, previous), (effective, offset) in zip(self.entries, self.entries[1:]):
            boundary = Decimal(effective.toordinal()) * _DAY + offset
            if offset > previous and boundary - 1 <= instant < boundary:
                d = effective - timedelta(days=1)
                e = Epoch(d.year, d.month, d.day, 23, 59, 61 + instant - boundary, target)
                self._offset(d)
                return e
        for _, offset in reversed(self.entries):
            candidate = Epoch._from_seconds(instant - offset, target)
            if self._offset(date(candidate.year, candidate.month, candidate.day)) == offset:
                return candidate
        raise ValueError("instant is outside leap-second table")


def _ntp_date(value: str) -> date:
    days, seconds = divmod(int(value), 86400)
    if seconds:
        raise ValueError("leap transition is not at UTC midnight")
    return _NTP_ORIGIN + timedelta(days=days)


def _tai_scale_offset(system: TimeSystem) -> int:
    if system == TimeSystem.BDT:
        return 33
    if system in (TimeSystem.GPS, TimeSystem.GAL, TimeSystem.QZS, TimeSystem.IRN):
        return 19
    raise ValueError(f"unknown mapping for time system {system}")
