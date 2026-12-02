"""Write Bias-SINEX 1.00 without changing the source bias reference."""

import gzip
from dataclasses import replace
from decimal import Decimal
from io import StringIO, TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software

if TYPE_CHECKING:
    from . import Bias, BiasSinex


# Python slice boundaries for the four numerical fields in BIAS/SOLUTION.
_COLUMNS = (
    ("value", 70, 91, 15),
    ("standard_deviation", 92, 103, 6),
    ("slope", 104, 125, 15),
    ("slope_standard_deviation", 126, 137, 6),
)


def _encoded(value: Decimal, digits: int, width: int, label: str) -> str:
    # Fortran E21.15/E11.6 allow omission of the leading zero. This leaves
    # enough room for the sign, all significant digits, and a two-digit exponent.
    if value.is_zero():
        exponent = 0
        mantissa = "0" * digits
    else:
        coefficient, exp = format(value.copy_abs(), f".{digits - 1}E").split("E")
        exponent = int(exp) + 1
        mantissa = coefficient.replace(".", "")
    sign = "-" if value.is_signed() else ""
    result = f"{sign}.{mantissa}E{exponent:+03d}"
    if len(result) > width or not -99 <= exponent <= 99 or Decimal(result) != value:
        raise ParseError(f"Bias-SINEX {label} does not fit E{width}.{digits} without rounding")
    return result.rjust(width)


def _row(original: "Bias", edited: "Bias") -> str:
    old = {attr: getattr(original, attr) for attr, *_ in _COLUMNS}
    if replace(edited, **old) != original:
        raise ParseError("Bias-SINEX row identifiers, validity, unit and source text are immutable")
    row = original.raw
    for attr, start, end, digits in _COLUMNS:
        new = getattr(edited, attr)
        if new is not None and (not isinstance(new, Decimal) or not new.is_finite()):
            raise ParseError(f"Bias-SINEX {attr} must be a finite Decimal")
        if new == old[attr] and (
            new is None or not new.is_zero() or new.is_signed() == old[attr].is_signed()
        ):
            continue
        if new is None and attr == "value":
            raise ParseError("Bias-SINEX value is required")
        if new is not None and "deviation" in attr and new < 0:
            raise ParseError(f"Bias-SINEX {attr} must not be negative")
        field = " " * (end - start) if new is None else _encoded(new, digits, end - start, attr)
        row = row.ljust(end)
        row = row[:start] + field + row[end:]
    if row != original.raw:
        # Preserve legacy source rows verbatim unless the caller changed them.
        if edited.standard_deviation is None:
            raise ParseError("Bias-SINEX standard_deviation is required for an edited row")
        if edited.slope is None and edited.slope_standard_deviation is not None:
            raise ParseError("Bias-SINEX slope_standard_deviation requires a slope")
    return row


class BiasSinexWriter:
    """Write a parsed Bias-SINEX product, preserving its reference and source layout."""

    @classmethod
    def write(cls, data: "BiasSinex", destination: str | Path | TextIO) -> None:
        """Atomically write a plain or gzip file, or use a caller-owned text stream."""
        if hasattr(destination, "write"):
            cls.serialize(data, destination)  # type: ignore[arg-type]
            return
        path = Path(destination)
        if any(suffix.lower() in {".z", ".zip", ".bz2", ".xz"} for suffix in path.suffixes[-2:]):
            raise UnsupportedFormatError("Bias-SINEX writer only produces plain text or gzip")
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            staged = Path(temp.name)
        try:
            if path.suffix.lower() == ".gz":
                with (
                    staged.open("wb") as output,
                    gzip.GzipFile(filename="", fileobj=output, mode="wb") as encoded,
                    TextIOWrapper(
                        encoded, encoding="utf-8", errors="surrogateescape", newline="\n"
                    ) as stream,
                ):
                    cls.serialize(data, stream)
            else:
                with staged.open(
                    "w", encoding="utf-8", errors="surrogateescape", newline="\n"
                ) as stream:
                    cls.serialize(data, stream)
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)

    @staticmethod
    def serialize(data: "BiasSinex", stream: TextIO) -> None:
        """Write verified source lines with optional exact edits to numerical fields only."""
        from . import BiasSinex, BiasSinexReader

        if not isinstance(data, BiasSinex) or not data.source_lines:
            raise ParseError("Bias-SINEX writer requires a parsed source product")
        if data.version != "1.00":
            raise UnsupportedFormatError("only Bias-SINEX 1.00 writing is implemented")
        if any("\n" in row or "\r" in row for row in data.source_lines):
            raise ParseError("Bias-SINEX source rows must not contain embedded newlines")
        source = BiasSinexReader.parse(StringIO("\n".join(data.source_lines) + "\n"))
        if (
            data.header != source.header
            or data.description != source.description
            or data.blocks != source.blocks
            or len(data.biases) != len(source.biases)
        ):
            raise ParseError("Bias-SINEX writer requires unchanged headers, blocks and row count")

        rows = list(source.source_lines)
        row_index = (
            number - 1
            for block in source.blocks
            if block.name == "BIAS/SOLUTION"
            for number, _ in block.records()
        )
        for index, original, edited in zip(row_index, source.biases, data.biases, strict=True):
            rows[index] = _row(original, edited)

        stamp = f"* Written by {writer_software()}"
        if not stamp.isascii() or len(stamp) > 80:
            stamp = "* Written by pygnss"
        if stamp not in rows:
            rows.insert(1, stamp)
        stream.writelines(row + "\n" for row in rows)
