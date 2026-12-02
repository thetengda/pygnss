"""TU Wien VMF1/VMF3 grids and station products, including V3GR gradients."""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem

_CORE = ("ah", "aw", "zhd", "zwd")
_GRAD = ("gn_h", "ge_h", "gn_w", "ge_w")
_STATION = ("pressure", "temperature", "vapour_pressure")
_GRID_COLUMNS = {
    "VMF1": _CORE,
    "VMF3": _CORE,
    "V3GR": _CORE + _GRAD,
}
_STATION_COLUMNS = {
    "VMF1": _CORE + ("mean_temperature",) + _STATION + ("orthometric_height",),
    "VMF3": _CORE + _STATION,
    "V3GR": _CORE + _GRAD + _STATION,
}


@dataclass(frozen=True)
class VmfRecord:
    """Grid coordinates in degrees or station code with the source MJD."""

    latitude_deg: Decimal | None
    longitude_deg: Decimal | None
    station: str | None
    mjd: Decimal | None
    parameters: dict[str, Decimal]


@dataclass(frozen=True)
class VmfData:
    """Station or grid VMF product; scale_factor is retained separately from source values."""

    version: str | None
    header: dict[str, str]
    variant: str
    layout: str
    epoch: Epoch | None
    scale_factor: Decimal
    records: tuple[VmfRecord, ...]


def _numeric(value: str) -> Decimal:
    number = Decimal(value.replace("D", "E").replace("d", "e"))
    if not number.is_finite():
        raise ValueError("nonfinite VMF number")
    return number


class VmfReader(TextReader):
    """Parse documented TU Wien data layouts, leaving values in source units.

    zhd/zwd and height are meters, pressure hPa, station temperature Celsius,
    mean temperature Kelvin, gradient fields mm. Header scale_factor is exposed
    separately. Headerless grids need an explicit variant (e.g. VMF1 vs VMF3).
    """

    @classmethod
    def parse(cls, stream: TextIO, **options) -> VmfData:
        """Read VMF station or grid rows, using variant to disambiguate headerless grids."""
        header: dict[str, str] = {}
        records = []
        variant = options.get("variant")
        if variant is not None:
            variant = variant.upper()
        layout = None
        for line_no, raw in enumerate(stream, 1):
            line = raw.strip()
            if not line:
                continue
            if line.startswith(("!", "%", "#")):
                key, sep, value = line[1:].strip().partition(":")
                if sep:
                    header[key.lower()] = value.strip()
                continue
            parts = line.split()
            format_hint = header.get("data_types", "")
            detected = re.search(r"\b(VMF1|VMF3|V3GR)\b", format_hint, re.IGNORECASE)
            if detected:
                announced = detected.group(1).upper()
                if variant is not None and announced != variant:
                    raise ParseError(f"VMF line {line_no}: variant disagrees with header")
                variant = announced
            try:
                first = _numeric(parts[0])
                row_layout = "grid"
            except (InvalidOperation, ValueError):
                row_layout = "station"
            if layout is None:
                layout = row_layout
            if row_layout != layout:
                raise ParseError(f"VMF line {line_no}: inconsistent grid/station layout")
            columns = _GRID_COLUMNS if layout == "grid" else _STATION_COLUMNS
            if variant is None:
                possible = [name for name, names in columns.items() if len(names) == len(parts) - 2]
                if len(possible) != 1:
                    raise UnsupportedFormatError("ambiguous VMF layout; supply variant explicitly")
                variant = possible[0]
            if variant not in columns:
                raise UnsupportedFormatError(f"unsupported VMF variant {variant!r}")
            names = columns[variant]
            if len(parts) != len(names) + 2:
                raise ParseError(f"VMF line {line_no}: expected {len(names) + 2} columns")
            try:
                second = _numeric(parts[1])
                values = dict(zip(names, map(_numeric, parts[2:])))
                if layout == "grid":
                    if not (-90 <= first <= 90 and -180 <= second <= 360):
                        raise ValueError("out-of-range latitude or longitude")
                    records.append(VmfRecord(first, second, None, None, values))
                else:
                    if not re.fullmatch(r"[A-Za-z0-9]{4,9}", parts[0]):
                        raise ValueError("invalid station identifier")
                    records.append(VmfRecord(None, None, parts[0], second, values))
            except (InvalidOperation, ValueError) as exc:
                raise ParseError(f"VMF line {line_no}: {exc}") from exc
        if not records:
            raise ParseError("no VMF data records")
        try:
            epoch = None
            if "epoch" in header:
                y, m, d, h, mi, s = header["epoch"].split()
                epoch = Epoch(int(y), int(m), int(d), int(h), int(mi), _numeric(s), TimeSystem.UTC)
            scale = _numeric(header.get("scale_factor", "1"))
        except (InvalidOperation, ValueError) as exc:
            raise ParseError("invalid VMF epoch or scale factor") from exc
        return VmfData(header.get("version"), header, variant, layout, epoch, scale, tuple(records))
