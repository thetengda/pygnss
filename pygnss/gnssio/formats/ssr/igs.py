"""IGS SSR v1.00 (5 October 2020), tables 5, 7 through 27."""

from dataclasses import dataclass
from typing import BinaryIO

from ...core.base import BinaryReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ..rtcm.bits import BitReader

_UPDATE_SECONDS = (1, 2, 5, 10, 15, 30, 60, 120, 240, 300, 600, 900, 1800, 3600, 7200, 10800)
_SYSTEMS = {20: "GPS", 40: "GLONASS", 60: "Galileo", 80: "QZSS", 100: "BeiDou", 120: "SBAS"}
_KINDS = {
    1: "orbit",
    2: "clock",
    3: "orbit_clock",
    4: "high_rate_clock",
    5: "code_bias",
    6: "phase_bias",
    7: "ura",
}
SUPPORTED_SUBTYPES = frozenset(start + kind for start in _SYSTEMS for kind in _KINDS) | {201}

# IDF001 is subtype-specific. These version-3 layouts are verified on a CNES capture.
_CNES_V3_SUBTYPES = frozenset({23, 25, 43, 45, 63, 65, 103, 201})


@dataclass(frozen=True, slots=True)
class IgsSsrHeader:
    """IGS SSR subtype metadata; epoch seconds are not anchored to a particular week."""

    version_indicator: int
    subtype: int
    constellation: str | None
    kind: str
    epoch_sow: int
    # SOW scale is encoded by the constellation. Never infer a week or UTC.
    update_interval_indicator: int
    more_messages: bool
    iod_ssr: int
    provider_id: int
    solution_id: int
    regional_crs: bool | None = None
    dispersive_consistency: bool | None = None
    mw_consistency: bool | None = None

    @property
    def update_interval_s(self) -> int:
        """Convert the protocol interval indicator to seconds."""
        return _UPDATE_SECONDS[self.update_interval_indicator]

    @property
    def orbit_clock_reference_sow(self) -> float | None:
        """Return the orbit or clock reference time in seconds on the wire's time scale."""
        if self.kind not in {"orbit", "clock", "orbit_clock"}:
            return None
        return self.epoch_sow + (
            self.update_interval_s / 2 if self.update_interval_indicator else 0
        )

    @property
    def epoch_time_scale(self) -> str:
        # IDF003 is relative to GPS for all but these two systems.
        """Return the nominal time scale of the transmitted seconds-of-week."""
        return {"GLONASS": "UTC", "BeiDou": "BDT"}.get(self.constellation, "GPS")


@dataclass(frozen=True, slots=True)
class SsrBias:
    """Signal-specific code or phase bias in metres and optional ambiguity indicators."""

    signal_tracking_id: int
    value_m: float | None
    integer_indicator: bool | None = None
    wide_lane_indicator: int | None = None
    discontinuity_counter: int | None = None


@dataclass(frozen=True, slots=True)
class SsrSatellite:
    """Corrections for one satellite; orbit uses radial, along-track, and cross-track axes."""

    satellite_id: int
    prn: int | None
    ephemeris_iod: int | None = None
    orbit_rac_m: tuple[float | None, float | None, float | None] | None = None
    orbit_rate_rac_mps: tuple[float | None, float | None, float | None] | None = None
    clock_m_mps_mps2: tuple[float | None, float | None, float | None] | None = None
    high_rate_clock_m: float | None = None
    biases: tuple[SsrBias, ...] = ()
    yaw_semicircles: float | None = None
    yaw_rate_semicircles_s: float | None = None
    ura_indicator: int | None = None

    @property
    def ura_upper_bound_m(self) -> float | None:
        """Convert URA to an upper bound in metres when its indicator defines a bound."""
        indicator = self.ura_indicator
        if indicator in (None, 0, 63):
            return None
        return (3 ** (indicator >> 3) * (1 + (indicator & 7) / 4) - 1) / 1000


@dataclass(frozen=True, slots=True)
class SsrHarmonics:
    """One ionospheric layer with spherical-harmonic coefficients in TECU."""

    height_km: int
    degree: int
    order: int
    # (degree n, order m, coefficient TECU) in on-wire order.
    cosine: tuple[tuple[int, int, float | None], ...]
    sine: tuple[tuple[int, int, float | None], ...]


@dataclass(frozen=True, slots=True)
class IgsSsrMessage:
    """Decoded IGS SSR corrections and the original 4076 payload bytes."""

    header: IgsSsrHeader
    raw_payload: bytes
    satellites: tuple[SsrSatellite, ...] = ()
    layers: tuple[SsrHarmonics, ...] = ()
    vtec_quality_indicator: int | None = None

    @property
    def vtec_quality_tecu(self) -> float | None:
        """Return the VTEC quality indicator in TECU if it is known and unsaturated."""
        indicator = self.vtec_quality_indicator
        return None if indicator in (None, 0, 511) else indicator * 0.05


def _signed_scaled(bits: BitReader, width: int, scale: float) -> float | None:
    value = bits.signed(width)
    return None if value == -(1 << (width - 1)) else value * scale


def _prn(constellation: str, ident: int) -> int | None:
    if constellation == "QZSS":
        return 192 + ident if 1 <= ident <= 10 else None
    if constellation == "SBAS":
        return 119 + ident if 1 <= ident <= 39 else None
    if constellation == "Galileo":
        return ident if 1 <= ident <= 36 else None
    return ident or 64


def _satellite(bits: BitReader, kind: int, system: str) -> SsrSatellite:
    ident = bits.uint(6)
    fields = {}
    if kind in (1, 3):
        fields["ephemeris_iod"] = bits.uint(8)
        fields["orbit_rac_m"] = (
            _signed_scaled(bits, 22, 0.0001),
            _signed_scaled(bits, 20, 0.0004),
            _signed_scaled(bits, 20, 0.0004),
        )
        fields["orbit_rate_rac_mps"] = (
            _signed_scaled(bits, 21, 0.000001),
            _signed_scaled(bits, 19, 0.000004),
            _signed_scaled(bits, 19, 0.000004),
        )
    if kind in (2, 3):
        fields["clock_m_mps_mps2"] = (
            _signed_scaled(bits, 22, 0.0001),
            _signed_scaled(bits, 21, 0.000001),
            _signed_scaled(bits, 27, 0.00000002),
        )
    if kind == 4:
        fields["high_rate_clock_m"] = _signed_scaled(bits, 22, 0.0001)
    if kind in (5, 6):
        count = bits.uint(5)
        if kind == 6:
            fields["yaw_semicircles"] = bits.uint(9) / 256
            fields["yaw_rate_semicircles_s"] = _signed_scaled(bits, 8, 1 / 8192)
        biases = []
        for _ in range(count):
            signal = bits.uint(5)
            if kind == 5:
                biases.append(SsrBias(signal, _signed_scaled(bits, 14, 0.01)))
            else:
                integer, wide_lane, discontinuity = bool(bits.uint(1)), bits.uint(2), bits.uint(4)
                biases.append(
                    SsrBias(
                        signal, _signed_scaled(bits, 20, 0.0001), integer, wide_lane, discontinuity
                    )
                )
        fields["biases"] = tuple(biases)
    if kind == 7:
        fields["ura_indicator"] = bits.uint(6)
    return SsrSatellite(ident, _prn(system, ident), **fields)


def _layer(bits: BitReader) -> SsrHarmonics:
    height, degree, order = bits.uint(8) * 10, bits.uint(4) + 1, bits.uint(4) + 1
    if order > degree:
        raise ParseError(f"IGS SSR IM201 harmonic order {order} exceeds degree {degree}")
    c = tuple(
        (n, m, _signed_scaled(bits, 16, 0.005))
        for m in range(order + 1)
        for n in range(m, degree + 1)
    )
    s = tuple(
        (n, m, _signed_scaled(bits, 16, 0.005))
        for m in range(1, order + 1)
        for n in range(m, degree + 1)
    )
    return SsrHarmonics(height, degree, order, c, s)


def decode_igs_ssr(payload: bytes, *, experimental_v0: bool = True) -> IgsSsrMessage:
    """Decode IGS 4076 payload. Unknown versions/subtypes are not guessed.

    Version indicator zero denotes experimental, commonly encountered layouts.
    Disable experimental layouts with experimental_v0=False.
    Version 3 is accepted only for the subtypes checked against a real capture.
    """
    bits = BitReader(payload)
    if bits.uint(12) != 4076:
        raise ParseError("IGS SSR requires RTCM message 4076")
    version, subtype = bits.uint(3), bits.uint(8)
    known_layout = (
        version == 1
        or (version == 0 and experimental_v0)
        or (version == 3 and subtype in _CNES_V3_SUBTYPES)
    )
    if not known_layout:
        raise UnsupportedFormatError(f"Unsupported IGS SSR version indicator {version}")
    if subtype not in SUPPORTED_SUBTYPES:
        raise UnsupportedFormatError(f"Unsupported IGS SSR subtype IM{subtype:03d}")
    start, kind = divmod(subtype, 20)
    system = None if subtype == 201 else _SYSTEMS[start * 20]
    epoch, interval = bits.uint(20), bits.uint(4)
    if epoch >= 604800:
        raise ParseError(f"IGS SSR epoch SOW {epoch} is out of range")
    more, iod, provider, solution = bool(bits.uint(1)), bits.uint(4), bits.uint(16), bits.uint(4)
    regional = bool(bits.uint(1)) if subtype != 201 and kind in (1, 3) else None
    disp, mw = (
        (bool(bits.uint(1)), bool(bits.uint(1))) if subtype != 201 and kind == 6 else (None, None)
    )
    header = IgsSsrHeader(
        version,
        subtype,
        system,
        "vtec" if subtype == 201 else _KINDS[kind],
        epoch,
        interval,
        more,
        iod,
        provider,
        solution,
        regional,
        disp,
        mw,
    )
    if subtype == 201:
        quality = bits.uint(9)
        layers = tuple(_layer(bits) for _ in range(bits.uint(2) + 1))
        message = IgsSsrMessage(header, payload, layers=layers, vtec_quality_indicator=quality)
    else:
        satellites = tuple(_satellite(bits, kind, system) for _ in range(bits.uint(6)))
        message = IgsSsrMessage(header, payload, satellites=satellites)
    bits.terminal_padding()
    return message


@dataclass(frozen=True, slots=True)
class IgsSsrFile:
    """Decoded IGS corrections collected from a binary stream and its observed versions."""

    version: str
    header: dict[str, object]
    messages: tuple[IgsSsrMessage, ...]


class IgsSsrReader(BinaryReader):
    """Read IGS SSR from RTCM3-framed data, without treating standard RTCM SSR as IGS SSR."""

    @classmethod
    def iter_records(cls, stream: BinaryIO, *, strict: bool = True, experimental_v0: bool = True):
        """Yield 4076 messages without decoding other RTCM frame types."""
        from ..rtcm.reader import RtcmReader

        for frame in RtcmReader.iter_frames(stream, strict=strict):
            if frame.message_type == 4076:
                yield decode_igs_ssr(frame.payload, experimental_v0=experimental_v0)

    @classmethod
    def parse(cls, stream: BinaryIO, **options) -> IgsSsrFile:
        """Read a binary stream and materialize its IGS SSR messages."""
        messages = tuple(cls.iter_records(stream, **options))
        if not messages:
            raise ParseError("No IGS SSR (RTCM 4076) messages found")
        versions = tuple(sorted({message.header.version_indicator for message in messages}))
        return IgsSsrFile(
            "1.00" if versions == (1,) else "experimental" if versions == (0,) else "mixed",
            {"version_indicators": versions},
            messages,
        )
