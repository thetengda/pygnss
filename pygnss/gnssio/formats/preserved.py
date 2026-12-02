"""Capture source text independently of the structured data model."""

from collections.abc import Iterable, Iterator


def capture_lines(lines: Iterable[str], source: list[str]) -> Iterator[str]:
    """Retain normalized source rows without changing what the reader consumes."""
    for line in lines:
        source.append(line.rstrip("\r\n"))
        yield line
