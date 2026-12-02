"""Native RTCM 3 station messages (1005 and 1006)."""

from dataclasses import dataclass

from .bits import BitReader


@dataclass(frozen=True, slots=True)
class StationPosition:
    """Reference station antenna coordinates and optional height in metres."""

    station_id: int
    itrf_realization_year_field: int
    gps: bool
    glonass: bool
    galileo: bool
    reference_station_indicator: bool
    xyz_m: tuple[float, float, float]
    single_receiver_oscillator: bool
    reserved_bit: int
    quarter_cycle_indicator: int
    antenna_height_m: float | None


def decode_station(payload: bytes, message_type: int) -> StationPosition:
    """Decode RTCM 1005/1006 ECEF station coordinates from an unframed message body."""
    bits = BitReader(payload)
    bits.uint(12)
    station_id, itrf = bits.uint(12), bits.uint(6)
    gps, glo, gal, ref = (bool(bits.uint(1)) for _ in range(4))
    x = bits.signed(38) * 0.0001
    oscillator, reserved = bool(bits.uint(1)), bits.uint(1)
    y = bits.signed(38) * 0.0001
    quarter_cycle = bits.uint(2)
    z = bits.signed(38) * 0.0001
    antenna = bits.uint(16) * 0.0001 if message_type == 1006 else None
    bits.terminal_padding()
    return StationPosition(
        station_id,
        itrf,
        gps,
        glo,
        gal,
        ref,
        (x, y, z),
        oscillator,
        reserved,
        quarter_cycle,
        antenna,
    )
