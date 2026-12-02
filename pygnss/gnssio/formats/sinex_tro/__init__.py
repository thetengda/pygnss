"""SINEX_TRO zenith and slant solutions with per-field scales and unparsed block retention."""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError
from ...models.time import Epoch
from ..sinex.base import Block, Header, epoch, frame, header, number, system_of
from ..sinex.write_blocks import decimal_field, epoch_text, token, write_blocks


@dataclass(frozen=True, slots=True)
class TropField:
    """A zenith or slant field as published, with a scale for numeric base units."""

    name: str
    raw_value: Decimal | str | None
    scale: Decimal | None

    @property
    def base_value(self) -> Decimal | None:
        """Value in specification base units, only when a scale is known."""
        if not isinstance(self.raw_value, Decimal) or self.scale is None:
            return None
        return self.raw_value / self.scale


@dataclass(frozen=True, slots=True)
class TropRecord:
    """The ordered fields for one station and observation epoch, with its raw row."""

    station: str
    epoch: Epoch
    fields: tuple[TropField, ...]
    raw: str = field(default="", compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class SinexTro:
    """Zenith and slant solutions, metadata declarations, and all original blocks."""

    version: str
    header: Header
    description: tuple[tuple[str, str], ...]
    records: tuple[TropRecord, ...]
    blocks: tuple[Block, ...]
    slant_records: tuple[TropRecord, ...]
    source_lines: tuple[str, ...] = field(default=(), compare=False, repr=False)


def _width_fields(body: str, widths: tuple[int, ...]) -> list[str]:
    fields = []
    cursor = 0
    for width in widths:
        if body[cursor : cursor + 1] not in (" ", ""):
            raise ParseError("missing SINEX_TRO parameter field separator")
        fields.append(body[cursor + 1 : cursor + width + 1])
        cursor += width + 1
    if body[cursor:].strip():
        raise ParseError("extra values after SINEX_TRO parameter fields")
    return fields


class SinexTroReader(TextReader):
    """Read legacy zenith and v2 zenith or slant solution products."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> SinexTro:
        """Parse declared field widths and scales, preserving missing numeric fields as None."""
        source: list[str] = []
        version, raw, blocks = frame(
            stream, "TRO", lambda v: v in ("1.00", "2.00"), source_lines=source
        )
        description = tuple(
            (line[1:31].strip(), line[31:].strip())
            for block in blocks
            if block.name == "TROP/DESCRIPTION"
            for _, line in block.records()
        )
        meta = dict(description)
        system = system_of(meta.get("TIME SYSTEM", meta.get("TIME_SYSTEM", "")))
        zenith_rows: list[TropRecord] = []
        slant_rows: list[TropRecord] = []
        for block in blocks:
            if block.name == "TROP/SOLUTION":
                prefix, rows = "TROPO", zenith_rows
            elif block.name == "SLANT/SOLUTION" and version == "2.00":
                prefix, rows = "SLANT", slant_rows
            else:
                continue
            advertised = meta.get(f"{prefix} PARAMETER NAMES", "").split()
            scales = tuple(
                number(v, required=True) for v in meta.get(f"{prefix} PARAMETER UNITS", "").split()
            )
            try:
                widths = tuple(int(v) for v in meta.get(f"{prefix} PARAMETER WIDTH", "").split())
            except ValueError as exc:
                raise ParseError(f"invalid SINEX_TRO {prefix} parameter width") from exc
            if any(w <= 0 for w in widths) or any(s is None or s <= 0 for s in scales):
                raise ParseError(f"invalid SINEX_TRO {prefix} parameter scale or width")
            if advertised and (
                (scales and len(scales) != len(advertised))
                or (widths and len(widths) != len(advertised))
            ):
                raise ParseError(
                    f"inconsistent SINEX_TRO {prefix} parameter names, units or widths"
                )

            names = advertised
            if not names:
                candidates = [
                    line[1:].split()[2:]
                    for line in block.lines
                    if line.startswith("*") and "EPOCH" in line
                ]
                if not candidates:
                    raise ParseError("no SINEX_TRO solution parameter names")
                names = candidates[-1]
            no_scales = (None,) * len(names)
            legacy_mm = tuple(
                Decimal(1000)
                if n in ("TROTOT", "TRODRY", "TROWET", "TRWET", "TGNTOT", "TGETOT")
                or (
                    n in ("_SIG", "STDDEV")
                    and i > 0
                    and names[i - 1] in ("TROTOT", "TRODRY", "TROWET", "TRWET", "TGNTOT", "TGETOT")
                )
                else None
                for i, n in enumerate(names)
            )
            used_scales = scales or (legacy_mm if version == "1.00" else no_scales)
            for line_no, line in block.records():
                try:
                    match = re.match(r"\s+(\S+)\s+(\S+)", line)
                    if match is None:
                        raise ParseError("missing station or epoch")
                    station, ep = match.groups()
                    when = epoch(ep, system)
                    if when is None:
                        raise ParseError("missing observation epoch")
                    trailing = line[match.end() :]
                    values = _width_fields(trailing, widths) if widths else trailing.split()
                    if len(values) != len(names):
                        raise ParseError(f"{len(values)} values for {len(names)} declared fields")
                    fields = tuple(
                        TropField(n, (v.strip() or None) if n == "SAT" else number(v), s)
                        for n, v, s in zip(names, values, used_scales, strict=True)
                    )
                    rows.append(TropRecord(station, when, fields, line))
                except ParseError as exc:
                    raise ParseError(f"{block.name} line {line_no}: {exc}") from exc
        return SinexTro(
            version, header(raw, system), description, tuple(zenith_rows), blocks, tuple(slant_rows),
            tuple(source),
        )


def _tro_row(row: TropRecord, widths: tuple[int, ...], *, long_year: bool) -> str:
    if not row.station or any(c.isspace() for c in row.station) or not row.station.isascii():
        raise ParseError("SINEX_TRO invalid station")
    start = f" {row.station} {epoch_text(row.epoch, long_year=long_year)}"
    if widths and len(row.fields) != len(widths):
        raise ParseError("SINEX_TRO field count differs from declared widths")
    values = []
    for i, field_ in enumerate(row.fields):
        width = widths[i] if widths else 24
        value = field_.raw_value
        if isinstance(value, str):
            encoded = token(value, width, right=True)
        else:
            encoded = decimal_field(value, width)
        if not widths and not encoded.strip():
            raise ParseError("SINEX_TRO cannot represent a missing value without declared widths")
        values.append(encoded if widths else encoded.strip())
    return start + "".join(" " + value for value in values)


class SinexTroWriter:
    """Serialize zenith and slant solution records in their declared units."""

    @staticmethod
    def write(data: SinexTro, destination: str | Path | TextIO) -> None:
        """Generate known solution rows and keep opaque ancillary blocks."""
        if not isinstance(data, SinexTro):
            raise ParseError("SINEX_TRO writer requires a SinexTro product")
        meta = dict(data.description)
        replacements = {}
        for name, prefix, records in (
            ("TROP/SOLUTION", "TROPO", data.records),
            ("SLANT/SOLUTION", "SLANT", data.slant_records),
        ):
            indexes = [i for i, block in enumerate(data.blocks) if block.name == name]
            if (records and not indexes) or len(indexes) > 1:
                raise ParseError(f"SINEX_TRO requires a single {name} block for its records")
            if indexes:
                try:
                    widths = tuple(int(x) for x in meta.get(f"{prefix} PARAMETER WIDTH", "").split())
                except ValueError as exc:
                    raise ParseError("SINEX_TRO invalid parameter widths") from exc
                if any(not 1 <= width <= 1000 for width in widths):
                    raise ParseError("SINEX_TRO invalid parameter widths")
                replacements[indexes[0]] = [
                    _tro_row(row, widths, long_year=data.version == "2.00") for row in records
                ]

        def verify(restored):
            if (
                restored.version != data.version or restored.header != data.header
                or restored.description != data.description or restored.records != data.records
                or restored.slant_records != data.slant_records
            ):
                raise ParseError("SINEX_TRO serialization disagrees with typed records or metadata")

        write_blocks(data, destination, "TRO", SinexTroReader, replacements, verify)
