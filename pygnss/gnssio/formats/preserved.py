"""Same-version export for products whose grammar is not fully modeled."""

from collections.abc import Iterable, Iterator
from io import StringIO

from ..core.exceptions import ParseError
from ..core.provenance import writer_software
from ..core.text_output import check_lines, write_text


def capture_lines(lines: Iterable[str], source: list[str]) -> Iterator[str]:
    """Retain normalized source rows without changing what the reader consumes."""
    for line in lines:
        source.append(line.rstrip("\r\n"))
        yield line


def write_preserved(data, destination, model, reader, *, comment: str, index: int) -> None:
    """Write original rows after checking the current model matches the source."""
    if not isinstance(data, model) or not data.source_lines:
        raise ParseError("writer requires an unmodified product read from source")
    lines = data.source_lines
    check_lines(lines)
    restored = reader.parse(StringIO("\n".join(lines) + "\n"))
    if restored != data or restored.source_lines != lines:
        raise ParseError("writer requires an unmodified product; typed edits are not supported")
    stamp = comment.format(stamp=f"Written by {writer_software()}")
    if stamp not in lines:
        lines = (*lines[:index], stamp, *lines[index:])
    write_text(destination, lambda stream: stream.writelines(row + "\n" for row in lines))
