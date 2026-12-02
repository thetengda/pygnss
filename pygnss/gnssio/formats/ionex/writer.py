"""Serialize native IONEX maps without interpolation or numeric rounding."""

from dataclasses import replace
from decimal import Decimal
from itertools import product
from pathlib import Path
from typing import TextIO

from ...core.exceptions import ParseError
from ...core.provenance import writer_software
from ...core.text_output import check_lines, write_text
from ...models.time import Epoch, TimeSystem
from .reader import _BIAS_LABELS, _MAP_KINDS, IonexBias, IonexData, read_header


def _record(label: str, value: str = "") -> str:
    if (
        len(value) > 60 or len(label) > 20 or not (label + value).isascii()
        or any(char in label or char in value for char in "\r\n\0")
    ):
        raise ParseError("IONEX header/body metadata does not fit its source record")
    return f"{value:60}{label}"


def _fixed(value: Decimal, width: int, places: int) -> str:
    if isinstance(value, Decimal) and value.is_finite() and value.adjusted() < width:
        field = f"{value:{width}.{places}f}"
        if len(field) == width and Decimal(field) == value:
            return field
    raise ParseError(f"IONEX value {value!r} does not fit F{width}.{places} exactly")


def _integer(value: int, width: int) -> str:
    if type(value) is not int or not -(10 ** (width - 1)) < value < 10**width:
        raise ParseError(f"IONEX integer does not fit I{width}")
    return f"{value:{width}d}"


def _epoch(value: Epoch) -> str:
    if value.system is not TimeSystem.UTC:
        raise ParseError("IONEX map epochs must use the source UT time scale")
    return "".join(
        _integer(field, 6)
        for field in (value.year, value.month, value.day, value.hour, value.minute)
    ) + _fixed(value.second, 6, 0)


def _extra(records: tuple[tuple[str, str], ...]):
    for label, value in records:
        normalized = label.strip()
        if normalized.startswith(("START OF ", "END OF ")) or normalized in {
            "EPOCH OF CURRENT MAP", "EXPONENT", "LAT/LON1/LON2/DLON/H"
        }:
            raise ParseError(f"unexpected IONEX extra record: {label}")
        yield _record(label, value)


def _body(data: IonexData):
    header = data.header
    grid = set(product(header.latitude_deg.coordinates, header.height_km.coordinates))
    tec = {m.number: m.epoch for m in data.maps if m.kind == "TEC"}
    if not tec or (header.map_count is not None and len(tec) != header.map_count):
        raise ParseError("IONEX TEC map count conflicts with the source header")
    if (
        (header.first_epoch is not None and min(tec.values(), key=_epoch) != header.first_epoch)
        or (header.last_epoch is not None and max(tec.values(), key=_epoch) != header.last_epoch)
    ):
        raise ParseError("IONEX TEC epoch range conflicts with the source header")
    seen = set()
    for m in data.maps:
        key = (m.kind, m.number)
        if m.kind not in _MAP_KINDS or key in seen or m.number < 1:
            raise ParseError("unexpected or duplicate IONEX map")
        if m.kind != "TEC" and tec.get(m.number) != m.epoch:
            raise ParseError("IONEX RMS/HEIGHT map must match its associated TEC map")
        seen.add(key)
        number = _integer(m.number, 6)
        yield _record(f"START OF {m.kind} MAP", number)
        yield _record("EPOCH OF CURRENT MAP", _epoch(m.epoch))
        if type(m.exponent) is not int or not -99 <= m.exponent <= 99:
            raise ParseError("unsupported IONEX map exponent")
        if m.exponent != header.exponent:
            yield _record("EXPONENT", _integer(m.exponent, 6))
        yield from _extra(m.extra_records)
        remaining = grid.copy()
        for row in m.rows:
            location = row.latitude_deg, row.height_km
            lon = row.longitude_deg
            if (
                location not in remaining or lon != header.longitude_deg
                or len(row.raw_values) != lon.size
            ):
                raise ParseError("IONEX map row is duplicate, off-grid or incomplete")
            remaining.remove(location)
            axis = (row.latitude_deg, lon.start, lon.stop, lon.increment, row.height_km)
            yield _record("LAT/LON1/LON2/DLON/H", "  " + "".join(_fixed(v, 6, 1) for v in axis))
            for start in range(0, len(row.raw_values), 16):
                yield "".join(_integer(v, 5) for v in row.raw_values[start : start + 16])
        if remaining:
            raise ParseError("IONEX map is missing required grid rows")
        yield _record(f"END OF {m.kind} MAP", number)
    yield from _extra(data.extra_records)
    yield _record("END OF FILE")


def _bias_record(label: str, bias: IonexBias) -> str:
    if not bias.identifier.isascii() or (bias.identifier and not bias.identifier.isalnum()):
        raise ParseError("invalid IONEX bias identifier")
    if label == "PRN / BIAS / RMS":
        if bias.station is not None or bias.domes is not None or len(bias.identifier) not in (2, 3):
            raise ParseError("IONEX satellite bias disagrees with header layout")
        prefix = f"   {bias.identifier:>3}"
    else:
        station, domes = bias.station or "", bias.domes or ""
        if (
            len(bias.identifier) > 1 or not 1 <= len(station) <= 4 or len(domes) > 9
            or not station.isascii() or not station.isalnum()
            or (domes and (not domes.isascii() or not domes.isalnum()))
        ):
            raise ParseError("IONEX station bias disagrees with header layout")
        prefix = f"   {bias.identifier:1}  {station:4} {domes:9}      "
    return prefix + _fixed(bias.bias_ns, 10, 3) + _fixed(bias.rms_ns, 10, 3)


def _header_records(header):
    biases = iter(header.biases)
    for label, value in header.records:
        if label in _BIAS_LABELS:
            bias = next(biases, None)
            if bias is None:
                raise ParseError("IONEX structured bias count disagrees with header")
            value = _bias_record(label, bias)
        yield label, value
    if next(biases, None) is not None:
        raise ParseError("IONEX structured bias count disagrees with header")


class IonexWriter:
    """Write an IONEX 1.0 product using its existing native grid and metadata."""

    @staticmethod
    def write(data: IonexData, destination: str | Path | TextIO) -> None:
        """Write complete native TEC/RMS/HEIGHT maps, preserving missing-value sentinels."""
        if not isinstance(data, IonexData):
            raise ParseError("IONEX writer requires parsed IonexData")
        header = data.header
        records = tuple(_header_records(header))
        head = (
            header.version_record,
            *(_record(label, val) for label, val in records),
            _record("END OF HEADER"),
        )
        check_lines(head)
        rows = iter(head)
        if read_header(rows) != replace(header, records=records) or next(rows, None) is not None or data.version != header.version:
            raise ParseError("IONEX writer requires an unchanged source header")
        comment = f"Written by {writer_software()}"
        if ("COMMENT", comment) not in header.records:
            head = (*head[:-1], _record("COMMENT", comment), head[-1])

        def emit(stream):
            stream.writelines(row + "\n" for row in head)
            stream.writelines(row + "\n" for row in _body(data))

        write_text(destination, emit)
