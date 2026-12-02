"""Serialization helpers for typed SINEX blocks and explicitly opaque metadata."""

from datetime import date
from decimal import Decimal
from io import StringIO

from ...core.exceptions import ParseError
from ...core.provenance import writer_software
from ...core.text_output import check_lines, write_text


def token(value: str, width: int, *, right: bool = False) -> str:
    """Format printable ASCII into an exact SINEX text field."""
    if len(value) > width or not value.isascii() or any(ord(c) < 32 for c in value):
        raise ParseError(f"SINEX label does not fit A{width}")
    return value.rjust(width) if right else value.ljust(width)


def decimal_field(value: Decimal | None, width: int, *, scientific: bool = False) -> str:
    """Format an exact decimal, using scientific notation when needed."""
    if value is None:
        return " " * width
    if not isinstance(value, Decimal) or not value.is_finite() or abs(value.adjusted()) > 99:
        raise ParseError("SINEX expected finite Decimal with supported magnitude")
    for digits in range(width - 6, -1, -1) if scientific else ():
        candidate = f"{value:.{digits}E}"
        if len(candidate) <= width and Decimal(candidate) == value:
            return candidate.rjust(width)
    for candidate in (str(value), format(value, "f")):
        if len(candidate) <= width:
            return candidate.rjust(width)
    raise ParseError(f"SINEX value does not fit width {width} exactly")


def epoch_text(epoch, *, long_year: bool = False) -> str:
    """Write an exact year/day/second timestamp, retaining the open sentinel."""
    if epoch is None:
        return ("0000" if long_year else "00") + ":000:00000"
    if not long_year and not 1950 <= epoch.year <= 2049:
        raise ParseError("SINEX epoch is outside the two-digit year window")
    day = date(epoch.year, epoch.month, epoch.day).timetuple().tm_yday
    seconds = epoch.hour * 3600 + epoch.minute * 60 + int(epoch.second)
    fraction = format(epoch.second, "f").partition(".")[2].rstrip("0")
    tail = f".{fraction}" if fraction else ""
    return (
        f"{epoch.year:04d}" if long_year else f"{epoch.year % 100:02d}"
    ) + f":{day:03d}:{seconds:05d}{tail}"


def write_blocks(data, destination, magic, readers, replacements, validate):
    """Generate known block records, preserving opaque blocks and comments."""
    stamp = f"* Written by {writer_software()}"
    sources = data.source_lines
    if sources:
        # Capture only comments outside blocks and casing of the envelope, not data.
        covered = {
            index
            for block in data.blocks
            for index in range(block.line_number - 1, block.line_number + len(block.lines) + 1)
        }
        comments = [
            row for index, row in enumerate(sources) if index not in covered and row.startswith("*")
        ]
    else:
        comments = []
    if stamp not in comments:
        comments.insert(0, stamp)
    rows = [data.header.raw, *comments]
    for index, block in enumerate(data.blocks):
        rows.append(" ".join((f"+{block.name}", *block.arguments)))
        if index in replacements:
            rows.extend(line for line in block.lines if line.startswith("*") or not line.strip())
            rows.extend(replacements[index])
        else:
            rows.extend(block.lines)
        rows.append(f"-{block.name}")
    rows.append(f"%END{magic}")
    check_lines(tuple(rows))
    restored = readers.parse(StringIO("\n".join(rows) + "\n"))
    validate(restored)
    write_text(destination, lambda stream: stream.writelines(row + "\n" for row in rows))
