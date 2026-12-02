"""File and dataset I/O for the Google Smartphone Decimeter Challenge."""

from .dataset import Trip, discover_trips
from .reader import GsdcParseError, Record, iter_records, read

__all__ = ["GsdcParseError", "Record", "Trip", "discover_trips", "iter_records", "read"]
