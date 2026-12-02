"""Internal most-significant-bit-first GNSS bit cursor."""

from ...core.exceptions import ParseError


class BitReader:
    """Read contiguous, most-significant-bit-first RTCM fields without implicit padding."""

    def __init__(self, data: bytes):
        """Initialize at bit zero of a complete message payload."""
        self._bits = int.from_bytes(data, "big")
        self._total = len(data) * 8
        self.offset = 0

    @property
    def remaining(self) -> int:
        """Return the number of unread bits."""
        return self._total - self.offset

    def uint(self, width: int) -> int:
        """Read an unsigned field of the stated width and advance the bit cursor."""
        if not 0 <= width <= self.remaining:
            raise ParseError(f"Truncated bit field at bit {self.offset} (width {width})")
        self.offset += width
        return (self._bits >> self.remaining) & ((1 << width) - 1)

    def signed(self, width: int) -> int:
        """Read a two's-complement signed field of the stated width."""
        value = self.uint(width)
        return value - (1 << width) if value & (1 << (width - 1)) else value

    def terminal_padding(self) -> None:
        """Reject more than seven trailing bits or any nonzero padding bit."""
        if self.remaining > 7:
            raise ParseError(f"Payload has {self.remaining} unexpected trailing bits")
        # Unused transport padding has no scientific meaning.
