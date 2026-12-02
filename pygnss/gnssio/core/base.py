"""Reader protocols for paths and caller-owned file-like objects."""

from __future__ import annotations

from typing import BinaryIO, TextIO

from .compression import open_binary, open_text


class TextReader:
    """Implement parse() to consume a decoded text stream."""

    text_errors = "strict"

    @classmethod
    def read(cls, source, **options):
        """Open a path or stream and forward parser options without closing caller-owned input."""
        with open_text(source, errors=cls.text_errors) as stream:
            return cls.parse(stream, **options)

    @classmethod
    def parse(cls, stream: TextIO, **options):
        """Parse an already-decoded stream; implemented by individual readers."""
        raise NotImplementedError


class BinaryReader:
    """Implement parse() to consume a decompressed byte stream."""

    @classmethod
    def read(cls, source, **options):
        """Open a path or stream and forward parser options without closing caller-owned input."""
        with open_binary(source) as stream:
            return cls.parse(stream, **options)

    @classmethod
    def parse(cls, stream: BinaryIO, **options):
        """Parse an already-open byte stream; implemented by individual readers."""
        raise NotImplementedError
