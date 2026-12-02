"""Shared validation, provenance and atomic output for RINEX writers."""

import gzip
import re
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from io import TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software
from .base import HeaderRecord, Lines, RinexHeader, header_record, read_header


def fixed(value, width: int, places: int, label: str) -> str:
    """Render a fixed-width decimal without silently rounding the value."""
    try:
        number = Decimal(str(value))
        if number.is_finite() and number.adjusted() < width - places - 1:
            field = f"{number:{width}.{places}f}"
            if len(field) == width and Decimal(field) == number:
                return field
    except (InvalidOperation, ValueError):
        pass
    raise ParseError(f"RINEX {label} does not fit F{width}.{places} without rounding")


def raw_rows(records: tuple[HeaderRecord, ...]) -> tuple[str, ...]:
    """Ensure parsed header records match their single-line ASCII text."""
    rows = tuple(rec.raw for rec in records)
    if any(
        not row.isascii() or "\r" in row or "\n" in row or header_record(row) != rec
        for row, rec in zip(rows, records, strict=True)
    ):
        raise ParseError("RINEX header and event records must match their ASCII source rows")
    return rows


def write_header(header: RinexHeader, stream: TextIO) -> None:
    """Reuse the unchanged source header and add an idempotent provenance comment."""
    rows = raw_rows(header.records)
    lines = Lines(iter(rows))
    if (
        read_header(lines) != replace(header, compact_version=None, compact_records=())
        or next(lines, None) is not None
    ):
        raise ParseError("RINEX writer requires an unchanged source header")
    stamp = f"Written by {writer_software()}"
    if not stamp.isascii() or len(stamp) > 60:
        stamp = "Written by pygnss"
    if not any(p.strip() == stamp for p in header.get("COMMENT")):
        rows = (*rows[:-1], f"{stamp:<60}COMMENT", rows[-1])
    stream.writelines(row + "\n" for row in rows)


def write_destination(
    destination: str | Path | TextIO, serialize: Callable[[TextIO], None]
) -> None:
    """Atomically write plain ASCII or gzip paths, or borrow a caller-owned stream."""
    if hasattr(destination, "write"):
        serialize(destination)  # type: ignore[arg-type]
        return
    path = Path(destination)
    suffixes = [suffix.lower() for suffix in path.suffixes]
    if set(suffixes[-2:]) & {".z", ".zip", ".bz2", ".xz", ".crx"} or any(
        re.fullmatch(r"\.[0-9]{2}d", suffix) for suffix in suffixes[-2:]
    ):
        raise UnsupportedFormatError(
            "RINEX writer only produces plain or gzip RINEX; use compress_crinex for CRINEX"
        )
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        if path.suffix.lower() == ".gz":
            # Omit a random temporary filename from the gzip header.
            with (
                staged.open("wb") as output,
                gzip.GzipFile(filename="", fileobj=output, mode="wb") as compressed,
                TextIOWrapper(compressed, encoding="ascii", newline="\n") as stream,
            ):
                serialize(stream)
        else:
            with staged.open("w", encoding="ascii", newline="\n") as stream:
                serialize(stream)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
