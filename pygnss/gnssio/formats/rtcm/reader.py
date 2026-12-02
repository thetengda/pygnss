"""RTCM 3 transport reader with a separate optional message-body backend."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO

from ...core.base import BinaryReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from .framing import FrameIssue, RtcmFrame, RtcmFramer
from .station import decode_station

_RTCM_SSR = frozenset((*range(1057, 1069), *range(1240, 1271)))


@dataclass(frozen=True, slots=True)
class RtcmMessage:
    """A verified RTCM frame and its optional native or pyrtcm message body."""

    frame: RtcmFrame
    protocol: str
    decoded: Any = None
    decoder: str | None = None
    decode_issue: str | None = None

    @property
    def message_type(self) -> int:
        """Return the unsigned 12-bit wire identifier."""
        return self.frame.message_type


@dataclass(frozen=True, slots=True)
class RtcmFile:
    """Messages and bounded transport diagnostics collected from one RTCM 3 stream."""

    version: str
    header: None
    records: tuple[RtcmMessage, ...]
    issues: tuple[FrameIssue, ...] = ()
    issue_count: int = 0
    skipped_bytes: int = 0


def _frames(stream: BinaryIO, framer: RtcmFramer, chunk_size: int) -> Iterator[RtcmFrame]:
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    while chunk := stream.read(chunk_size):
        yield from framer.feed(chunk)
    yield from framer.finish()


def _decode(frame: RtcmFrame, backend, strict: bool) -> RtcmMessage:
    number = frame.message_type
    protocol = "igs-ssr" if number == 4076 else ("rtcm-ssr" if number in _RTCM_SSR else "rtcm3")
    try:
        if number in (1005, 1006):
            return RtcmMessage(frame, protocol, decode_station(frame.payload, number), "native")
        if number == 4076:
            from ..ssr import decode_igs_ssr

            return RtcmMessage(frame, protocol, decode_igs_ssr(frame.payload), "native")
        if backend is not None:
            result = backend(frame.raw)
            if not getattr(result, "_unknown", False):
                return RtcmMessage(frame, protocol, result, "pyrtcm")
    except UnsupportedFormatError as exc:
        return RtcmMessage(frame, protocol, decode_issue=str(exc))
    except (ParseError, ValueError, IndexError, KeyError, OverflowError) as exc:
        if strict:
            raise ParseError(f"RTCM3 byte {frame.offset}, message {number}: {exc}") from exc
        return RtcmMessage(frame, protocol, decode_issue=str(exc))
    return RtcmMessage(frame, protocol)


def _backend(enabled: bool):
    if not enabled:
        return None
    try:
        from pyrtcm import RTCMReader
        from pyrtcm.exceptions import RTCMMessageError, RTCMParseError, RTCMTypeError
    except ImportError:
        return None

    def parse(raw):
        try:
            return RTCMReader.parse(raw, validate=0, labelmsm=1)
        except (RTCMMessageError, RTCMParseError, RTCMTypeError) as exc:
            raise ParseError(str(exc)) from exc

    return parse


class RtcmReader(BinaryReader):
    """Read RTCM 3 bytes; retains unimplemented message bodies without decoding."""

    @classmethod
    def iter_frames(cls, stream: BinaryIO, *, strict: bool = True, chunk_size: int = 65536):
        """Yield CRC-verified transport frames without interpreting message bodies."""
        yield from _frames(stream, RtcmFramer(strict=strict), chunk_size)

    @classmethod
    def iter_records(
        cls,
        stream: BinaryIO,
        *,
        strict: bool = True,
        chunk_size: int = 65536,
        use_pyrtcm: bool = True,
    ):
        """Read frames incrementally and decode known native or optional adapter bodies."""
        backend = _backend(use_pyrtcm)
        for frame in cls.iter_frames(stream, strict=strict, chunk_size=chunk_size):
            yield _decode(frame, backend, strict)

    @classmethod
    def parse(
        cls,
        stream: BinaryIO,
        *,
        strict: bool = True,
        chunk_size: int = 65536,
        use_pyrtcm: bool = True,
        max_issues: int = 100,
    ) -> RtcmFile:
        """Read an RTCM 3 stream and materialize records, skipped byte count, and issues."""
        framer = RtcmFramer(strict=strict, max_issues=max_issues)
        backend = _backend(use_pyrtcm)
        messages = tuple(_decode(f, backend, strict) for f in _frames(stream, framer, chunk_size))
        if not messages:
            raise ParseError("no valid RTCM3 frames found")
        return RtcmFile(
            "3", None, messages, tuple(framer.issues), framer.issue_count, framer.skipped_bytes
        )


Rtcm3Reader = RtcmReader
