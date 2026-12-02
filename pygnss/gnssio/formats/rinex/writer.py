"""Same-version write dispatch for RINEX observations, navigation and meteorology."""

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from ...core.exceptions import ParseError
from ...models.time import Epoch, TimeSystem
from .base import _NAV_SYSTEMS, Lines, RinexHeader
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


def _navigation_lines(record: NavigationRecord, header: RinexHeader) -> tuple[str, ...]:
    version, kind, source = header.version, record.record_type, record.source
    if record.rinex_version != version:
        raise ParseError("RINEX NAV record disagrees with the file revision")
    modern = version.startswith("4.")
    if kind not in {"EPH", "STO", "EOP", "ION"}:
        rows = record.raw_lines
        if (
            not modern or not rows
            or any(not row.isascii() or "\r" in row or "\n" in row for row in rows)
            or tuple(iter_navigation(Lines(iter(rows)), header)) != (record,)
        ):
            raise ParseError("RINEX NAV opaque record disagrees with source rows")
        return rows
    if not source or source[0] not in _NAV_SYSTEMS or (kind != "EPH" and not modern):
        raise ParseError("RINEX NAV record has an invalid source or type")
    if kind == "EPH" and (len(source) != 3 or not source.isascii() or not source[1:].isdigit()):
        raise ParseError("RINEX NAV invalid satellite identifier")
    legacy = version.startswith("2.") and not (version == "2.12" and source[0] in "EJ")
    short_year = legacy or (version == "2.12" and source[0] == "J")
    epoch = record.epoch
    if epoch is None or epoch.system != _NAV_SYSTEMS[source[0]]:
        raise ParseError("RINEX NAV epoch is missing or has the wrong time system")
    if short_year:
        if not 1980 <= epoch.year <= 2079:
            raise ParseError("RINEX NAV two-digit year is outside 1980-2079")
        if legacy and source[0] != header.system:
            raise ParseError("RINEX NAV satellite system conflicts with source header")
        sat = f"{int(source[1:]):2d}" if legacy else source
        seconds = fixed(epoch.second, 5, 1, "NAV seconds")
        prefix = (f"{sat} {epoch.year % 100:02d}"
                  f"{epoch.month:3d}{epoch.day:3d}{epoch.hour:3d}{epoch.minute:3d}{seconds}")
    else:
        if int(epoch.second) != epoch.second:
            raise ParseError("RINEX NAV epoch requires whole seconds")
        prefix = (f"{source if kind == 'EPH' else '   '} {epoch.year:04d} "
                  f"{epoch.month:02d} {epoch.day:02d} {epoch.hour:02d} {epoch.minute:02d} "
                  f"{int(epoch.second):02d}")
    if kind == "STO":
        if len(record.sto_labels) != 3 or record.clock_fields or any(
            len(value) > 18 or not value.isascii() or any(ord(c) < 32 for c in value)
            for value in record.sto_labels
        ):
            raise ParseError("RINEX NAV STO requires three structured text fields")
        first = prefix + "".join(f" {value:<18}" for value in record.sto_labels)
    else:
        if len(record.clock_fields) != 3 or record.sto_labels:
            raise ParseError("RINEX NAV first row requires a fixed grid of three fields")
        first = prefix + "".join(
            _nav_field(value, required=kind == "EPH") for value in record.clock_fields
        )
    if any(len(row) != 4 for row in record.orbit_lines):
        raise ParseError("RINEX NAV continuation grid requires four cells per row")
    indent = " " * (3 if legacy else 4)
    rows = (first, *(indent + "".join(_nav_field(v, required=False) for v in row)
                     for row in record.orbit_lines))
    if modern:
        marker = (">", kind, source, record.message_type, record.subtype)
        if record.message_type is None or any(
            not token.isascii() or not token or any(c.isspace() for c in token)
            for token in marker if token is not None
        ):
            raise ParseError("RINEX NAV invalid message identifier")
        if (
            len(source) not in (1, 3)
            or (len(source) == 3 and not source[1:].isdigit())
            or len(record.message_type) > 4
            or (record.subtype is not None and len(record.subtype) > 4)
        ):
            raise ParseError("RINEX NAV marker fields exceed their fixed columns")
        tag = f"> {kind} {source:<3} {record.message_type:<4}"
        if record.subtype is not None:
            tag += f" {record.subtype:<4}"
        rows = (tag.rstrip(), *rows)
    if tuple(iter_navigation(Lines(iter(rows)), header)) != (record,):
        raise ParseError("RINEX NAV serialized record disagrees with its structured fields")
    return rows


def _write_navigation(data: "RinexData", stream: TextIO) -> None:
    """Generate known messages from structured fields; preserve only opaque extensions."""
    for index, record in enumerate(data.records, 1):
        if not isinstance(record, NavigationRecord):
            raise ParseError(f"RINEX NAV record {index} must be a navigation record")
        try:
            stream.writelines(row + "\n" for row in _navigation_lines(record, data.header))
        except ParseError as exc:
            raise ParseError(f"RINEX NAV record {index}: {exc}") from exc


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
