"""RINEX entry point for synchronous GPS L1 code double-difference positioning."""

from dataclasses import dataclass
from math import isfinite, radians, sin

from pygnss import gnssio
from pygnss.frontend.gps import C, GpsLnav, gps_seconds
from pygnss.gnssio.formats.rinex import RinexData

from .engine import CodeLink, CodeSolution, Ecef, elevation_deg, solve_code_epoch


@dataclass(frozen=True, slots=True)
class CodeConfig:
    """GPS L1 defaults: exact epoch matching, 10 degree mask, and 1 m zenith code sigma."""

    min_elevation_deg: float = 10.0
    zenith_sigma_m: float = 1.0

    def __post_init__(self):
        """Validate the elevation mask and zenith sigma."""
        if not isfinite(self.min_elevation_deg) or not 0.0 < self.min_elevation_deg < 90.0:
            raise ValueError("minimum elevation must be between 0 and 90 degrees")
        if not isfinite(self.zenith_sigma_m) or self.zenith_sigma_m <= 0.0:
            raise ValueError("zenith sigma must be positive and finite")


def _load(source, kind):
    parsed = gnssio.read(source, format="rinex")
    if not isinstance(parsed, RinexData) or parsed.header.file_type != kind:
        raise ValueError(f"expected RINEX {kind} file")
    return parsed


def _epochs(obs):
    previous = None
    for row in obs:
        if row.epoch is None or row.flag not in (0, 1):
            if any(rec.label == "SYS / SCALE FACTOR" for rec in row.event_records):
                raise ValueError("RINEX observation scale-factor updates are not supported")
            continue
        instant = gps_seconds(row.epoch)
        if previous is not None and instant <= previous:
            raise ValueError("RINEX observation epochs must be strictly increasing")
        previous = instant
        yield instant, row


def _codes(epoch, signal):
    out = {}
    for row in epoch.satellites:
        if not row.satellite.startswith("G"):
            continue
        for obs in row.signals:
            if (
                obs.code == signal
                and obs.value is not None
                and isfinite(obs.value)
                and 1e6 < obs.value < 1e8
            ):
                out[row.satellite] = obs.value
    return out


def run_rinex(
    rover_obs,
    base_obs,
    nav,
    *,
    base_ecef: Ecef,
    initial_ecef: Ecef | None = None,
    config: CodeConfig = CodeConfig(),
) -> tuple[CodeSolution, ...]:
    """Solve matched GPST epochs from GPS C1 (v2) or C1C (v3/v4) codes.

    Supply base antenna-reference ECEF in meters. The optional initial
    rover XYZ defaults to base XYZ. Pair epochs at t_r = t_b; unpaired
    epochs are omitted. Among healthy LNAV records satisfying
    |t_r - Toe_abs| <= fit_half_s, choose the closest Toe_abs, breaking
    ties with the newest Toc. Correct each station's code independently:

        P_corr = P_raw + c * dt_sv,L1
        var_sd = sigma_zenith**2 * (sin(el_r)**(-2) + sin(el_b)**(-2))

    Code and sigma are in meters, dt_sv,L1 in seconds, and the sine uses
    elevation in radians. Apply the degree elevation mask at both
    stations. Pass P_corr and var_sd (m^2) to the code double-difference
    solver. No interpolation, smoothing, carrier phase or AR is used;
    differential atmosphere and antenna corrections are not estimated.
    """
    rover = _load(rover_obs, "O")
    base = _load(base_obs, "O")
    signals = []
    for f in (rover, base):
        if any(rec.label == "SYS / SCALE FACTOR" for rec in f.header.records):
            raise ValueError("RINEX observation scale-factor headers are not supported")
        signals.append("C1" if f.version.startswith("2.") else "C1C")
        gps_types = f.header.observation_types.get("G", f.header.observation_types.get("*", ()))
        if signals[-1] not in gps_types:
            raise ValueError(f"GPS L1 C/A observation {signals[-1]} is not declared")
    eph = {}
    for record in _load(nav, "N").navigation:
        try:
            lnav = GpsLnav.from_rinex(record)
        except ValueError:
            continue
        eph.setdefault(lnav.satellite, []).append(lnav)
    if not eph:
        raise ValueError("no usable healthy GPS LNAV ephemerides")
    position = base_ecef if initial_ecef is None else initial_ecef
    bases = iter(_epochs(base.observations))
    bnext = next(bases, None)
    out = []
    for instant, r in _epochs(rover.observations):
        while bnext is not None and bnext[0] < instant:
            bnext = next(bases, None)
        if bnext is None:
            break
        if bnext[0] != instant:
            continue
        r_codes, b_codes = _codes(r, signals[0]), _codes(bnext[1], signals[1])
        links = []
        for sat in sorted(r_codes.keys() & b_codes.keys() & eph.keys()):
            candidates = [x for x in eph[sat] if abs(instant - x.toe_s) <= x.fit_half_s]
            if not candidates:
                continue
            chosen = min(candidates, key=lambda x: (abs(instant - x.toe_s), -x.toc_s))
            r_state = chosen.at_code_transmit(instant, r_codes[sat])
            b_state = chosen.at_code_transmit(instant, b_codes[sat])
            r_el = elevation_deg(position, r_state.ecef_m)
            b_el = elevation_deg(base_ecef, b_state.ecef_m)
            if min(r_el, b_el) < config.min_elevation_deg:
                continue
            var = config.zenith_sigma_m**2 * (
                1.0 / sin(radians(r_el)) ** 2 + 1.0 / sin(radians(b_el)) ** 2
            )
            links.append(
                CodeLink(
                    sat,
                    r_state.ecef_m,
                    b_state.ecef_m,
                    r_codes[sat] + C * r_state.clock_s,
                    b_codes[sat] + C * b_state.clock_s,
                    var,
                )
            )
        out.append(solve_code_epoch(r.epoch, links, base_ecef=base_ecef, initial_ecef=position))
    return tuple(out)
