"""RINEX OBS/NAV/MET reader with Compact RINEX preprocessing."""

from dataclasses import dataclass, replace
from io import StringIO
from itertools import chain
from typing import TextIO, cast

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from .base import HeaderRecord, Lines, RinexHeader, header_record, read_header
from .crinex import compress_crinex, decompress_crinex
from .met import MeteorologicalRecord, iter_meteorology
from .nav import NavigationRecord, iter_navigation
from .nav_fields import NavigationField
from .obs import Observation, ObservationEpoch, SatelliteObservation, iter_observations
from .obs_writer import RinexObsWriter
from .writer import RinexWriter


@dataclass(frozen=True, slots=True)
class RinexData:
    """A parsed OBS, NAV or MET product with its source header and ordered records."""

    header: RinexHeader
    records: tuple[ObservationEpoch | NavigationRecord | MeteorologicalRecord, ...]

    @property
    def version(self) -> str:
        """Return the normalized source RINEX version, not the Compact RINEX version."""
        return self.header.version

    @property
    def observations(self) -> tuple[ObservationEpoch, ...]:
        """Return epochs and observation events in file order, or empty for NAV/MET."""
        return (
            cast("tuple[ObservationEpoch, ...]", self.records)
            if self.header.file_type == "O"
            else ()
        )

    @property
    def navigation(self) -> tuple[NavigationRecord, ...]:
        """Return broadcast messages in file order, or empty for OBS/MET."""
        return (
            cast("tuple[NavigationRecord, ...]", self.records)
            if self.header.file_type == "N"
            else ()
        )

    @property
    def meteorology(self) -> tuple[MeteorologicalRecord, ...]:
        """Return GPS-time weather samples in file order, or empty for OBS/NAV."""
        return (
            cast("tuple[MeteorologicalRecord, ...]", self.records)
            if self.header.file_type == "M"
            else ()
        )


def _open_records(stream: TextIO, *, header_only: bool = False):
    first = stream.readline()
    rec = header_record(first.rstrip("\r\n"))
    if rec.label != "CRINEX VERS   / TYPE":
        lines = Lines(chain((first,), stream))
        return read_header(lines), lines
    version = rec.value[:9].strip()
    if version not in {"1.0", "3.0", "1.00", "3.00"}:
        raise UnsupportedFormatError(f"unsupported CRINEX version {version!r}")
    second = stream.readline()
    pgm = header_record(second.rstrip("\r\n"))
    if pgm.label != "CRINEX PROG / DATE":
        raise ParseError("Compact RINEX: missing CRINEX PROG / DATE record")
    if header_only:
        lines = Lines(stream)
    else:
        data = (first + second + stream.read()).encode("ascii")
        lines = Lines(StringIO(decompress_crinex(data).decode("ascii")))
    header = read_header(lines)
    if header.file_type != "O":
        raise ParseError("Compact RINEX wraps only observation files")
    return replace(header, compact_version=version, compact_records=(rec, pgm)), lines


class RinexReader(TextReader):
    """Read fixed-width RINEX OBS, NAV and MET without applying model corrections.

    The plain reader keeps source units and does not convert time systems.
    Compact observations are decoded first by the optional Hatanaka codec."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> RinexData:
        """Read a complete data product from an already opened text stream."""
        header, lines = _open_records(stream)
        return RinexData(header, tuple(cls._records(lines, header)))

    @classmethod
    def parse_header(cls, stream: TextIO, **options) -> RinexHeader:
        """Read the header without loading ordinary RINEX records."""
        # The CRINEX prelude precedes an ordinary RINEX header; skip it rather
        # than invoking the whole-payload codec for an inspection.
        return _open_records(stream, header_only=True)[0]

    @classmethod
    def iter_records(cls, stream: TextIO, **options):
        """Yield one record at a time from an open RINEX text stream.

        Plain RINEX streaming is bounded by a record; CRINEX currently uses
        the optional codec's whole-file interface.
        """
        header, lines = _open_records(stream)
        yield from cls._records(lines, header)

    @staticmethod
    def _records(lines, header):
        return {"O": iter_observations, "N": iter_navigation, "M": iter_meteorology}[
            header.file_type
        ](lines, header)


__all__ = [
    "HeaderRecord",
    "MeteorologicalRecord",
    "NavigationField",
    "NavigationRecord",
    "Observation",
    "ObservationEpoch",
    "RinexData",
    "RinexHeader",
    "RinexObsWriter",
    "RinexReader",
    "RinexWriter",
    "SatelliteObservation",
    "compress_crinex",
    "decompress_crinex",
]
