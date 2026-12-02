"""Serialize IGS ERP v2 records in their native units and header column order."""

from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import TextIO

from ...core.exceptions import ParseError
from ...core.provenance import writer_software
from ...core.text_output import check_lines, write_text
from .reader import ErpData, _header


class ErpWriter:
    """Write parsed IGS ERP v2 and exact numeric edits in native units."""

    @staticmethod
    def write(data: ErpData, destination: str | Path | TextIO) -> None:
        """Write an ERP product to a plain/gzip path or an open text stream."""
        if not isinstance(data, ErpData) or not data.records:
            raise ParseError("ERP writer requires parsed ErpData with data records")
        header = data.header
        check_lines(header.raw_lines)
        sentinel = "60000.00"
        source = StringIO("\n".join((*header.raw_lines, sentinel)) + "\n")
        decoded, first_data = _header(enumerate(source, start=1))
        if decoded != header or first_data != (len(header.raw_lines) + 1, sentinel):
            raise ParseError("ERP writer requires an unchanged source header")

        previous = Decimal(10000)
        rows = []
        for item in data.records:
            if item.columns != header.columns or len(item.values) != len(header.columns):
                raise ParseError("ERP record columns conflict with source header")
            count = len(item.values)
            while count and item.values[count - 1] is None:
                count -= 1
            values = item.values[:count]
            if count < 12 or any(
                not isinstance(v, Decimal) or not v.is_finite() or abs(v.adjusted()) > 100
                for v in values
            ):
                raise ParseError("ERP requires finite Decimal values and only trailing omissions")
            if item.mjd != values[0] or item.mjd <= previous:
                raise ParseError("ERP MJD is inconsistent or not strictly increasing")
            previous = item.mjd
            mjd = f"{item.mjd:.2f}"
            if Decimal(mjd) != item.mjd:
                raise ParseError("ERP MJD must be exact at 0.01-day resolution")
            for label, value in zip(item.columns, values):
                if label.casefold() in {"nr", "nf", "nt"} and (value < 0 or value != int(value)):
                    raise ParseError(f"ERP {label} must be a nonnegative integer")
            rows.append(" ".join((mjd, *(format(v, "f") for v in values[1:]))))

        stamp = f"# Written by {writer_software()}"
        source_header = header.raw_lines
        if stamp not in source_header:
            source_header = (source_header[0], stamp, *source_header[1:])
        write_text(destination, lambda stream: stream.writelines(
            line + "\n" for line in (*source_header, *rows)
        ))
