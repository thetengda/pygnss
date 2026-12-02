"""GNSS scientific data I/O with native Windows and cross-platform support."""

from .core.api import inspect, iter_records, read, validate, write
from .core.exceptions import CompressionError, ParseError, UnsupportedFormatError
from .core.registry import exported_reader, supported_formats
from .filename import ProductFilename, parse_product_filename
from .models import Epoch, LeapSecondTable, TimeSystem

__all__ = [
    "AntexReader",
    "BiasSinexReader",
    "ClockReader",
    "CompressionError",
    "Epoch",
    "IonexReader",
    "LeapSecondTable",
    "ParseError",
    "ProductFilename",
    "RinexReader",
    "SinexReader",
    "SinexTroReader",
    "Sp3Reader",
    "TimeSystem",
    "UnsupportedFormatError",
    "inspect",
    "iter_records",
    "parse_product_filename",
    "read",
    "supported_formats",
    "validate",
    "write",
]


def __getattr__(name):
    return exported_reader(name)
