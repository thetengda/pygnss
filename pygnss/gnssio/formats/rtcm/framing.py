"""Incremental RTCM 3 transport framing and CRC-24Q."""

from dataclasses import dataclass

from ...core.exceptions import ParseError


def _crc_table() -> tuple[int, ...]:
    values = []
    for i in range(256):
        residue = i << 16
        for _ in range(8):
            residue <<= 1
            if residue & 0x1000000:
                residue ^= 0x1864CFB
        values.append(residue)
    return tuple(values)


_CRC_TABLE = _crc_table()


def crc24q(data: bytes | bytearray | memoryview) -> int:
    """CRC-24Q (initial value zero, no reflection, no final XOR)."""
    crc = 0
    for v in data:
        crc = ((crc << 8) & 0xFFFFFF) ^ _CRC_TABLE[(crc >> 16) ^ v]
    return crc


@dataclass(frozen=True, slots=True)
class RtcmFrame:
    """One verified RTCM 3 transport frame, with its source byte offset."""

    raw: bytes
    offset: int

    @property
    def payload(self) -> bytes:
        """Return the payload bytes without transport header and CRC."""
        return self.raw[3:-3]

    @property
    def message_type(self) -> int:
        """Return the unsigned 12-bit RTCM message number."""
        return (self.raw[3] << 4) | (self.raw[4] >> 4)


@dataclass(frozen=True, slots=True)
class FrameIssue:
    """An invalid transport candidate, described by its starting byte offset and reason."""

    offset: int
    reason: str


class RtcmFramer:
    """Consume arbitrary chunks; preserve partial messages across feeds.

    With strict=False, recover at the next candidate preamble after an invalid
    frame and keep at most max_issues diagnostic records. Issue count is not
    capped. Bytes between frame candidates are counted separately.
    """

    def __init__(self, *, strict: bool = True, max_issues: int = 100):
        """Start a framer with a strictness policy and a bounded diagnostic list."""
        if max_issues < 0:
            raise ValueError("max_issues must be nonnegative")
        self.strict = strict
        self.max_issues = max_issues
        self.issue_count = 0
        self.issues: list[FrameIssue] = []
        self.skipped_bytes = 0
        self._buffer = bytearray()
        self._offset = 0
        self._finished = False

    def _issue(self, offset: int, reason: str) -> None:
        self.issue_count += 1
        if len(self.issues) < self.max_issues:
            self.issues.append(FrameIssue(offset, reason))
        if self.strict:
            raise ParseError(f"RTCM3 byte {offset}: {reason}")

    def _drain(self, eof: bool) -> list[RtcmFrame]:
        frames = []
        buf, i = self._buffer, 0
        while i < len(buf):
            idx = buf.find(0xD3, i)
            if idx < 0:
                self.skipped_bytes += len(buf) - i
                i = len(buf)
                break
            self.skipped_bytes += idx - i
            i = idx
            at = self._offset + i
            if len(buf) - i < 3:
                if not eof:
                    break
                self._issue(at, "truncated transport header")
                i += 1
                continue
            if buf[i + 1] & 0xFC:
                self._issue(at, "nonzero reserved header bits")
                i += 1
                continue
            size = ((buf[i + 1] & 3) << 8) | buf[i + 2]
            if size < 2:
                self._issue(at, "payload too short for a message identifier")
                i += 1
                continue
            stop = i + 6 + size
            if stop > len(buf):
                if not eof:
                    break
                self._issue(at, "truncated transport frame")
                i += 1
                continue
            raw = bytes(buf[i:stop])
            if crc24q(raw) != 0:
                self._issue(at, "CRC-24Q mismatch")
                i += 1
                continue
            frames.append(RtcmFrame(raw, at))
            i = stop
        if i:
            del buf[:i]
            self._offset += i
        return frames

    def feed(self, chunk: bytes | bytearray | memoryview) -> list[RtcmFrame]:
        """Consume a chunk and return any complete, CRC-verified RTCM frames."""
        if self._finished:
            raise ValueError("RTCM3 framer has already been finalized")
        self._buffer.extend(chunk)
        return self._drain(False)

    def finish(self) -> list[RtcmFrame]:
        """Finalize input and apply the truncation policy to pending candidates."""
        if self._finished:
            return []
        self._finished = True
        return self._drain(True)


def encode_frame(payload: bytes) -> bytes:
    """Frame a pre-encoded RTCM3 payload; does not serialize decoded messages."""
    if not 2 <= len(payload) <= 1023:
        raise ValueError("RTCM3 message payload must be 2 to 1023 bytes")
    block = b"\xd3" + len(payload).to_bytes(2, "big") + payload
    return block + crc24q(block).to_bytes(3, "big")
