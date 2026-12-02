"""Native GSDC CSV signatures and field conversions."""

import math
import re
from decimal import Decimal
from typing import Literal

Kind = Literal[
    "device_gnss", "device_imu", "derived", "ground_truth", "baseline", "submission", "android_log"
]
Value = int | float | str | bool | None

INTS = frozenset(
    [
        "utcTimeMillis",
        "UnixTimeMillis",
        "millisSinceGpsEpoch",
        "TimeNanos",
        "LeapSecond",
        "FullBiasNanos",
        "HardwareClockDiscontinuityCount",
        "Svid",
        "svid",
        "State",
        "ReceivedSvTimeNanos",
        "ReceivedSvTimeUncertaintyNanos",
        "AccumulatedDeltaRangeState",
        "CarrierCycles",
        "MultipathIndicator",
        "ConstellationType",
        "constellationType",
        "ChipsetElapsedRealtimeNanos",
        "elapsedRealtimeNanos",
        "ArrivalTimeNanosSinceGpsEpoch",
        "ReceivedSvTimeNanosSinceGpsEpoch",
        "receivedSvTimeInGpsNanos",
        "SignalCount",
        "SignalIndex",
    ]
)

FLOATS = frozenset(
    [
        "TimeUncertaintyNanos",
        "BiasNanos",
        "BiasUncertaintyNanos",
        "DriftNanosPerSecond",
        "DriftUncertaintyNanosPerSecond",
        "TimeOffsetNanos",
        "Cn0DbHz",
        "PseudorangeRateMetersPerSecond",
        "PseudorangeRateUncertaintyMetersPerSecond",
        "AccumulatedDeltaRangeMeters",
        "AccumulatedDeltaRangeUncertaintyMeters",
        "CarrierFrequencyHz",
        "CarrierPhase",
        "CarrierPhaseUncertainty",
        "SnrInDb",
        "AgcDb",
        "BasebandCn0DbHz",
        "FullInterSignalBiasNanos",
        "FullInterSignalBiasUncertaintyNanos",
        "SatelliteInterSignalBiasNanos",
        "SatelliteInterSignalBiasUncertaintyNanos",
        "RawPseudorangeMeters",
        "RawPseudorangeUncertaintyMeters",
        "SvElevationDegrees",
        "SvAzimuthDegrees",
        "SvClockBiasMeters",
        "SvClockDriftMetersPerSecond",
        "IsrbMeters",
        "IonosphericDelayMeters",
        "TroposphericDelayMeters",
        "rawPrM",
        "rawPrUncM",
        "isrbM",
        "ionoDelayM",
        "tropoDelayM",
        "satClkBiasM",
        "satClkDriftMps",
        "LatitudeDegrees",
        "LongitudeDegrees",
        "AltitudeMeters",
        "SpeedMps",
        "AccuracyMeters",
        "BearingDegrees",
        "SpeedAccuracyMps",
        "BearingAccuracyDegrees",
        "VerticalAccuracyMeters",
        "AzimuthDegrees",
        "ElevationDegrees",
        "latDeg",
        "lngDeg",
        "heightAboveWgs84EllipsoidM",
        "timeSinceFirstFixSeconds",
        "hDop",
        "vDop",
        "speedMps",
        "courseDegree",
        "yawDeg",
        "rollDeg",
        "pitchDeg",
    ]
) | frozenset(
    field
    for x in "XYZ"
    for field in (
        f"SvPosition{x}EcefMeters",
        f"SvVelocity{x}EcefMetersPerSecond",
        f"WlsPosition{x}EcefMeters",
        f"{x.lower()}SatPosM",
        f"{x.lower()}SatVelMps",
        f"Measurement{x}",
        f"Bias{x}",
        f"Accel{x}Mps2",
        f"UncalAccel{x}Mps2",
        f"Bias{x}Mps2",
        f"Gyro{x}RadPerSec",
        f"UncalGyro{x}RadPerSec",
        f"Drift{x}RadPerSec",
        f"Mag{x}MicroT",
        f"UncalMag{x}MicroT",
        f"Bias{x}MicroT",
    )
)
BOOLS = frozenset({"UsedInFix", "HasAlmanacData", "HasEphemerisData", "HasCarrierFrequencyHz"})
_INTEGER = re.compile(r"[+-]?[0-9]+")
_SCIENTIFIC_NANOSECONDS = frozenset(
    {"ArrivalTimeNanosSinceGpsEpoch", "ReceivedSvTimeNanosSinceGpsEpoch"}
)
_EXPONENT = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?[Ee][+-]?[0-9]{1,3}")
_OLD_POSITION = frozenset({"millisSinceGpsEpoch", "latDeg", "lngDeg"})
_POSITION = frozenset({"UnixTimeMillis", "LatitudeDegrees", "LongitudeDegrees"})
_SCHEMAS: dict[Kind, tuple[frozenset[str], ...]] = {
    "device_gnss": (frozenset({"MessageType", "utcTimeMillis", "Svid", "SignalType"}),),
    "device_imu": (
        frozenset({"MessageType", "utcTimeMillis", "MeasurementX", "MeasurementY", "MeasurementZ"}),
    ),
    "derived": (frozenset({"millisSinceGpsEpoch", "svid", "signalType", "rawPrM"}),),
    "ground_truth": (
        _OLD_POSITION | {"collectionName", "phoneName", "heightAboveWgs84EllipsoidM"},
        _POSITION | {"MessageType", "AltitudeMeters"},
    ),
    "baseline": (_OLD_POSITION | {"collectionName", "phoneName", "phone"},),
    "submission": (_OLD_POSITION | {"phone"}, _POSITION | {"tripId"}),
}


def csv_kind(columns: tuple[str, ...]) -> Kind | None:
    """Recognize a known table, preferring the fuller legacy baseline signature."""
    present = frozenset(columns)
    if _SCHEMAS["baseline"][0] <= present:
        return "baseline"
    matches = [
        kind
        for kind, signatures in _SCHEMAS.items()
        if any(required <= present for required in signatures)
    ]
    return matches[0] if len(matches) == 1 else None


def parse_value(column: str, text: str) -> Value:
    """Decode known native scalars without passing nanosecond clocks through float."""
    token = text.strip()
    if not token:
        return None
    if column in INTS or column in FLOATS:
        if token.casefold() == "nan":
            return None
        if column in INTS:
            if _INTEGER.fullmatch(token):
                return int(token)
            # Some 2022 files encode these clocks with a decimal exponent.
            if column in _SCIENTIFIC_NANOSECONDS and _EXPONENT.fullmatch(token):
                exact = Decimal(token)
                if exact.adjusted() <= 18 and exact == exact.to_integral_value():
                    return int(exact)
            raise ValueError("expected integer")
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("expected finite number")
        return value
    if column in BOOLS:
        if token.casefold() in {"true", "1"}:
            return True
        if token.casefold() in {"false", "0"}:
            return False
        raise ValueError("expected boolean")
    return text
