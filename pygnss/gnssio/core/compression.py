"""Magic-based archive decoding; never extract archive entries as paths."""

from __future__ import annotations

import bz2
import gzip
import io
import shutil
import tempfile
import zipfile
import zlib
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .exceptions import CompressionError


class _Borrowed(io.RawIOBase):
    """Allow buffering without closing a caller-owned stream."""

    def __init__(self, stream):
        super().__init__()
        self.stream = stream

    def readable(self):
        return True

    def readinto(self, buf):
        data = self.stream.read(len(buf))
        if data is None:
            return None
        buf[: len(data)] = data
        return len(data)


def compression_magic(prefix: bytes) -> str | None:
    """Identify a supported archive by its bytes rather than its filename."""
    if prefix.startswith(b"\x1f\x8b"):
        return "gzip"
    if prefix.startswith(b"BZh"):
        return "bzip2"
    if prefix.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip"
    if prefix.startswith(b"\x1f\x9d"):
        return "compress"
    return None


@contextmanager
def binary_input(source):
    """Borrow a caller stream or open a path as buffered bytes."""
    with ExitStack() as stack:
        if hasattr(source, "read"):
            if isinstance(source.read(0), str):
                raise TypeError("binary input expected")
            stream = stack.enter_context(io.BufferedReader(_Borrowed(source)))
        else:
            stream = stack.enter_context(Path(source).open("rb"))
        yield stream


@contextmanager
def open_binary(source, *, member=None, max_layers=2, compression_chain=None):
    """Open input bytes from a path or binary stream, unwrapping supported containers."""
    with binary_input(source) as raw, ExitStack() as stack:
        layer = raw
        seen = 0
        method = None
        try:
            while (method := compression_magic(layer.peek(4)[:4])) is not None:
                seen += 1
                if seen > max_layers:
                    raise CompressionError(f"more than {max_layers} compression layers")
                if compression_chain is not None:
                    compression_chain.append(method)
                if method == "gzip":
                    layer = stack.enter_context(io.BufferedReader(gzip.GzipFile(fileobj=layer)))
                elif method == "bzip2":
                    layer = stack.enter_context(io.BufferedReader(bz2.BZ2File(layer)))
                elif method == "zip":
                    if layer.seekable():
                        catalog = layer
                    else:
                        catalog = stack.enter_context(
                            tempfile.SpooledTemporaryFile(max_size=8 << 20)
                        )
                        shutil.copyfileobj(layer, catalog)
                        catalog.seek(0)
                    archive = stack.enter_context(zipfile.ZipFile(catalog))
                    entries = [item for item in archive.infolist() if not item.is_dir()]
                    if member is not None:
                        entries = [item for item in entries if item.filename == member]
                    if len(entries) != 1:
                        raise CompressionError("ZIP must contain exactly one selected data member")
                    layer = stack.enter_context(io.BufferedReader(archive.open(entries[0])))
                else:
                    try:
                        from unlzw3 import unlzw
                    except ImportError as exc:
                        raise CompressionError("install pygnss[compress] to read UNIX .Z") from exc
                    data = layer.read((128 << 20) + 1)
                    if len(data) > 128 << 20:
                        raise CompressionError(".Z input exceeds the 128 MiB in-memory limit")
                    try:
                        layer = stack.enter_context(io.BufferedReader(io.BytesIO(unlzw(data))))
                    except ValueError as exc:
                        raise CompressionError(f"invalid UNIX .Z input: {exc}") from exc
            yield layer
        except (gzip.BadGzipFile, zipfile.BadZipFile, EOFError, zlib.error, RuntimeError) as exc:
            if not seen:
                raise
            raise CompressionError(f"compressed data error: {exc}") from exc
        except OSError as exc:
            if not seen:
                raise
            raise CompressionError(f"compressed data error: {exc}") from exc


@contextmanager
def open_text(source, *, encoding="utf-8-sig", errors="strict", member=None):
    """Provide text input; do not close streams already supplied as text."""
    if hasattr(source, "read") and isinstance(source.read(0), str):
        yield source
        return
    with open_binary(source, member=member) as binary:
        wrapper = io.TextIOWrapper(binary, encoding=encoding, errors=errors)
        try:
            yield wrapper
        finally:
            wrapper.detach()
