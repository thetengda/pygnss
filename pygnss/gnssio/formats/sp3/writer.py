"""Serialize parsed SP3-a/c/d products while preserving source header context."""

from __future__ import annotations

import gzip
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...core.provenance import writer_software
from .reader import Sp3Data, Sp3Record


def _field(value: Decimal | None, *, clock: bool = False) -> str:
    if value is None:
        value = Decimal("999999.999999") if clock else Decimal(0)
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    field = f"{value:14.6f}"
    if not value.is_finite() or len(field) != 14:
        raise ParseError("value outside SP3 F14.6 field")
    if clock and int(value) == 999999 and value != Decimal("999999.999999"):
        raise ParseError("value collides with missing SP3 clock sentinel")
    return field


def _record_line(record: Sp3Record, version: str) -> str:
    sat = record.satellite
    if version == "a":
        if not sat.startswith("G"):
            raise ParseError("SP3-a supports numeric GPS satellite IDs")
        sat = f"{int(sat[1:]):3d}"
    if len(sat) != 3 or record.kind not in ("P", "V"):
        raise ParseError("invalid SP3 record identifier or kind")
    # Keep unassigned columns while serializing the typed exponents and flags.
    tail = list(record.raw_tail.ljust(20))
    for value, start, stop in zip(
        record.accuracy_exponents, (1, 4, 7, 10), (3, 6, 9, 13), strict=True
    ):
        field = " " * (stop - start) if value is None else f"{value:{stop - start}d}"
        if len(field) != stop - start:
            raise ParseError("SP3 exponent does not fit its field")
        tail[start:stop] = field
    if record.kind == "P":
        for offset, state, letter in (
            (14, record.clock_event, "E"),
            (15, record.clock_predicted, "P"),
            (18, record.orbit_maneuver, "M"),
            (19, record.orbit_predicted, "P"),
        ):
            if state:
                tail[offset] = letter
            elif tail[offset] == letter:
                tail[offset] = " "
    text_tail = "".join(tail)
    tail_length = max(len(record.raw_tail), len(text_tail.rstrip()))
    return (
        record.kind
        + sat
        + "".join(_field(x) for x in record.xyz)
        + _field(record.clock, clock=True)
        + text_tail[:tail_length]
    )


def _stamp_header(lines: tuple[str, ...], revision: str) -> tuple[str, ...]:
    stamp = writer_software()
    slots = [i for i, row in enumerate(lines) if row.startswith("/*")]
    if any(lines[i][3:].strip() == stamp or lines[i].rstrip().endswith(" | " + stamp) for i in slots):
        return lines
    limit = 80 if revision == "d" else 60
    if len(stamp) + 3 > limit:
        stamp = "pygnss"
    if revision == "d" or len(slots) < 4:
        return (*lines, "/* " + stamp)

    # SP3-a/c have four fixed comment slots. Use whitespace, not a fifth row.
    for candidate in dict.fromkeys((stamp, "pygnss")):
        if any(lines[i][3:].strip() == candidate or lines[i].rstrip().endswith(" | " + candidate)
               for i in slots):
            return lines
        for i in sorted(slots, key=lambda index: len(lines[index].rstrip())):
            content = lines[i].rstrip()
            updated = (content + " | " + candidate) if content[2:].strip() else "/* " + candidate
            if len(updated) <= limit:
                return (*lines[:i], updated.ljust(min(len(lines[i]), limit)), *lines[i + 1:])
    # There is no lossless place to put even the short name.
    return lines


class Sp3Writer:
    """Write an existing parsed dataset; edits must preserve header metadata and grid.

    EP/EV records are preserved verbatim. No header generation or revision conversion.
    Plain ASCII or gzip path (or an already opened text stream).
    """

    @classmethod
    def write(cls, data: Sp3Data, destination: str | Path | TextIO) -> None:
        """Write an ASCII or gzip path atomically, or write to an open text stream."""
        if hasattr(destination, "write"):
            cls.serialize(data, destination)  # type: ignore[arg-type]
            return
        path = Path(destination)
        suffix = path.suffix.lower()
        if suffix in {".z", ".zip", ".bz2", ".xz"}:
            raise UnsupportedFormatError("SP3 writer supports only plain text or gzip")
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
    def serialize(data: Sp3Data, stream: TextIO) -> None:
        """Keep source metadata, add writer provenance and emit epoch records plus EOF."""
        header = data.header
        if (
            not data.epochs
            or len(data.epochs) != header.declared_epochs
            or data.epochs[0].time != header.start
        ):
            raise ParseError("SP3 writer requires the original start and epoch count")
        stream.writelines(raw + "\n" for raw in _stamp_header(header.raw_lines, header.version))
        satellites = set(header.satellite_ids)
        for block in data.epochs:
            e = block.time
            stream.write(
                f"*  {e.year:4d} {e.month:2d} {e.day:2d} {e.hour:2d} {e.minute:2d} {e.second:11.8f}\n"
            )
            for record in block.records:
                if record.epoch != e or record.satellite not in satellites:
                    raise ParseError("SP3 record disagrees with its epoch or satellite header")
                stream.write(_record_line(record, header.version) + "\n")
                if record.raw_correlation is not None:
                    stream.write(record.raw_correlation + "\n")
            stream.writelines(raw + "\n" for raw in block.unknown_lines)
        stream.write("EOF\n")
