"""EarthScope/UNAVCO BINEX regular forward frames and selected record headers."""

from binascii import crc_hqx
from dataclasses import dataclass
from decimal import Decimal
from functools import reduce
from operator import xor
from typing import BinaryIO

from ...core.base import BinaryReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch

_FORWARD = {0xE2: "big", 0xC2: "little"}
_UNSUPPORTED_START = (0xD2, 0xF2, 0xC8, 0xE8, 0xD8, 0xF8)


def _ubnxi(data, at, endian):
    value = 0
    for i in range(4):
        byte = data[at + i]
        bits = 8 if i == 3 else 7
        field = byte & ((1 << bits) - 1)
        value = (value << bits) | field if endian == "big" else value | (field << (7 * i))
        if i == 3 or not byte & 0x80:
            return value, at + i + 1
    raise AssertionError("BINEX ubnxi not terminated")


@dataclass(frozen=True, slots=True)
class BinexRecord:
    """One checksum-verified record with a raw body and optional header information."""

    record_id: int
    byte_order: str
    payload: bytes
    offset: int
    subrecord_id: int | None = None
    epoch: Epoch | None = None
    source: int | None = None
    # Observation time references can differ: retain the raw tag without anchoring it.
    time_tag_raw_s_since_gps_origin: Decimal | None = None


@dataclass(frozen=True, slots=True)
class BinexFile:
    """Materialized BINEX records; the transport does not define a global header."""

    version: str
    header: None
    records: tuple[BinexRecord, ...]


def _record(ident, order, payload, offset):
    sub, epoch, source, tag = None, None, None, None
    if ident == 0:
        if len(payload) < 6 or payload[4] >= 240:
            raise ParseError("invalid BINEX metadata time tag")
        minutes = int.from_bytes(payload[:4], order)
        week, minute_of_week = divmod(minutes, 10080)
        tag = minutes * 60 + payload[4] * Decimal("0.25")
        try:
            epoch = Epoch.from_week_tow(week, minute_of_week * 60 + payload[4] * Decimal("0.25"))
        except (OverflowError, ValueError) as exc:
            raise ParseError("BINEX metadata calendar time is out of range") from exc
        source = payload[5]
    elif ident in (1, 0x7D, 0x7E, 0x7F):
        try:
            sub, _ = _ubnxi(payload, 0, order)
        except IndexError as exc:
            raise ParseError("truncated BINEX subrecord identifier") from exc
        if ident == 0x7F and sub in (3, 5):
            if len(payload) < 8:
                raise ParseError("truncated BINEX observation header")
            minutes = int.from_bytes(payload[1:5], order)
            millis = int.from_bytes(payload[5:7], order)
            if millis >= 60000:
                raise ParseError("invalid BINEX observation millisecond field")
            tag = minutes * 60 + millis * Decimal("0.001")
    return BinexRecord(ident, order, payload, offset, sub, epoch, source, tag)


class BinexFramer:
    """Incremental BINEX reading, sync 0xe2/0xc2 and checksums covering <=4095 bytes."""

    def __init__(self, *, strict: bool = True):
        """Start a framer; strict mode stops at malformed or unsupported candidates."""
        self.strict = strict
        self._buffer = bytearray()
        self._offset = 0

    def _error(self, i, reason, *, unsupported=False):
        if self.strict:
            error_cls = UnsupportedFormatError if unsupported else ParseError
            raise error_cls(f"BINEX byte {self._offset + i}: {reason}")

    def _drain(self, eof):
        buf = self._buffer
        i = 0
        while i < len(buf):
            sync = buf[i]
            if sync not in _FORWARD:
                if sync in _UNSUPPORTED_START:
                    self._error(i, f"unsupported sync byte 0x{sync:02x}", unsupported=True)
                i += 1
                continue
            order = _FORWARD[sync]
            try:
                ident, after_id = _ubnxi(buf, i + 1, order)
                length, after_length = _ubnxi(buf, after_id, order)
            except IndexError:
                if not eof:
                    break
                self._error(i, "truncated frame header")
                i += 1
                continue
            end = after_length + length
            covered = end - i - 1
            if covered >= 4096:
                self._error(
                    i, "unsupported CRC size (record exceeds 4095 covered bytes)", unsupported=True
                )
                i += 1
                continue
            n = 1 if covered < 128 else 2
            if end + n > len(buf):
                if not eof:
                    break
                self._error(i, "truncated BINEX frame")
                i += 1
                continue
            data = buf[i + 1 : end]
            actual = reduce(xor, data, 0) if n == 1 else crc_hqx(data, 0)
            expected = int.from_bytes(buf[end : end + n], order)
            if actual != expected:
                self._error(i, "checksum mismatch")
                i += 1
                continue
            try:
                yield _record(ident, order, bytes(buf[after_length:end]), self._offset + i)
            except ParseError:
                if self.strict:
                    raise
            i = end + n
        if i:
            del buf[:i]
            self._offset += i

    def feed(self, chunk):
        """Consume a chunk and yield all completed, checksum-verified records."""
        self._buffer.extend(chunk)
        yield from self._drain(False)

    def finish(self):
        """Drain final buffered bytes and detect incomplete frames."""
        yield from self._drain(True)


class BinexReader(BinaryReader):
    """Read regular forward BINEX, without decoding specialized navigation or observation bodies."""

    @classmethod
    def iter_records(cls, stream: BinaryIO, *, strict=True, chunk_size=65536):
        """Incrementally yield verified records using the given input chunk size."""
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        framer = BinexFramer(strict=strict)
        while data := stream.read(chunk_size):
            yield from framer.feed(data)
        yield from framer.finish()

    @classmethod
    def parse(cls, stream: BinaryIO, **options):
        """Read a binary stream into a materialized BINEX file."""
        records = tuple(cls.iter_records(stream, **options))
        if not records:
            raise ParseError("no supported BINEX frames found")
        return BinexFile("BINEX", None, records)


__all__ = ["BinexFile", "BinexFramer", "BinexReader", "BinexRecord"]
