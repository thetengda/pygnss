"""RTCM 3 transport and message definitions."""

from .framing import FrameIssue, RtcmFrame, RtcmFramer, crc24q, encode_frame
from .reader import Rtcm3Reader, RtcmFile, RtcmMessage, RtcmReader
from .station import StationPosition

__all__ = [
    "FrameIssue",
    "Rtcm3Reader",
    "RtcmFile",
    "RtcmFrame",
    "RtcmFramer",
    "RtcmMessage",
    "RtcmReader",
    "StationPosition",
    "crc24q",
    "encode_frame",
]

from .legacy import Rtcm2Dgps, Rtcm2File, Rtcm2Framer, Rtcm2Message, Rtcm2Reader

__all__ += ["Rtcm2Dgps", "Rtcm2File", "Rtcm2Framer", "Rtcm2Message", "Rtcm2Reader"]
