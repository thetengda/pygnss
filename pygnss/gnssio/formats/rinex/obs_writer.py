"""Serialize parsed RINEX 3.05 observation products without rounding."""

import gzip
import re
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from io import TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software
from .base import HeaderRecord, Lines, header_record, read_header
from .obs import Observation, ObservationEpoch, _ObservationLayout

if TYPE_CHECKING:
    from . import RinexData


def _fixed(value, width: int, places: int, label: str) -> str:
    try:
        number = Decimal(str(value))
        if number.is_finite() and number.adjusted() < width - places - 1:
            field = f"{number:{width}.{places}f}"
            if len(field) == width and Decimal(field) == number:
                return field
    except (InvalidOperation, ValueError):
        pass
    raise ParseError(f"RINEX OBS {label} does not fit F{width}.{places} without rounding")


def _digit(value: int | None, maximum: int, label: str) -> str:
    if value is None:
        return " "
    if type(value) is not int or not 0 <= value <= maximum:
        raise ParseError(f"invalid RINEX OBS {label}: {value!r}")
    return str(value)


def _signal_field(obs: Observation, slip: bool) -> str:
    value = " " * 14 if obs.value is None else _fixed(obs.value, 14, 3, obs.code)
    return (
        value + _digit(obs.lli, 0 if slip else 7, "LLI") + _digit(obs.ssi, 0 if slip else 9, "SSI")
    )


def _raw_rows(records: tuple[HeaderRecord, ...]) -> tuple[str, ...]:
    rows = tuple(rec.raw for rec in records)
    if any(
        not row.isascii() or "\r" in row or "\n" in row or header_record(row) != rec
        for row, rec in zip(rows, records, strict=True)
    ):
        raise ParseError("RINEX OBS header and event records must match their ASCII source rows")
    return rows


def _epoch_line(record: ObservationEpoch, layout: _ObservationLayout, count: int) -> str:
    if count > 999:
        raise ParseError("RINEX OBS epoch count does not fit I3")
    epoch = record.epoch
    if epoch is None:
        if record.flag not in {2, 3, 4, 5}:
            raise ParseError("RINEX OBS observation or cycle-slip record requires an epoch")
        time = " " * 28
    else:
        if epoch.system != layout.system:
            raise ParseError("RINEX OBS epoch time system disagrees with active header")
        time = (
            f" {epoch.year:04d} {epoch.month:02d} {epoch.day:02d} "
            f"{epoch.hour:02d} {epoch.minute:02d}" + _fixed(epoch.second, 11, 7, "epoch seconds")
        )
    clock = record.receiver_clock_offset_s
    offset = "" if clock is None else " " * 6 + _fixed(clock, 15, 12, "receiver clock offset")
    return f">{time}  {record.flag}{count:3d}{offset}"


def _write_epochs(data: "RinexData", stream: TextIO) -> None:
    layout = _ObservationLayout(data.header)
    for record in data.records:
        if not isinstance(record, ObservationEpoch):
            raise ParseError("RINEX OBS writer requires observation or event records")
        if type(record.flag) is not int or record.flag not in range(7):
            raise ParseError(f"invalid RINEX OBS epoch flag: {record.flag!r}")
        if 2 <= record.flag <= 5:
            if record.satellites:
                raise ParseError("RINEX OBS special events cannot include satellite observations")
            rows = _raw_rows(record.event_records)
            epoch_line = _epoch_line(record, layout, len(rows))
            if record.flag in {3, 4}:
                try:
                    layout.update(record.event_records)
                except ValueError as exc:
                    raise ParseError(f"invalid RINEX OBS event header: {exc}") from exc
        else:
            if record.event_records:
                raise ParseError("RINEX OBS measurement epochs cannot include event header rows")
            epoch_line = _epoch_line(record, layout, len(record.satellites))
            rows = []
            seen: set[str] = set()
            for satellite in record.satellites:
                sv = satellite.satellite
                if not re.fullmatch(r"[GRECJIS][0-9]{2}", sv) or sv in seen:
                    raise ParseError(f"invalid or duplicate RINEX OBS satellite: {sv!r}")
                seen.add(sv)
                codes = layout.types.get(sv[0])
                if codes != tuple(obs.code for obs in satellite.signals):
                    raise ParseError(
                        f"RINEX OBS signal order or count disagrees with header for {sv}"
                    )
                if any(
                    obs.strength_unit
                    != (layout.strength_unit if obs.code.startswith("S") else None)
                    for obs in satellite.signals
                ):
                    raise ParseError(f"RINEX OBS strength unit disagrees with header for {sv}")
                rows.append(
                    sv + "".join(_signal_field(obs, record.flag == 6) for obs in satellite.signals)
                )
        stream.write(epoch_line + "\n")
        stream.writelines(row + "\n" for row in rows)


class RinexObsWriter:
    """Write RINEX 3.05 observation and event records with their source header."""

    @classmethod
    def write(cls, data: "RinexData", destination: str | Path | TextIO) -> None:
        """Atomically write an ASCII or gzip OBS file, or use an open text stream."""
        if hasattr(destination, "write"):
            cls.serialize(data, destination)  # type: ignore[arg-type]
            return
        path = Path(destination)
        suffixes = [suffix.lower() for suffix in path.suffixes]
        if set(suffixes[-2:]) & {".z", ".zip", ".bz2", ".xz", ".crx"} or any(
            re.fullmatch(r"\.[0-9]{2}d", suffix) for suffix in suffixes[-2:]
        ):
            raise UnsupportedFormatError(
                "RINEX OBS writer only produces plain or gzip RINEX; use compress_crinex for CRINEX"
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
                    cls.serialize(data, stream)
            else:
                with staged.open("w", encoding="ascii", newline="\n") as stream:
                    cls.serialize(data, stream)
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)

    @staticmethod
    def serialize(data: "RinexData", stream: TextIO) -> None:
        """Emit source metadata, writer provenance and fixed-column observation records."""
        from . import RinexData

        if not isinstance(data, RinexData):
            raise ParseError("RINEX OBS writer requires parsed RinexData")
        header = data.header
        if (header.version, header.file_type) != ("3.05", "O"):
            raise UnsupportedFormatError("only RINEX 3.05 OBS writing is implemented")
        rows = _raw_rows(header.records)
        lines = Lines(iter(rows))
        if (
            read_header(lines) != replace(header, compact_version=None, compact_records=())
            or next(lines, None) is not None
        ):
            raise ParseError("RINEX OBS writer requires an unchanged source header")
        stamp = f"Written by {writer_software()}"
        if not stamp.isascii() or len(stamp) > 60:
            stamp = "Written by pygnss"
        if not any(p.strip() == stamp for p in header.get("COMMENT")):
            rows = (*rows[:-1], f"{stamp:<60}COMMENT", rows[-1])
        stream.writelines(row + "\n" for row in rows)
        _write_epochs(data, stream)
