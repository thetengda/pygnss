"""Same-version write dispatch for RINEX observations, navigation and meteorology."""

from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from ...core.exceptions import ParseError
from ...models.time import Epoch, TimeSystem
from .base import Lines
from .met import MeteorologicalRecord, _short_year
from .nav import NavigationRecord, iter_navigation
from .obs_writer import RinexObsWriter
from .write_common import fixed, write_destination, write_header

if TYPE_CHECKING:
    from . import RinexData


def _nav_field(value: float | None, *, required: bool) -> str:
    """Encode a NAV number in its native scientific field without rounding."""
    if value is None:
        if required:
            raise ParseError("RINEX NAV clock cells cannot be blank")
        return " " * 19
    try:
        number = Decimal(str(value))
        if number.is_finite():
            mantissa, exponent = format(number, ".12E").split("E")
            exponent = 0 if number.is_zero() else int(exponent)
            field = f"{mantissa}E{exponent:+03d}"
            if -99 <= exponent <= 99 and len(field) <= 19 and Decimal(field) == number:
                return field.rjust(19)
    except (InvalidOperation, ValueError):
        pass
    raise ParseError(f"RINEX NAV value {value!r} does not fit E19.12 without rounding")


def _edited_ephemeris(original: NavigationRecord, record: NavigationRecord) -> tuple[str, ...]:
    """Replace numeric EPH fields only; preserve all unedited source columns."""
    if original.record_type != "EPH" or not original.named_fields:
        raise ParseError("RINEX NAV numeric editing requires a recognized ephemeris layout")
    old = (original.clock_fields, *original.orbit_lines)
    new = (record.clock_fields, *record.orbit_lines)
    if tuple(map(len, old)) != tuple(map(len, new)):
        raise ParseError("RINEX NAV numeric edit cannot change the grid dimensions")
    version = record.rinex_version or ""
    marker_count = int(version.startswith("4."))
    rows = list(original.raw_lines)
    numeric_prn = version.startswith("2.") and not rows[0][0].isalpha()
    for i, (before, after) in enumerate(zip(old, new, strict=True)):
        start = (22 if numeric_prn else 23) if i == 0 else (3 if numeric_prn else 4)
        row_index = i + marker_count
        row = rows[row_index]
        for j, (prior, value) in enumerate(zip(before, after, strict=True)):
            if value == prior:
                continue
            offset = start + 19 * j
            field = _nav_field(value, required=(i == 0))
            row = row.ljust(offset + 19)
            row = row[:offset] + field + row[offset + 19 :]
        rows[row_index] = row
    return tuple(rows)


def _write_navigation(data: "RinexData", stream: TextIO) -> None:
    """Emit source messages checked against their typed representation."""
    for index, record in enumerate(data.records, 1):
        if not isinstance(record, NavigationRecord):
            raise ParseError(f"RINEX NAV record {index} must be a navigation record")
        rows = record.raw_lines
        if not rows or any(
            not row.isascii() or not row.strip() or "\r" in row or "\n" in row for row in rows
        ):
            raise ParseError(f"RINEX NAV record {index} requires single-line ASCII source rows")
        try:
            original = tuple(iter_navigation(Lines(iter(rows)), data.header))
        except ParseError as exc:
            raise ParseError(f"RINEX NAV record {index}: {exc}") from exc
        if len(original) != 1 or record.rinex_version != data.version:
            raise ParseError(f"RINEX NAV record {index} disagrees with its source rows or version")
        (parsed,) = original
        if parsed != record:
            if (
                replace(record, clock_fields=parsed.clock_fields, orbit_lines=parsed.orbit_lines)
                != parsed
            ):
                raise ParseError(
                    f"RINEX NAV record {index} identity disagrees with its source rows"
                )
            rows = _edited_ephemeris(parsed, record)
        stream.writelines(row + "\n" for row in rows)


def _write_meteorology(data: "RinexData", stream: TextIO) -> None:
    """Render the source version's MET calendar labels and fixed-width sample rows."""
    short = _short_year(data.version)
    codes = data.header.observation_types["*"]
    for index, record in enumerate(data.records, 1):
        if not isinstance(record, MeteorologicalRecord):
            raise ParseError(f"RINEX MET record {index} must be a meteorological record")
        epoch = record.epoch
        if not isinstance(epoch, Epoch) or epoch.system != TimeSystem.GPS:
            raise ParseError("RINEX MET epoch must be in GPS time")
        if short and not 1980 <= epoch.year <= 2079:
            raise ParseError("RINEX MET two-digit year must be in 1980–2079")
        if epoch.second != int(epoch.second):
            raise ParseError("RINEX MET epoch requires whole seconds")
        year = f"{epoch.year % 100:02d}" if short else f"{epoch.year:04d}"
        prefix = (
            " "
            + year
            + "".join(
                f" {value:2d}"
                for value in (epoch.month, epoch.day, epoch.hour, epoch.minute, int(epoch.second))
            )
        )
        if tuple(sample.code for sample in record.samples) != codes:
            raise ParseError(
                f"RINEX MET record {index} sample order or count disagrees with header"
            )
        fields = [
            " " * 7 if sample.value is None else fixed(sample.value, 7, 1, f"MET {sample.code}")
            for sample in record.samples
        ]
        stream.write(prefix + "".join(fields[:8]) + "\n")
        stream.writelines(
            "    " + "".join(fields[i : i + 10]) + "\n" for i in range(8, len(fields), 10)
        )


class RinexWriter:
    """Dispatch parsed OBS, NAV and MET products without changing their source version."""

    @classmethod
    def write(cls, data: "RinexData", destination: str | Path | TextIO) -> None:
        """Atomically write a plain or gzip RINEX path, or use a borrowed text stream."""
        write_destination(destination, lambda stream: cls.serialize(data, stream))

    @staticmethod
    def serialize(data: "RinexData", stream: TextIO) -> None:
        """Write a validated source header and the matching RINEX record layout."""
        from . import RinexData

        if not isinstance(data, RinexData):
            raise ParseError("RINEX writer requires parsed RinexData")
        if data.header.file_type == "O":
            RinexObsWriter.serialize(data, stream)
            return
        write_header(data.header, stream)
        {"N": _write_navigation, "M": _write_meteorology}[data.header.file_type](data, stream)
