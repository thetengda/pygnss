"""Shared read, inspect, validation, and writer entry points."""

from __future__ import annotations

import io
import re
from contextlib import contextmanager
from decimal import InvalidOperation
from pathlib import Path

from ..filename import parse_product_filename
from .compression import open_binary
from .detection import detect
from .exceptions import CompressionError, ParseError, UnsupportedFormatError
from .metadata import Diagnostic, FileInfo, ValidationReport
from .registry import lookup


class _ReplayText(io.TextIOBase):
    def __init__(self, prefix, stream):
        self.prefix = io.StringIO(prefix)
        self.stream = stream

    def readable(self):
        return True

    def read(self, size=-1):
        first = self.prefix.read(size)
        if size < 0:
            return first + self.stream.read()
        return first + (self.stream.read(size - len(first)) if len(first) < size else "")

    def readline(self, size=-1):
        first = self.prefix.readline(size)
        if first.endswith("\n") or len(first) == size:
            return first
        return first + self.stream.readline(-1 if size < 0 else size - len(first))


def _name(source):
    return str(source if isinstance(source, (str, Path)) else getattr(source, "name", ""))


@contextmanager
def _open(source, format, member):
    name = _name(source)
    if hasattr(source, "read") and isinstance(source.read(0), str):
        if format:
            code, spec = lookup(format)
            if spec.binary:
                raise TypeError("binary format requires a byte stream")
            yield code, spec, source, ()
        else:
            prefix = source.read(8192)
            code, spec = lookup(detect(prefix, name))
            if spec.binary:
                raise TypeError("binary format requires a byte stream")
            yield code, spec, _ReplayText(prefix, source), ()
        return
    chain = []
    with open_binary(source, member=member, compression_chain=chain) as binary:
        code, spec = lookup(format or detect(binary.peek(8192), member or name))
        if spec.binary:
            yield code, spec, binary, tuple(chain)
        else:
            errors = getattr(spec.resolve(), "text_errors", "strict")
            stream = io.TextIOWrapper(binary, encoding="utf-8-sig", errors=errors)
            try:
                yield code, spec, stream, tuple(chain)
            finally:
                stream.detach()


def read(source, *, format: str | None = None, member=None, **options):
    """Read a path or an open stream; explicit format overrides signatures."""
    with _open(source, format, member) as (_, spec, stream, _):
        return spec.resolve().parse(stream, **options)


def iter_records(source, *, format: str | None = None, member=None, **options):
    """Stream records for formats that expose an incremental parser."""
    with _open(source, format, member) as (code, spec, stream, _):
        reader = spec.resolve()
        for name in ("iter_records", "iter_epochs", "iter_messages"):
            parser = getattr(reader, name, None)
            if parser is not None:
                yield from parser(stream, **options)
                return
        raise UnsupportedFormatError(f"no record iterator for {code}")


def inspect(source, *, format: str | None = None, member=None) -> FileInfo:
    """Inspect bounded headers; unreported time bounds are not inferred from the body."""
    name = member or _name(source)
    with _open(source, format, member) as (code, spec, stream, chain):
        version, bounds = None, None
        metadata = {}
        if not spec.binary:
            reader = spec.resolve()
            get_header = getattr(reader, "parse_header", None)
            if get_header:
                header = get_header(stream)
                version = getattr(header, "version", None)
                metadata["header"] = header
                if getattr(header, "compact_version", None):
                    chain = (*chain, "hatanaka")
                for a, b in (("first_epoch", "last_epoch"), ("start", "end")):
                    start, end = getattr(header, a, None), getattr(header, b, None)
                    if start is not None or end is not None:
                        bounds = (start, end)
                        break
            else:
                first = stream.readline(4096).rstrip("\r\n")
                metadata["first_record"] = first
                if code == "sp3" and re.match(r"^#[abcd][PV]", first):
                    version = first[1]
                elif code in {
                    "clk",
                    "antex",
                    "ionex",
                    "erp",
                    "sinex",
                    "satellite-sinex",
                    "bia",
                    "sinex-tro",
                    "orbex",
                    "geo-sbas",
                }:
                    match = re.search(r"\d+\.\d+", first[:16])
                    version = match.group(0) if match else None
        elif code in {"rtcm2", "rtcm3", "igs-ssr"}:
            version = {"rtcm2": "2.x", "rtcm3": "3.x", "igs-ssr": "1.0"}[code]
        try:
            metadata["product_filename"] = parse_product_filename(name)
        except ParseError:
            pass
        return FileInfo(
            code, str(version) if version is not None else None, chain, bounds, metadata
        )


def validate(source, *, format: str | None = None, member=None, **options) -> ValidationReport:
    """Parse and collect format-specific errors. Not comprehensive spec certification."""
    code = None
    try:
        with _open(source, format, member) as (code, spec, stream, _):
            data = spec.resolve().parse(stream, **options)
            errors = []
            warnings = []
            for issue in getattr(data, "issues", ()):
                errors.append(Diagnostic("structure", str(issue)))
            for issue in getattr(data, "diagnostics", ()):
                warnings.append(Diagnostic("consistency", str(issue)))
            return ValidationReport(code, tuple(errors), tuple(warnings))
    except UnsupportedFormatError as exc:
        return ValidationReport(code, (Diagnostic("version-or-format", str(exc)),))
    except CompressionError as exc:
        return ValidationReport(code, (Diagnostic("compression", str(exc)),))
    except ParseError as exc:
        return ValidationReport(code, (Diagnostic("structure", str(exc)),))
    except (UnicodeError, ValueError, InvalidOperation, OverflowError) as exc:
        return ValidationReport(code, (Diagnostic("syntax", str(exc)),))
    except OSError as exc:
        return ValidationReport(code, (Diagnostic("io", str(exc)),))


def write(data, destination, *, format: str | None = None, **options):
    """Write supported scientific models; raise for reader-only formats."""
    _, spec = lookup(format or detect("", _name(destination)))
    return spec.resolve_writer().write(data, destination, **options)
