"""RTCM 2 (6-of-8 transport), with IS-GPS-200 word parity and selected bodies."""

from dataclasses import dataclass
from decimal import Decimal
from typing import BinaryIO

from ...core.base import BinaryReader
from ...core.exceptions import ParseError
from .bits import BitReader

_PARITY_MASKS = (0xBB1F3480, 0x5D8F9A40, 0xAEC7CD00, 0x5763E680, 0x6BB1F340, 0x8B7A89C0)


def _decode_word(word: int) -> bytes | None:
    data_word = word ^ 0x3FFFFFC0 if word & 0x40000000 else word
    parity = 0
    for mask in _PARITY_MASKS:
        parity = (parity << 1) | ((data_word & mask).bit_count() & 1)
    if parity == word & 63:
        return ((data_word >> 6) & 0xFFFFFF).to_bytes(3, "big")
    return None


@dataclass(frozen=True, slots=True)
class Rtcm2Dgps:
    """One type 1/9 GPS differential correction in metres and metres per second."""

    prn: int
    udre: int
    issue_of_data: int
    pseudorange_correction_m: Decimal | None
    range_rate_correction_mps: Decimal | None


@dataclass(frozen=True, slots=True)
class Rtcm2Message:
    """RTCM 2 header fields and parity-stripped body; z-count is seconds within the hour."""

    message_type: int
    station_id: int
    z_count_s: Decimal
    sequence: int
    station_health: int
    payload: bytes
    position_xyz_m: tuple[Decimal, ...] | None = None
    dgps: tuple[Rtcm2Dgps, ...] | None = None


@dataclass(frozen=True, slots=True)
class Rtcm2File:
    """Materialized RTCM 2 records; this transport has no global header."""

    version: str
    header: None
    records: tuple[Rtcm2Message, ...]


def _decode_message(message: bytes) -> Rtcm2Message:
    bits = BitReader(message)
    bits.uint(8)
    number, station, ticks = bits.uint(6) or 64, bits.uint(10), bits.uint(13)
    seq = bits.uint(3)
    bits.uint(5)
    health = bits.uint(3)
    if ticks >= 6000:
        raise ParseError("RTCM2 modified z-count exceeds one hour")
    position, dgps = None, None
    if number == 3:
        if len(message) != 18:
            raise ParseError("RTCM2 type 3 station position must contain four data words")
        position = tuple(Decimal(bits.signed(32)) / 100 for _ in range(3))
    if number in (1, 9):
        records = []
        for _ in range((len(message) - 6) * 8 // 40):
            scale = bits.uint(1)
            udre, prn = bits.uint(2), bits.uint(5) or 32
            prc, rrc, iod = bits.signed(16), bits.signed(8), bits.uint(8)
            prc_m = Decimal(prc) * (Decimal("0.32") if scale else Decimal("0.02"))
            rrc_mps = Decimal(rrc) * (Decimal("0.032") if scale else Decimal("0.002"))
            records.append(
                Rtcm2Dgps(
                    prn,
                    udre,
                    iod,
                    None if prc == -32768 else prc_m,
                    None if rrc == -128 else rrc_mps,
                )
            )
        dgps = tuple(records)
    return Rtcm2Message(
        number, station, ticks * Decimal("0.6"), seq, health, message[6:], position, dgps
    )


class Rtcm2Framer:
    """Incremental RTCM 2, using two preceding word parity bits when available.

    Before the first lock a non-parity-valid preamble is ignored, since
    the byte/word phase is unknown. Strict mode raises on parity failure
    or truncation once a parity-valid preamble is accepted.
    """

    def __init__(self, *, strict: bool = True):
        """Initialize transport alignment and select whether post-lock parity failures raise."""
        self.strict = strict
        self._buffer = bytearray()
        self._last = 0
        self._phase = 0
        self._words = 0

    def feed(self, chunk: bytes):
        """Yield complete byte-aligned payloads after reversing the 6-of-8 transport and checking parity."""
        for byte in chunk:
            if byte & 0xC0 != 0x40:
                continue
            for i in range(6):
                self._last = (self._last * 2 + ((byte >> i) & 1)) & 0xFFFFFFFF
                if not self._buffer:
                    actual = (self._last >> 22) & 0xFF
                    if self._last & 0x40000000:
                        actual ^= 0xFF
                    if actual != 0x66:
                        continue
                    data = _decode_word(self._last)
                    if data is not None:
                        self._buffer.extend(data)
                        self._phase, self._words = 0, 0
                    continue
                self._phase += 1
                if self._phase != 30:
                    continue
                self._phase = 0
                data = _decode_word(self._last)
                if data is None:
                    self._buffer.clear()
                    if self.strict:
                        raise ParseError("RTCM2 word parity mismatch")
                    continue
                self._buffer.extend(data)
                if len(self._buffer) == 6:
                    self._words = self._buffer[5] >> 3
                if len(self._buffer) == 6 + 3 * self._words:
                    result = bytes(self._buffer)
                    self._buffer.clear()
                    yield result

    def finish(self):
        """Detect an unfinished message once the input ends."""
        if self.strict and self._buffer:
            raise ParseError("truncated RTCM2 message after verified preamble")


class Rtcm2Reader(BinaryReader):
    """Read RTCM 2. Types 1, 3, 9 decoded; other payloads retained."""

    @classmethod
    def iter_records(cls, stream: BinaryIO, *, strict: bool = True, chunk_size: int = 65536):
        """Iterate over verified messages without anchoring z-count to a particular date."""
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        framer = Rtcm2Framer(strict=strict)
        while chunk := stream.read(chunk_size):
            for message in framer.feed(chunk):
                try:
                    yield _decode_message(message)
                except ParseError:
                    if strict:
                        raise
        framer.finish()

    @classmethod
    def parse(cls, stream: BinaryIO, **options):
        """Read a binary stream into a materialized RTCM 2 file."""
        records = tuple(cls.iter_records(stream, **options))
        if not records:
            raise ParseError("no verified RTCM2 messages found")
        return Rtcm2File("2.x", None, records)
