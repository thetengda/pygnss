"""Utilities for safe, line-oriented scientific product output."""

import gzip
from collections.abc import Callable
from io import TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO

from .exceptions import ParseError, UnsupportedFormatError


def write_text(
    destination: str | Path | TextIO,
    emit: Callable[[TextIO], None],
    *,
    encoding: str = "utf-8",
    errors: str = "strict",
    suffix_depth: int = 2,
    suffix_error: str = "product writer supports only plain text or gzip",
) -> None:
    """Borrow text streams or atomically replace a plain or gzip path."""
    if hasattr(destination, "write"):
        emit(destination)  # type: ignore[arg-type]
        return
    path = Path(destination)
    if {ext.lower() for ext in path.suffixes[-suffix_depth:]} & {".z", ".zip", ".bz2", ".xz"}:
        raise UnsupportedFormatError(suffix_error)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        if path.suffix.lower() == ".gz":
            with (
                staged.open("wb") as raw,
                gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed,
                TextIOWrapper(compressed, encoding=encoding, errors=errors, newline="\n") as stream,
            ):
                emit(stream)
        else:
            with staged.open("w", encoding=encoding, errors=errors, newline="\n") as stream:
                emit(stream)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def check_lines(lines: tuple[str, ...]) -> None:
    """Reject embedded line breaks and non-encodable text in a tuple of source rows."""
    if not lines or any(
        not isinstance(line, str) or "\r" in line or "\n" in line or "\x00" in line
        for line in lines
    ):
        raise ParseError("writer requires valid source lines")
    try:
        for line in lines:
            line.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ParseError("writer requires UTF-8 source lines") from exc
