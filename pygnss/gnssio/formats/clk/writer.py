"""Write existing RINEX CLK products in their source revision."""

from __future__ import annotations

import gzip
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software
from .reader import _DATA_TYPES, ClockData, ClockReader, ClockRecord, _time_system


def _value_field(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ParseError("CLK quantities must be finite Decimal values")
    mantissa, exponent_text = f"{value:.12E}".split("E")
    exponent = 0 if value.is_zero() else int(exponent_text)
    encoded = f"{mantissa}E{exponent:+03d}"
    if not -99 <= exponent <= 99 or len(encoded) > 19 or Decimal(encoded) != value:
        raise ParseError("CLK quantity cannot be written exactly in E19.12")
    return encoded.rjust(19)


def _record_lines(record: ClockRecord, width: int) -> tuple[str, ...]:
    identifier = record.identifier
    if not 1 <= len(identifier) <= width or not identifier.isascii() or not identifier.isalnum():
        raise ParseError("CLK identifier does not fit the source revision")

    e = record.epoch
    seconds = f"{e.second:10.6f}"
    if len(seconds) != 10 or Decimal(seconds) != e.second or not 1 <= e.year <= 9999:
        raise ParseError("CLK epoch cannot be written exactly in its fixed-width fields")

    values = (
        record.bias_s,
        record.bias_sigma_s,
        record.rate_s_per_s,
        record.rate_sigma_s_per_s,
        record.acceleration_per_s,
        record.acceleration_sigma_per_s,
    )
    fields: list[str] = []
    for value in values:
        if value is None:
            continue
        fields.append(_value_field(value))
    if not fields or any(value is None for value in values[:len(fields)]):
        raise ParseError("CLK quantities cannot omit a value before a later field")

    # CLK 3.04 widens value separators and indents the continuation.
    separator = "  " if width == 9 else " "
    indent = "   " if width == 9 else ""
    first = (
        f"{record.data_type} {identifier:<{width}} {e.year:04d}"
        f" {e.month:02d} {e.day:02d} {e.hour:02d} {e.minute:02d}{seconds}"
        f"{len(fields):3d}   " + separator.join(fields[:2]) + "\n"
    )
    if len(fields) <= 2:
        return (first,)
    return first, indent + separator.join(fields[2:]) + "\n"


class ClockWriter:
    """Serialize parsed CLK data, keeping its revision and source header."""

    @classmethod
    def write(cls, data: ClockData, destination: str | Path | TextIO) -> None:
        """Write an ASCII or gzip path atomically, or write to an open text stream."""
        if hasattr(destination, "write"):
            cls.serialize(data, destination)  # type: ignore[arg-type]
            return
        path = Path(destination)
        suffix = path.suffix.lower()
        if suffix in {".z", ".zip", ".bz2", ".xz"}:
            raise UnsupportedFormatError("CLK writer supports only plain text or gzip")
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            staged = Path(temp.name)
        try:
            opener = gzip.open if suffix == ".gz" else open
            with opener(staged, "wt", encoding="ascii", newline="\n") as stream:
                cls.serialize(data, stream)
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)

    @staticmethod
    def serialize(data: ClockData, stream: TextIO) -> None:
        """Keep source metadata, add writer provenance and serialize without rounding."""
        if not isinstance(data, ClockData) or not data.records:
            raise ParseError("CLK writer requires parsed ClockData with at least one record")
        if data.version == "2.00":
            raise UnsupportedFormatError("CLK 2.00 is read-only")
        header = data.header
        if any(not row.isascii() or "\n" in row or "\r" in row for row in header.raw_lines):
            raise ParseError("CLK source header must contain ASCII lines")
        header_text = "\n".join(header.raw_lines) + "\n"
        header_stream = StringIO(header_text)
        if ClockReader.parse_header(header_stream) != header or header_stream.read():
            raise ParseError("CLK writer requires an unchanged source header")
        width = 9 if data.version == "3.04" else 4
        system = _time_system(header.time_system_code)
        stamp = f"Written by {writer_software()}"
        if len(stamp) > 60:
            stamp = "Written by pygnss"
        lines = header.raw_lines
        if ("COMMENT", stamp) not in header.entries:
            label_column = lines[0].index("RINEX VERSION / TYPE", 59)
            lines = (*lines[:-1], f"{stamp:<{label_column}}COMMENT", lines[-1])
        stream.writelines(line + "\n" for line in lines)
        for record in data.records:
            kind = record.data_type
            if kind not in _DATA_TYPES or (header.data_types and kind not in header.data_types):
                raise ParseError(f"CLK record type {kind!r} conflicts with its source header")
            if record.epoch.system is not system:
                raise ParseError("CLK record time system conflicts with its source header")
            stream.writelines(_record_lines(record, width))
