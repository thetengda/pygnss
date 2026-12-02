"""TU Wien GPT2w/GPT3 gridded parameter tables without weather evaluation."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError

HARMONICS = ("mean", "annual_cos", "annual_sin", "semiannual_cos", "semiannual_sin")
GROUPS = ("pressure", "temperature", "specific_humidity", "temperature_lapse_rate")
MAPPING = ("a_h", "a_w", "water_vapour_decrease", "mean_vapour_temperature")
GRADIENTS = ("north_hydrostatic", "east_hydrostatic", "north_wet", "east_wet")
# Values are preserved in the provider's source units/scale, not silently normalized.
SOURCE_SCALE = {
    "specific_humidity": Decimal("0.001"),
    "temperature_lapse_rate": Decimal("0.001"),
    "a_h": Decimal("0.001"),
    "a_w": Decimal("0.001"),
    **dict.fromkeys(GRADIENTS, Decimal("0.00001")),
}


@dataclass(frozen=True, slots=True)
class GptGridNode:
    """GPT grid node with degree coordinates, meter elevations and source-scaled harmonics."""

    latitude_deg: Decimal
    longitude_deg: Decimal
    undulation_m: Decimal
    orography_m: Decimal
    harmonics: dict[str, tuple[Decimal, ...]]

    def unscale(self, name: str) -> tuple[Decimal, ...]:
        """Remove the storage scale; temperature lapse rate becomes K/m."""
        return tuple(value * SOURCE_SCALE.get(name, Decimal(1)) for value in self.harmonics[name])


@dataclass(frozen=True, slots=True)
class GptGrid:
    """GPT2w or GPT3 grid with original comment headers and ordered nodes."""

    version: str
    header: tuple[str, ...]
    nodes: tuple[GptGridNode, ...]


class GptReader(TextReader):
    """Read 44-column GPT2w and 64-column GPT3 official text grids."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> GptGrid:
        """Read GPT2w or GPT3 harmonic tables without interpolating meteorological parameters."""
        header: list[str] = []
        nodes: list[GptGridNode] = []
        width = None
        for number, raw in enumerate(stream, 1):
            line = raw.strip()
            if not line or line.startswith(("%", "#", "!")):
                if line:
                    header.append(raw.rstrip("\r\n"))
                continue
            try:
                values = tuple(Decimal(v) for v in line.split())
            except InvalidOperation as exc:
                raise ParseError(f"GPT grid line {number}: invalid numeric field") from exc
            if width is None:
                width = len(values)
                if width not in (44, 64):
                    raise UnsupportedFormatError(
                        f"GPT grid row has {width} columns, expected 44 or 64"
                    )
            if len(values) != width or not all(v.is_finite() for v in values):
                raise ParseError(
                    f"GPT grid line {number}: inconsistent row width or nonfinite field"
                )
            lat, lon = values[:2]
            if abs(lat) > 90 or not -180 <= lon <= 360:
                raise ParseError(f"GPT grid line {number}: latitude or longitude out of range")
            parameters = values[2:22] + values[24:]
            groups = GROUPS + MAPPING + (GRADIENTS if width == 64 else ())
            nodes.append(
                GptGridNode(
                    lat,
                    lon,
                    values[22],
                    values[23],
                    {group: parameters[5 * i : 5 * (i + 1)] for i, group in enumerate(groups)},
                )
            )
        if width is None:
            raise ParseError("GPT grid has no nodes")
        return GptGrid("GPT3" if width == 64 else "GPT2w", tuple(header), tuple(nodes))
