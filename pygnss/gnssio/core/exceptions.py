"""GNSS I/O failures."""


class ParseError(ValueError):
    """The input does not conform to the reader's supported grammar."""


class UnsupportedFormatError(ParseError):
    """The format, version, or option is not implemented."""


class CompressionError(ParseError):
    """The input compression or archive layout cannot be decoded."""
