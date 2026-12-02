"""Read IGS ERP version 2; keep provider-specific auxiliary columns."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError

_ASEC = Decimal("1e-6")
_SECONDS = Decimal("1e-7")
_SCALES = {
    "xpole": _ASEC,
    "ypole": _ASEC,
    "xsig": _ASEC,
    "ysig": _ASEC,
    "xrt": _ASEC,
    "yrt": _ASEC,
    "xrtsig": _ASEC,
    "yrtsig": _ASEC,
    "ut1-utc": _SECONDS,
    "ut1r-utc": _SECONDS,
    "ut1-tai": _SECONDS,
    "ut1r-tai": _SECONDS,
    "utsig": _SECONDS,
    "lod": _SECONDS,
    "lodr": _SECONDS,
    "lodsig": _SECONDS,
    "xycorr": Decimal("0.001"),
    "xutcor": Decimal("0.01"),
    "yutcor": Decimal("0.01"),
}
_TIME_COLUMNS = {"ut1-utc", "ut1r-utc", "ut1-tai", "ut1r-tai"}


@dataclass(frozen=True, slots=True)
class ErpHeader:
    """ERP v2 header, ordered column names and original metadata lines."""

    version: str
    columns: tuple[str, ...]
    raw_lines: tuple[str, ...]

    @property
    def ut1_reference(self) -> str | None:
        """Return the source UT1 reference label, retaining UTC, TAI and UT1R distinctions."""
        return next((name for name in self.columns if name.lower() in _TIME_COLUMNS), None)


@dataclass(frozen=True, slots=True)
class ErpRecord:
    """Access native values as decimals, preserving zero and missing optional cells.

    For known fields, scaled() returns arcseconds, arcseconds/day, seconds,
    seconds/day, or unitless correlation as documented by the IGS v2 spec.
    """

    mjd: Decimal
    columns: tuple[str, ...]
    values: tuple[Decimal | None, ...]

    def raw(self, column: str) -> Decimal | None:
        """Return the unscaled value, None for an omitted cell, or raise KeyError for an absent column."""
        for name, value in zip(self.columns, self.values, strict=True):
            if name.casefold() == column.casefold():
                return value
        raise KeyError(column)

    def scaled(self, column: str) -> Decimal | None:
        """Convert a documented column to physical units without changing its time reference."""
        scale = _SCALES[column.lower()]
        value = self.raw(column)
        return value * scale if value is not None else None

    @property
    def x_pole_arcsec(self) -> Decimal:
        """Return the x polar-motion coordinate in arcseconds."""
        value = self.scaled("Xpole")
        assert value is not None
        return value

    @property
    def y_pole_arcsec(self) -> Decimal:
        """Return the y polar-motion coordinate in arcseconds."""
        value = self.scaled("Ypole")
        assert value is not None
        return value


@dataclass(frozen=True, slots=True)
class ErpData:
    """Decoded ERP header and immutable records in source order."""

    header: ErpHeader
    records: tuple[ErpRecord, ...]

    @property
    def version(self) -> str:
        """Return the IGS ERP version string."""
        return self.header.version


def _header(lines: Iterator[tuple[int, str]]) -> tuple[ErpHeader, tuple[int, str] | None]:
    _, raw = next(lines, (0, ""))
    first = raw.rstrip("\r\n")
    if not first.startswith("version "):
        raise ParseError("missing IGS ERP version")
    if first.split()[1:2] != ["2"]:
        raise UnsupportedFormatError(f"not supported: {first!r}")
    rows = [first]
    columns: tuple[str, ...] = ()
    for i, raw in lines:
        row = raw.rstrip("\r\n")
        tokens = row.split()
        if tokens and tokens[0].upper() == "MJD":
            if columns:
                raise ParseError(f"ERP line {i}: duplicate column header")
            columns = tuple(tokens)
            names = {c.lower() for c in columns}
            if (
                len(names) != len(columns)
                or not {"mjd", "xpole", "ypole", "xsig", "ysig", "utsig", "lodsig"} <= names
            ):
                raise ParseError(f"ERP line {i}: incomplete or duplicate column names")
            if not _TIME_COLUMNS.intersection(names) or not {"lod", "lodr"}.intersection(names):
                raise ParseError(f"ERP line {i}: incomplete UT1/LOD header")
        if tokens and tokens[0][0].isdigit():
            try:
                num = Decimal(tokens[0])
            except InvalidOperation:
                pass
            else:
                if num.is_finite() and num > 10000:
                    if not columns:
                        raise ParseError(f"ERP line {i}: header table not found")
                    return ErpHeader("2", columns, tuple(rows)), (i, row)
        rows.append(row)
    raise ParseError("ERP is truncated: no data records")


def _rows(
    header: ErpHeader, lines: Iterator[tuple[int, str]], *, strict: bool
) -> Iterator[ErpRecord]:
    previous: Decimal | None = None
    for i, line in lines:
        fields = line.split()
        if not fields or fields[0].startswith(("#", "*")):
            continue
        try:
            if not 12 <= len(fields) <= len(header.columns):
                raise ValueError("record is missing mandatory fields or has undeclared columns")
            values = tuple(Decimal(value.replace("D", "E")) for value in fields)
            if not all(x.is_finite() for x in values):
                raise ValueError("non-finite ERP value")
            if strict and previous is not None and previous >= values[0]:
                raise ValueError("non-increasing MJD")
            previous = values[0]
            yield ErpRecord(
                values[0], header.columns, values + (None,) * (len(header.columns) - len(values))
            )
        except (ValueError, InvalidOperation) as exc:
            raise ParseError(f"ERP line {i}: {exc}") from exc


class ErpReader(TextReader):
    """Read IGS ERP v2 (not IERS C04/finals2000A)."""

    @classmethod
    def parse(cls, stream: TextIO, *, strict: bool = True) -> ErpData:
        """Read IGS ERP v2 from decoded text; strict mode rejects non-increasing MJD."""
        from itertools import chain

        lines = enumerate(stream, start=1)
        header, first = _header(lines)
        return ErpData(header, tuple(_rows(header, chain((first,), lines), strict=strict)))  # type: ignore[arg-type]

    @classmethod
    def iter_records(cls, stream: TextIO, *, strict: bool = True) -> Iterator[ErpRecord]:
        """Yield ERP rows lazily from decoded text, retaining provider-specific columns."""
        from itertools import chain

        lines = enumerate(stream, start=1)
        header, first = _header(lines)
        yield from _rows(header, chain((first,), lines), strict=strict)  # type: ignore[arg-type]
