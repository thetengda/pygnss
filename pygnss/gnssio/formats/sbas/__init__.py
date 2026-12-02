"""IGS GEO broadcast (SBAS) exchange file, Tables S-1 to S-3."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem


@dataclass(frozen=True, slots=True)
class SbasReceiver:
    """File-local receiver index, hardware description, and firmware version."""

    index: int
    receiver_type: str
    firmware: str


@dataclass(frozen=True, slots=True)
class GeoSbasHeader:
    """Declared receivers and original GEO SBAS header lines."""

    receivers: tuple[SbasReceiver, ...]
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SbasRecord:
    """A framed legacy broadcast payload at receiver GPS time, with unvalidated inner CRC."""

    identifier: int
    epoch: Epoch
    band: str
    receiver_index: int
    transmission_system: str
    frame_type: int
    data: bytes


@dataclass(frozen=True, slots=True)
class GeoSbasFile:
    """Materialized GEO broadcast data exchange product."""

    version: str
    header: GeoSbasHeader
    records: tuple[SbasRecord, ...]


def _read_header(rows):
    line_no, line = next(rows, (1, ""))
    if line[60:80].strip() != "RINEX VERSION / TYPE" or line[20:21] != "B":
        raise ParseError("GEO SBAS lacks a RINEX VERSION / TYPE B header")
    version = line[:9].strip()
    if version != "2.10":
        raise UnsupportedFormatError(f"Unsupported GEO SBAS version {version}")
    header, receivers = [line], {}
    for line_no, line in rows:
        header.append(line)
        label = line[60:80].strip()
        if label == "REC INDEX/TYPE/VERS":
            try:
                index = int(line[3:6])
            except ValueError as exc:
                raise ParseError(f"GEO SBAS line {line_no}: bad receiver index") from exc
            if not 1 <= index <= 99 or index in receivers:
                raise ParseError(f"GEO SBAS line {line_no}: invalid or duplicate receiver index")
            receivers[index] = SbasReceiver(index, line[20:40].strip(), line[40:60].strip())
        elif label == "END OF HEADER":
            return version, GeoSbasHeader(tuple(receivers.values()), tuple(header))
    raise ParseError("GEO SBAS lacks END OF HEADER")


def _records(rows, header):
    indices = {receiver.index for receiver in header.receivers} | {0}
    for line_no, line in rows:
        if not line.strip():
            continue
        try:
            raw_ident, raw_year, mo, d, h, mi, sec, band, size, rcvr, tx = line.split()
            ident, year, month, day, hour, minute = map(int, (raw_ident, raw_year, mo, d, h, mi))
            second, count, index = Decimal(sec), int(size), int(rcvr)
            if not 0 <= year <= 99:
                raise ValueError("invalid two-digit year")
            epoch = Epoch(
                year + (1900 if year >= 80 else 2000),
                month,
                day,
                hour,
                minute,
                second,
                TimeSystem.GPS,
            )
            if not band or not tx or not 1 <= count <= 999 or index not in indices:
                raise ValueError("invalid band, transmission, byte count, or receiver reference")
            if tx == "SBA" and (band != "L1" or count < 32):
                raise ValueError("invalid legacy SBAS L1 data length")
            frame_type, data = None, bytearray()
            while len(data) < count:
                row_no, body = next(rows, (line_no, ""))
                expected = min(18, count - len(data))
                octets = body[7:].split()
                if len(octets) != expected or any(len(octet) != 2 for octet in octets):
                    raise ValueError(f"bad hexadecimal data width at line {row_no}")
                if frame_type is None:
                    frame_type = int(body[1:3])
                elif body[:7].strip():
                    raise ValueError(f"unexpected continuation prefix at line {row_no}")
                data.extend(bytes.fromhex(" ".join(octets)))
            yield SbasRecord(ident, epoch, band, index, tx, frame_type, bytes(data))
        except (ValueError, InvalidOperation) as exc:
            raise ParseError(f"GEO SBAS line {line_no}: {exc}") from exc


class GeoSbasReader(TextReader):
    """Read SBAS exchange records, preserving the message bytes and receiver metadata.

    Does not decode DO-229 correction fields or verify the inner broadcast CRC.
    """

    @classmethod
    def iter_records(cls, stream: TextIO):
        """Yield SBAS exchange records with raw broadcast bytes."""
        rows = enumerate((line.rstrip("\r\n") for line in stream), 1)
        _, header = _read_header(rows)
        yield from _records(rows, header)

    @classmethod
    def parse(cls, stream: TextIO, **options) -> GeoSbasFile:
        """Read the GEO exchange header and all records from an ASCII stream."""
        rows = enumerate((line.rstrip("\r\n") for line in stream), 1)
        version, header = _read_header(rows)
        return GeoSbasFile(version, header, tuple(_records(rows, header)))


__all__ = ["GeoSbasFile", "GeoSbasHeader", "GeoSbasReader", "SbasReceiver", "SbasRecord"]
