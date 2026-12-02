"""Write Bias-SINEX 1.00 without changing the source bias reference."""

import gzip
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import StringIO, TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software
from ..sinex.base import system_of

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


def _label(value, width):
    value = value or ""
    if len(value) > width or not value.isascii() or any(ord(c) < 32 for c in value):
        raise ParseError("Bias-SINEX invalid text field")
    return value.ljust(width)


def _timestamp(value, system):
    if value is None:
        return "0000:000:00000"
    if value.system != system or int(value.second) != value.second:
        raise ParseError("Bias-SINEX epoch must use declared scale and whole seconds")
    day = date(value.year, value.month, value.day).timetuple().tm_yday
    seconds = 3600 * value.hour + 60 * value.minute + int(value.second)
    return f"{value.year:04d}:{day:03d}:{seconds:05d}"


def _row(edited: "Bias", original: "Bias | None", system) -> str:
    fields = {attr: getattr(edited, attr) for attr, *_ in _COLUMNS}
    if original is not None and replace(
        edited, **{attr: getattr(original, attr) for attr in fields}
    ) != original:
        raise ParseError("Bias-SINEX source row identifiers, validity and unit are immutable")
    changed = original is not None and edited != original
    if not edited.kind or not edited.unit or edited.value is None:
        raise ParseError("Bias-SINEX bias label, unit and value are required")
    if changed and edited.standard_deviation is None:
        raise ParseError("Bias-SINEX standard_deviation is required for an edited row")
    if edited.slope is None and edited.slope_standard_deviation is not None and changed:
        raise ParseError("Bias-SINEX slope_standard_deviation requires a slope")
    values = []
    for attr, start, stop, digits in _COLUMNS:
        value = fields[attr]
        width = stop - start
        if value is None:
            values.append(" " * width)
            continue
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ParseError(f"Bias-SINEX {attr} must be a finite Decimal")
        if "deviation" in attr and value < 0 and changed:
            raise ParseError(f"Bias-SINEX {attr} must not be negative")
        values.append(_encoded(value, digits, width, attr))
    extension = edited.extension
    if not extension.isascii() or any(ord(c) < 32 for c in extension):
        raise ParseError("Bias-SINEX invalid extension")
    labels = (
        (edited.kind, 4), (edited.svn, 4), (edited.prn, 3), (edited.station, 9),
        (edited.observable_1, 4), (edited.observable_2, 4),
    )
    start, end = (_timestamp(epoch, system) for epoch in (edited.start, edited.end))
    row = (" " + " ".join(_label(v, n) for v, n in labels)
           + f" {start} {end} {_label(edited.unit, 4)} " + " ".join(values))
    return (row + extension).rstrip()


def _header_and_blocks(data: "BiasSinex", source, system):
    """Retain top-level and block comments but never emit original solution rows."""
    if source is not None:
        rows = list(source.source_lines)
        indexes = [
            n - 1 for block in source.blocks if block.name == "BIAS/SOLUTION"
            for n, _ in block.records()
        ]
        for index, original, edited in zip(indexes, source.biases, data.biases, strict=True):
            rows[index] = _row(edited, original, system)
        return rows
    rows = [data.header.raw]
    solution = False
    for block in data.blocks:
        rows.append(" ".join((f"+{block.name}", *block.arguments)))
        if block.name == "BIAS/SOLUTION":
            if solution:
                raise ParseError("source-free Bias-SINEX export requires one solution block")
            solution = True
            rows.extend(line for line in block.lines if line.startswith("*") or not line.strip())
            rows.extend(_row(edited, None, system) for edited in data.biases)
        else:
            rows.extend(block.lines)
        rows.append(f"-{block.name}")
    if not solution:
        rows.extend(("+BIAS/SOLUTION", *(_row(e, None, system) for e in data.biases), "-BIAS/SOLUTION"))
    return [*rows, "%ENDBIA"]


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
        """Serialize solution rows from the model, preserving opaque metadata."""
        from . import BiasSinex, BiasSinexReader

        if not isinstance(data, BiasSinex):
            raise ParseError("Bias-SINEX writer requires a BiasSinex product")
        if data.version != "1.00":
            raise UnsupportedFormatError("only Bias-SINEX 1.00 writing is implemented")
        if any("\n" in row or "\r" in row for row in data.source_lines):
            raise ParseError("Bias-SINEX source rows must not contain embedded newlines")
        source = None
        if data.source_lines:
            source = BiasSinexReader.parse(StringIO("\n".join(data.source_lines) + "\n"))
            if (
                data.header != source.header or data.description != source.description
                or data.blocks != source.blocks or len(data.biases) != len(source.biases)
            ):
                raise ParseError("Bias-SINEX writer requires unchanged source metadata and row count")
        system = system_of(dict(data.description).get("TIME_SYSTEM", ""))
        rows = _header_and_blocks(data, source, system)
        if any("\n" in row or "\r" in row for row in rows):
            raise ParseError("Bias-SINEX rows must not contain embedded newlines")

        stamp = f"* Written by {writer_software()}"
        if not stamp.isascii() or len(stamp) > 80:
            stamp = "* Written by pygnss"
        if stamp not in rows:
            rows.insert(1, stamp)
        stream.writelines(row + "\n" for row in rows)
