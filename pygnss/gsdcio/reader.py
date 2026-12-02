"""Streaming readers for GSDC tables and Android GNSS Logger files."""

from __future__ import annotations

import csv
import gzip
import re
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from ._schema import csv_kind, parse_value

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import TextIO

    from ._schema import Kind, Value

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


class GsdcParseError(ValueError):
    """A GSDC source has an unknown schema or malformed record."""


@dataclass(frozen=True, slots=True)
class Record:
    """A row with native case-sensitive fields, file kind, section, and line number."""

    kind: Kind
    values: Mapping[str, Value]
    line: int
    message_type: str | None = None


@contextmanager
def _open(source: str | Path | TextIO):
    if hasattr(source, "read"):
        yield source, getattr(source, "name", "<stream>")
        return
    path = Path(source)
    opener = gzip.open if path.suffix.lower() == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
        yield handle, str(path)


def _header(columns, where):
    names = tuple(col.strip().removeprefix("\ufeff") for col in columns)
    if not names or any(not col for col in names):
        raise GsdcParseError(f"{where}: empty column name")
    if len(names) != len(set(names)):
        raise GsdcParseError(f"{where}: duplicate column name")
    return names


def _record(kind, columns, fields, number, source, message_type=None):
    where = f"{source}: line {number}"
    if len(fields) != len(columns):
        raise GsdcParseError(f"{where}: expected {len(columns)} fields, got {len(fields)}")
    values = {}
    for name, raw in zip(columns, fields, strict=True):
        try:
            values[name] = parse_value(name, raw)
        except ValueError as exc:
            raise GsdcParseError(f"{where}: invalid {name}: {exc}") from exc
    section = message_type if message_type is not None else values.get("MessageType")
    return Record(
        kind, MappingProxyType(values), number, section if isinstance(section, str) else None
    )


def _csv(handle, source, kind):
    rows = csv.reader(handle, strict=True)
    try:
        for head in rows:
            if head:
                break
        else:
            raise GsdcParseError(f"{source}: missing CSV header")
        columns = _header(head, f"{source}: line {rows.line_num}")
        actual = csv_kind(columns)
        if actual is None:
            raise GsdcParseError(f"{source}: unrecognized GSDC CSV header")
        if kind is not None and kind != actual:
            raise GsdcParseError(f"{source}: expected {kind} CSV, found {actual}")
        for row in rows:
            if row:
                yield _record(actual, columns, row, rows.line_num, source)
    except csv.Error as exc:
        raise GsdcParseError(f"{source}: line {rows.line_num}: {exc}") from exc


def _android_log(handle, source):
    schemas = {}
    for number, line in enumerate(handle, 1):
        line = line.removeprefix("\ufeff") if number == 1 else line
        text = line.strip()
        if not text:
            continue
        comment = text.startswith("#")
        contents = text[1:].lstrip() if comment else line
        if comment and ("," not in contents or not _NAME.fullmatch(contents.partition(",")[0])):
            continue
        where = f"{source}: line {number}"
        try:
            message, *fields = next(csv.reader([contents], strict=True))
        except csv.Error as exc:
            raise GsdcParseError(f"{where}: {exc}") from exc
        if comment:
            columns = _header(fields, where)
            if message in schemas and schemas[message] != columns:
                raise GsdcParseError(f"{where}: conflicting header for {message}")
            schemas[message] = columns
        else:
            if message not in schemas:
                raise GsdcParseError(f"{where}: no Android log header for {message!r}")
            yield _record("android_log", schemas[message], fields, number, source, message)
    if not schemas:
        raise GsdcParseError(f"{source}: no Android log section headers")


def iter_records(source: str | Path | TextIO, *, kind: Kind | None = None) -> Iterator[Record]:
    """Stream GSDC rows from a UTF-8 path, gzip path or caller-owned text stream.

    CSV type is inferred from its header; unnamed Android logs require
    `kind="android_log"`. Close the iterator explicitly when stopping early.
    """
    with _open(source) as (handle, name):
        filename = str(name).lower().removesuffix(".gz")
        if (
            kind == "android_log"
            or kind is None
            and filename.endswith(("gnsslog.txt", "gnss_log.txt"))
        ):
            yield from _android_log(handle, name)
        else:
            yield from _csv(handle, name, kind)


def read(source: str | Path | TextIO, *, kind: Kind | None = None) -> tuple[Record, ...]:
    """Load a GSDC file's rows; prefer iter_records for large observation files."""
    return tuple(iter_records(source, kind=kind))
