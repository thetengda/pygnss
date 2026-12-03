"""RINEX entry point for synchronous GPS L1 code double-difference positioning."""

from dataclasses import dataclass, replace
from decimal import Decimal
from math import isfinite, radians, sin
from warnings import warn

from pygnss import gnssio
from pygnss.frontend.gps import GPS_L1_WAVELENGTH_M, C, GpsLnav, gps_seconds
from pygnss.gnssio import Epoch
from pygnss.gnssio.formats.rinex import RinexData

from ._float_filter import FloatSolution, PhaseLink
from .code_quality import CodeQualityConfig
from .cycle_slip import DopplerSlipConfig, _ReceiverPhase
from .dynamic_float import DEFAULT_DYNAMICS, DynamicConfig, DynamicFloat, DynamicFloatSolution
from .engine import CodeLink, CodeSolution, Ecef, elevation_deg, solve_code_epoch
from .static_fixed import DEFAULT_FIX, FixConfig, StaticFixed, StaticFixSolution
from .static_float import StaticFloat

_CLOCK_TAG_QUANTIZATION_S = Decimal("0.0000001")


@dataclass(frozen=True, slots=True)
class CodeConfig:
    """GPS L1 defaults: 10 degree elevation mask and 1 m zenith code sigma."""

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


def _correct_receiver_clock(row, instant, offset):
    """Normalize GPST, GPS L1 code and phase from one raw receiver epoch.

    Per RINEX 3.04 Table 1, t=t_raw-dt (exact Decimal GPST s),
    P=P_raw-c*dt (m), L=L_raw-(c/lambda_L1)*dt (cycles).
    Apply only for an unapplied, nonzero reported offset. D1C (Hz) and
    missing values/LLI are unchanged. This builds a private RTK view;
    the RINEX source records are not mutated.
    """
    instant -= offset
    week, tow = divmod(instant, 604800)
    epoch = Epoch.from_week_tow(int(week), tow)
    code_m = float(offset) * C
    phase_cycles = float(offset) * (C / GPS_L1_WAVELENGTH_M)
    corrections = {"C1": code_m, "C1C": code_m, "L1C": phase_cycles}
    satellites = tuple(
        replace(
            sat,
            signals=tuple(
                replace(obs, value=obs.value - corrections[obs.code])
                if obs.code in corrections and not obs.is_missing
                else obs
                for obs in sat.signals
            ),
        )
        if sat.satellite.startswith("G")
        else sat
        for sat in row.satellites
    )
    return instant, replace(row, epoch=epoch, satellites=satellites)


def _epochs(obs, *, track_phase=False, station):
    """Yield strictly increasing corrected GPST observations; report explicit slips."""
    previous = None
    clock_applied = obs.header.clock_offsets_applied
    warned = False
    for row in obs.observations:
        if row.epoch is None or row.flag not in (0, 1):
            for rec in row.event_records:
                if rec.label == "SYS / SCALE FACTOR":
                    raise ValueError("RINEX observation scale-factor updates are not supported")
                if rec.label == "RCV CLOCK OFFS APPL":
                    clock_applied = int(rec.value)
            if track_phase and row.is_cycle_slip_record and not warned:
                affected = tuple(
                    sat.satellite
                    for sat in row.satellites
                    if sat.satellite.startswith("G")
                    and any(
                        signal.code == "L1C" and not signal.is_missing for signal in sat.signals
                    )
                )
                if affected:
                    warn(
                        f"{station} RINEX flag 6 reports GPS L1C slip counts for "
                        f"{', '.join(affected)} at {row.epoch}; counts may already be repaired "
                        "and are not applied to phase or used alone to restart arcs",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                    warned = True
            continue
        if clock_applied not in (None, 0, 1):
            raise ValueError("RINEX RCV CLOCK OFFS APPL must be 0 or 1")
        instant = gps_seconds(row.epoch)
        corrected = clock_applied != 1 and bool(row.receiver_clock_offset_s)
        if corrected:
            instant, row = _correct_receiver_clock(row, instant, row.receiver_clock_offset_s)
        if previous is not None and instant <= previous:
            raise ValueError("corrected RINEX observation epochs must be strictly increasing")
        previous = instant
        yield instant, row, corrected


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
    rover XYZ defaults to base XYZ. Pair epochs at t_r = t_b (within
    1e-7 s if a receiver clock correction was applied). Unpaired epochs
    are omitted. Among LNAV records satisfying
    |t_r - Toe_abs| <= fit_half_s, choose the closest Toe_abs, breaking
    ties with the newest Toc. Omit the satellite if the selected record
    reports nonzero health. Correct each station's code independently:

        P_corr = P_raw + c * dt_sv,L1
        var_sd = sigma_zenith**2 * (sin(el_r)**(-2) + sin(el_b)**(-2))

    Code and sigma are in meters, dt_sv,L1 in seconds, and the sine uses
    elevation in radians. Apply the degree elevation mask at both
    stations. Pass P_corr and var_sd (m^2) to the code double-difference
    solver. No interpolation, smoothing, carrier phase or AR is used;
    differential atmosphere and antenna corrections are not estimated.
    """
    position = base_ecef if initial_ecef is None else initial_ecef
    return tuple(
        solve_code_epoch(
            r.epoch, (o.code for o in links), base_ecef=base_ecef, initial_ecef=position
        )
        for r, links, _ in _epoch_links(rover_obs, base_obs, nav, base_ecef, position, config)
    )


def run_static_float(
    rover_obs,
    base_obs,
    nav,
    *,
    base_ecef: Ecef,
    initial_ecef: Ecef | None = None,
    config: CodeConfig = CodeConfig(),
    phase_zenith_sigma_m: float = 0.005,
    max_gap_s: float = 45.0,
    slip_threshold_m: float = 0.12,
) -> tuple[FloatSolution, ...]:
    """Solve a static short baseline forward from synchronized GPS C1C/L1C.

    No integer constraint is applied. Coordinates are constant states; rows
    report the estimate available after each epoch, not a smoothed trajectory.
    Missing phase, half-cycle ambiguity and loss of lock are handled per link;
    phase and code measurement variances are independent model inputs.
    Use RINEX 3/4 and supply base antenna-reference ECEF in meters.
    """
    solver = StaticFloat(base_ecef, max_gap_s=max_gap_s, slip_threshold_m=slip_threshold_m)
    return _run_relative(
        solver, rover_obs, base_obs, nav, initial_ecef, config, phase_zenith_sigma_m
    )


def run_dynamic_float(
    rover_obs,
    base_obs,
    nav,
    *,
    base_ecef: Ecef,
    initial_ecef: Ecef | None = None,
    config: CodeConfig = CodeConfig(),
    phase_zenith_sigma_m: float = 0.005,
    max_gap_s: float = 45.0,
    dynamics: DynamicConfig = DEFAULT_DYNAMICS,
    doppler_slip: DopplerSlipConfig | None = None,
    code_quality: CodeQualityConfig | None = None,
) -> tuple[DynamicFloatSolution, ...]:
    """Track a moving rover from synchronized GPS C1C/L1C RINEX 3/4.

    Supply fixed base ECEF meters; the optional initial rover coordinate
    is only a geometry hint, not a truth constraint. The forward filter
    uses near-constant ECEF velocity with white acceleration. Optional D1C
    is used only to detect slips, not to update velocity. Pass a
    DopplerSlipConfig to enable this check; by default use LLI and gaps.
    No AR or smoothing. Returns matched epochs, with separate labels for
    phase updates, code updates and prediction only. Pass a
    CodeQualityConfig to validate WLS seeds, screen tracked code updates,
    and withhold coordinates when the code anchor expires.
    """
    solver = DynamicFloat(
        base_ecef, dynamics=dynamics, max_gap_s=max_gap_s, code_quality=code_quality
    )
    return _run_relative(
        solver,
        rover_obs,
        base_obs,
        nav,
        initial_ecef,
        config,
        phase_zenith_sigma_m,
        follow_rover=True,
        doppler_slip=doppler_slip,
    )


def run_static_fixed(
    rover_obs,
    base_obs,
    nav,
    *,
    base_ecef: Ecef,
    initial_ecef: Ecef | None = None,
    config: CodeConfig = CodeConfig(),
    phase_zenith_sigma_m: float = 0.005,
    max_gap_s: float = 45.0,
    slip_threshold_m: float = 0.12,
    fix: FixConfig = DEFAULT_FIX,
) -> tuple[StaticFixSolution, ...]:
    """Solve a short static GPS L1 baseline with optional per-epoch integer output.

    Inputs and arc handling match run_static_float. The reported solution
    falls back to the current unmodified float result when validation fails.
    A separate float_solution is always available for matched comparisons.
    Full fixing is the default; FixConfig(partial=True) can fix a subset.
    No fix-and-hold or inter-epoch integer constraints are applied.
    """
    solver = StaticFixed(base_ecef, fix=fix, max_gap_s=max_gap_s, slip_threshold_m=slip_threshold_m)
    return _run_relative(
        solver, rover_obs, base_obs, nav, initial_ecef, config, phase_zenith_sigma_m
    )


def _run_relative(
    solver,
    rover_obs,
    base_obs,
    nav,
    initial_ecef,
    config,
    phase_zenith_sigma_m,
    *,
    follow_rover=False,
    doppler_slip=None,
):
    if not isfinite(phase_zenith_sigma_m) or phase_zenith_sigma_m <= 0:
        raise ValueError("phase zenith sigma must be finite and positive")
    base_ecef = solver.base
    position = base_ecef if initial_ecef is None else initial_ecef
    hint = position
    results = []

    def current_hint():
        return hint

    for r, links, reset in _epoch_links(
        rover_obs,
        base_obs,
        nav,
        base_ecef,
        position,
        config,
        phase_sigma=phase_zenith_sigma_m,
        rover_hint=current_hint if follow_rover else None,
        phase_tracking=(doppler_slip, solver.max_gap) if follow_rover else None,
    ):
        result = solver.step(r.epoch, links, initial_ecef=hint, reset=reset)
        results.append(result)
        if follow_rover and result.ecef_m is not None and result.status != "prediction":
            hint = result.ecef_m
    return tuple(results)


def _phases(epoch):
    """Return valid GPS L1C phase in cycles, rejecting bit 1 (half-cycle ambiguity)."""
    return {
        s.satellite: o.value
        for s in epoch.satellites
        if s.satellite.startswith("G")
        for o in s.signals
        if o.code == "L1C" and not o.is_missing and isfinite(o.value) and not (o.lli or 0) & 2
    }


def _lli(epoch):
    """Return GPS satellites with L1C loss-of-lock or half-cycle flags."""
    return {
        sat.satellite
        for sat in epoch.satellites
        if sat.satellite.startswith("G")
        for obs in sat.signals
        if obs.code == "L1C" and (obs.lli or 0) & 0b11
    }


def _dopplers(epoch):
    """Return available GPS D1C frequency shifts in Hz; measured zero is valid."""
    return {
        sat.satellite: obs.value
        for sat in epoch.satellites
        if sat.satellite.startswith("G")
        for obs in sat.signals
        if obs.code == "D1C" and obs.value is not None and isfinite(obs.value)
    }


def _paired_epochs(rover, base, *, track_phase, phase_tracking):
    """Join GPST tags and forward phase events across unmatched observations.

    Require exact equality except after a reported clock correction, when
    |t_rover - t_base| <= 1e-7 s accounts for epoch-tag quantization.
    Keep the actual corrected time of each station for its satellite state.
    """
    rovers = _epochs(rover, track_phase=track_phase, station="rover")
    bases = _epochs(base, track_phase=track_phase, station="base")
    r_item, b_item = next(rovers, None), next(bases, None)
    trackers = [_ReceiverPhase(*phase_tracking) for _ in range(2)] if phase_tracking else ()
    reset = False
    broken = {}
    priority = {"gap": 0, "phase_gap": 1, "doppler_slip": 2, "lli": 3}
    while r_item is not None and b_item is not None:
        rt, r, r_corrected = r_item
        bt, b, b_corrected = b_item
        paired = rt == bt or (
            (r_corrected or b_corrected) and abs(rt - bt) <= _CLOCK_TAG_QUANTIZATION_S
        )
        consistent = [set(), set()]
        if track_phase:
            for side, (row, time, consumed) in enumerate(
                ((r, rt, paired or rt < bt), (b, bt, paired or bt < rt))
            ):
                if not consumed:
                    continue
                reset |= row.flag == 1
                lli = _lli(row)
                if trackers:
                    events, consistent[side] = trackers[side].step(
                        time,
                        _phases(row),
                        _dopplers(row) if phase_tracking[0] is not None else {},
                        lli,
                        reset=row.flag == 1,
                    )
                else:
                    events = dict.fromkeys(lli, "lli")
                for sat, kind in events.items():
                    if sat not in broken or priority[kind] > priority[broken[sat]]:
                        broken[sat] = kind
        if paired:
            yield rt, bt, r, b, reset, broken, (consistent[0] & consistent[1]) - broken.keys()
            reset = False
            broken = {}
        if paired or rt < bt:
            r_item = next(rovers, None)
        if paired or bt < rt:
            b_item = next(bases, None)


def _epoch_links(
    rover_obs,
    base_obs,
    nav,
    base_ecef,
    position,
    config,
    *,
    phase_sigma=None,
    rover_hint=None,
    phase_tracking=None,
):
    """Yield common GPS links with corrected code and optional corrected SD phase.

    Code P_corr = P + c*dt_sv,L1. Phase SD in meters is
    L_SD = (c/f_L1)*(L_r-L_b) + c*(dt_sv,r-dt_sv,b), with L_r,L_b
    in cycles. The TGD subtracted in the L1 code clock cancels between
    receivers because both use the same ephemeris. For each type,
    var_SD = sigma0^2*(1/sin(el_r)^2 + 1/sin(el_b)^2), in m^2.
    Compute rover elevation at the supplied ECEF hint (m), which may be
    the last measurement-updated position for a moving rover.
    """
    rover = _load(rover_obs, "O")
    base = _load(base_obs, "O")
    signals = []
    for f in (rover, base):
        if any(rec.label == "SYS / SCALE FACTOR" for rec in f.header.records):
            raise ValueError("RINEX observation scale-factor headers are not supported")
        signals.append("C1" if f.version.startswith("2.") else "C1C")
        gps_types = f.header.observation_types.get("G", f.header.observation_types.get("*", ()))
        if phase_sigma is not None and (signals[-1] != "C1C" or "L1C" not in gps_types):
            raise ValueError("phase positioning requires GPS C1C/L1C RINEX 3/4 observations")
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
        raise ValueError("no usable GPS LNAV ephemerides")
    for instant, base_instant, r, b, reset, broken, consistent in _paired_epochs(
        rover,
        base,
        track_phase=phase_sigma is not None,
        phase_tracking=phase_tracking,
    ):
        r_codes, b_codes = _codes(r, signals[0]), _codes(b, signals[1])
        r_phase, b_phase = (_phases(r), _phases(b)) if phase_sigma is not None else ({}, {})
        links = []
        nominal_rover = position if rover_hint is None else rover_hint()
        for sat in sorted(r_codes.keys() & b_codes.keys() & eph.keys()):
            candidates = [x for x in eph[sat] if abs(instant - x.toe_s) <= x.fit_half_s]
            if not candidates:
                continue
            chosen = min(candidates, key=lambda x: (abs(instant - x.toe_s), -x.toc_s))
            if chosen.sv_health != 0:
                continue
            r_state = chosen.at_code_transmit(instant, r_codes[sat])
            b_state = chosen.at_code_transmit(base_instant, b_codes[sat])
            r_el = elevation_deg(nominal_rover, r_state.ecef_m)
            b_el = elevation_deg(base_ecef, b_state.ecef_m)
            if min(r_el, b_el) < config.min_elevation_deg:
                continue
            elev_weight = 1.0 / sin(radians(r_el)) ** 2 + 1.0 / sin(radians(b_el)) ** 2
            code = CodeLink(
                sat,
                r_state.ecef_m,
                b_state.ecef_m,
                r_codes[sat] + C * r_state.clock_s,
                b_codes[sat] + C * b_state.clock_s,
                config.zenith_sigma_m**2 * elev_weight,
            )
            if sat in r_phase and sat in b_phase:
                lr, lb = r_phase[sat], b_phase[sat]
                phase = GPS_L1_WAVELENGTH_M * (lr - lb) + C * (r_state.clock_s - b_state.clock_s)
                links.append(
                    PhaseLink(
                        code,
                        phase,
                        phase_sigma**2 * elev_weight,
                        arc_break=broken.get(sat),
                        doppler_consistent=sat in consistent,
                    )
                )
            else:
                links.append(PhaseLink(code))
        yield r, links, reset
