"""IGS product filenames, independent of the contents."""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath

from ..core.exceptions import ParseError
from ..models.time import Epoch

_LONG = re.compile(
    r"(?P<agency>[A-Z0-9]{3})(?P<campaign>[A-Z0-9])"
    r"(?P<project>[A-Z0-9]{3})(?P<solution>[A-Z0-9]{3})_"
    r"(?P<epoch>\d{11})_(?P<span>\d{2}[A-Z])_"
    r"(?:(?P<sample>\d{2}[A-Z])_)?"
    r"(?:(?P<station>[A-Z0-9]{9})_)?(?P<content>[A-Z0-9]{3})\.(?P<format>[A-Z0-9]+)"
)
_SHORT = re.compile(r"([a-zA-Z]{3})(\d{4})([0-7])(?:_(\d{2}))?\.([A-Za-z][A-Za-z0-9]{1,4})")
_TERMINALS = {"gz": "gzip", "z": "compress", "bz2": "bzip2", "zip": "zip"}
_DURATION = {"S": 1, "M": 60, "H": 3600, "D": 86400, "W": 604800}


@dataclass(frozen=True, slots=True)
class ProductFilename:
    """Nominal filename metadata, independent of the actual header and record span."""

    agency: str
    format: str
    start: Epoch | None
    campaign: str | None = None
    project: str | None = None
    solution: str | None = None
    span: str | None = None
    interval: str | None = None
    content: str | None = None
    compression: tuple[str, ...] = ()
    gps_week: int | None = None
    gps_day: int | None = None
    hour: int | None = None
    station: str | None = None

    @property
    def span_seconds(self) -> int | None:
        """Return the nominal product span in seconds when a fixed duration is known."""
        return _seconds(self.span)

    @property
    def interval_seconds(self) -> int | None:
        """Return the nominal sampling interval in seconds when a fixed duration is known."""
        return _seconds(self.interval)


def _seconds(value):
    return (
        int(value[:2]) * _DURATION[value[-1]]
        if value is not None and value[-1] in _DURATION
        else None
    )


def strip_compression(name: str) -> tuple[str, tuple[str, ...]]:
    """Split recognized suffixes into outer-to-inner compression names."""
    suffixes = []
    while "." in name:
        stem, suffix = name.rsplit(".", 1)
        if suffix.lower() not in _TERMINALS:
            break
        suffixes.append(_TERMINALS[suffix.lower()])
        name = stem
    return name, tuple(suffixes)


def parse_product_filename(filename) -> ProductFilename:
    """Parse the IGS long form and GPS week/day short form; validate date and units."""
    name, compression = strip_compression(PurePath(str(filename).replace("\\", "/")).name)
    match = _LONG.fullmatch(name)
    if match:
        a = match.groupdict()
        t = a["epoch"]
        try:
            hour, minute = int(t[7:9]), int(t[9:11])
            datetime(2000, 1, 1, hour, minute)
            start = Epoch.from_year_doy(int(t[:4]), int(t[4:7]), hour * 3600 + minute * 60)
        except (ValueError, OverflowError) as exc:
            raise ParseError(f"invalid IGS product epoch {t}") from exc
        for field in ("span", "sample"):
            val = a[field]
            if val and val not in ("00U", "00X") and val[-1] not in "SMHDWLYU":
                raise ParseError(f"invalid IGS duration or interval: {val}")
        return ProductFilename(
            a["agency"],
            a["format"],
            start,
            a["campaign"],
            a["project"],
            a["solution"],
            a["span"],
            a["sample"],
            a["content"],
            compression,
            station=a["station"],
        )
    match = _SHORT.fullmatch(name)
    if match:
        agency, week, day, hour, form = match.groups()
        if hour is not None and (int(hour) > 23 or day == "7"):
            raise ParseError("invalid legacy product hour")
        return ProductFilename(
            agency.upper(),
            form.upper(),
            None,
            compression=compression,
            gps_week=int(week),
            gps_day=int(day),
            hour=None if hour is None else int(hour),
        )
    raise ParseError(f"not a recognized IGS product filename: {name}")
