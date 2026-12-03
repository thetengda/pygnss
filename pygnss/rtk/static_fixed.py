"""Output-only integer ambiguity resolution for the GPS L1 static estimator."""

from dataclasses import dataclass, replace
from math import inf, isfinite, sqrt

from pygnss.backend.integer import integer_least_squares
from pygnss.backend.kalman import _cholesky, _solve_spd
from pygnss.frontend.gps import GPS_L1_WAVELENGTH_M

from ._float_filter import FloatSolution
from .static_float import StaticFloat


@dataclass(frozen=True, slots=True)
class FixConfig:
    """Validation gates for GPS L1 integer fixing; partial fixing is opt-in."""

    min_phase_satellites: int = 5
    min_arc_epochs: int = 3
    max_ambiguity_sigma_cycles: float = 0.25
    min_ratio: float = 3.0
    max_phase_residual_sigma: float = 4.0
    max_search_nodes: int = 10_000
    partial: bool = False

    def __post_init__(self):
        """Reject invalid limits before starting the estimator."""
        for value, minimum in (
            (self.min_phase_satellites, 5),
            (self.min_arc_epochs, 1),
            (self.max_search_nodes, 1),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
                raise ValueError("invalid integer fixing limits")
        if not isfinite(self.min_ratio) or self.min_ratio <= 1:
            raise ValueError("integer ratio threshold must be finite and greater than one")
        for value in (self.max_ambiguity_sigma_cycles, self.max_phase_residual_sigma):
            if not isfinite(value) or value <= 0:
                raise ValueError("integer fixing sigma limits must be finite and positive")


DEFAULT_FIX = FixConfig()


@dataclass(frozen=True, slots=True)
class StaticFixSolution:
    """Selected output, independent float control and ambiguity validation diagnostics.

    Ambiguities are (target PRN, integer cycles) relative to the reference
    satellite in integer_reference_satellite. This may differ from the
    phase-residual reference in solution. Integers are present only on acceptance.
    Ratio is absent when the ambiguity search did not produce two candidates.
    """

    solution: FloatSolution
    float_solution: FloatSolution
    ar_status: str
    ratio: float | None = None
    integer_ambiguities: tuple[tuple[str, int], ...] = ()
    integer_reference_satellite: str | None = None


def _projection(state, covariance, rows):
    """Return a=H x, C=P H^T and Q=H C using sparse rows of H.

    x is ECEF XYZ followed by phase biases in meters; P is in m^2.
    Each H row has +1 for the target and -1 for the new reference,
    omitting the original float reference (whose bias is identically zero).
    Therefore a is the target-minus-reference DD bias in meters.
    """
    a = [sum(state[j] * sign for j, sign in row) for row in rows]
    cross = [[sum(p[j] * sign for j, sign in row) for row in rows] for p in covariance]
    q = [[sum(cross[j][k] * sign for j, sign in row) for k in range(len(rows))] for row in rows]
    return a, cross, q


def _condition_state(x, p, a, cross, q, cycles):
    """Condition the complete float state on a subset of integer DD biases.

    For the selected linear DDs a=H x (m), impose a_z=lambda_L1*z;
    z is in cycles and lambda_L1 is in m/cycle. Q=H P H^T and C=P H^T
    have units m^2. With K=C Q^-1, x_z=x+K(a_z-a). Unselected biases
    remain real, but can shift via their cross-covariances. Report the
    ECEF XYZ block of P_z=P-K C^T. Use Cholesky solves, no explicit inverse.
    """
    lower = _cholesky(q)
    gain = [_solve_spd(lower, row) for row in cross]
    delta = [GPS_L1_WAVELENGTH_M * z - ai for z, ai in zip(cycles, a, strict=True)]
    conditioned = [
        xi + sum(ki * di for ki, di in zip(k, delta, strict=True))
        for xi, k in zip(x, gain, strict=True)
    ]
    p_xyz = [
        [
            p[i][j]
            - 0.5
            * sum(
                ki * bj + kj * bi
                for ki, bj, kj, bi in zip(gain[i], cross[j], gain[j], cross[i], strict=True)
            )
            for j in range(3)
        ]
        for i in range(3)
    ]
    return conditioned, tuple(tuple(row) for row in p_xyz)


def _candidates_for_reference(p, index, mature, reference, variance_limit):
    """Select each mature DD with finite variance 0 < Var(b_i-b_ref) <= limit.

    For each row h with integer coefficients +1 (target), -1 (reference),
    Var = h P h^T in m^2. The original float reference is omitted from h
    because its bias relative to itself is exactly zero. Return target and row.
    """
    out = []
    for target in mature:
        if target == reference:
            continue
        row = tuple(
            (index[sat], sign) for sat, sign in ((target, 1), (reference, -1)) if sat in index
        )
        var = sum(si * sj * p[i][j] for i, si in row for j, sj in row)
        if 0 < var <= variance_limit:
            out.append((target, row))
    return out


class StaticFixed:
    """Attempt full or partial integer fixing without modifying the forward float posterior."""

    def __init__(self, base_ecef, *, fix=DEFAULT_FIX, max_gap_s=45.0, slip_threshold_m=0.12):
        """Set measurement arc controls and per-epoch integer acceptance criteria."""
        self.base = base_ecef
        self._float = StaticFloat(base_ecef, max_gap_s=max_gap_s, slip_threshold_m=slip_threshold_m)
        self.fix = fix
        self._arc_epochs = {}

    def step(self, epoch, observations, *, initial_ecef=None, reset=False) -> StaticFixSolution:
        """Choose a fixed output only when the selected integer vector passes all gates.

        Require minimum satellite count and consecutive phase-update age
        for every admitted arc, including the reference. Partial mode first
        excludes immature arcs and tries the mature reference with the most
        eligible DDs (prefer the float reference on ties). This choice uses
        only arc ages and covariance, not integer search outcomes. Require
        sqrt(P_bb,ii)/lambda_L1 <= max_ambiguity_sigma_cycles. Search for
        two integers using a=b/lambda_L1, Q=P_bb/lambda_L1^2; accept only
        d_2^2/d_1^2 >= min_ratio (positive runner-up if best cost is zero).
        With conditioned ECEF and fixed DD phase biases, require
        max_i |L_DD,i - h_i(X_z,b_z)|/sqrt(R_ii) <= max_phase_residual_sigma.
        Check all phase rows in the original float basis with the complete
        conditioned state, including unconstrained real biases. R_ii uses
        modeled DD measurement noise (not an independent test).
        Non-finite or non-SPD conditioned outputs are also rejected.
        Any failure yields the untouched current float/code/prediction output.
        """
        observations = tuple(observations)
        solver = self._float
        floating = solver.step(epoch, observations, initial_ecef=initial_ecef, reset=reset)
        if floating.status != "float":
            self._arc_epochs = {}
            return StaticFixSolution(floating, floating, "no_phase_update")
        ages = self._arc_epochs
        self._arc_epochs = {arc: ages.get(arc, 0) + 1 for arc in (solver.ref, *solver.ids)}
        if len(floating.phase_satellites) < self.fix.min_phase_satellites:
            return StaticFixSolution(floating, floating, "satellites")
        phase_sats = floating.phase_satellites
        ref = floating.reference_satellite
        mature = tuple(
            sat
            for sat in phase_sats
            if self._arc_epochs[solver.arc[sat][0]] >= self.fix.min_arc_epochs
        )
        required = self.fix.min_phase_satellites if self.fix.partial else len(phase_sats)
        if len(mature) < required:
            return StaticFixSolution(floating, floating, "arc_age")

        scale = GPS_L1_WAVELENGTH_M
        index = solver.ambiguity_columns()
        variance_limit = (self.fix.max_ambiguity_sigma_cycles * scale) ** 2
        integer_ref, selected = ref, []
        references = ((ref,) + tuple(s for s in mature if s != ref)) if self.fix.partial else (ref,)
        for candidate_ref in references:
            if candidate_ref not in mature:
                continue
            eligible = _candidates_for_reference(
                solver.p, index, mature, candidate_ref, variance_limit
            )
            if len(eligible) > len(selected):
                integer_ref, selected = candidate_ref, eligible
            if len(selected) == len(mature) - 1:
                break
        if len(selected) < required - 1:
            return StaticFixSolution(floating, floating, "ambiguity_sigma")

        targets, projection_rows = zip(*selected, strict=True)
        a, cross, q = _projection(solver.x, solver.p, projection_rows)
        candidates = integer_least_squares(
            (value / scale for value in a),
            [[value / scale**2 for value in row] for row in q],
            max_nodes=self.fix.max_search_nodes,
        )
        if candidates is None:
            return StaticFixSolution(floating, floating, "search")
        best, runner_up = candidates
        if best.squared_distance == 0.0:
            ratio = inf if runner_up.squared_distance > 0 else 1.0
        else:
            ratio = runner_up.squared_distance / best.squared_distance
        if ratio < self.fix.min_ratio:
            return StaticFixSolution(floating, floating, "ratio", ratio)
        try:
            x_fixed, p_xyz = _condition_state(solver.x, solver.p, a, cross, q, best.cycles)
            lower = _cholesky(p_xyz)
            if not all(isfinite(value) for value in x_fixed) or not all(
                isfinite(row[i]) and row[i] > 0 for i, row in enumerate(lower)
            ):
                return StaticFixSolution(floating, floating, "conditioning", ratio)
        except (ValueError, ZeroDivisionError):
            return StaticFixSolution(floating, floating, "conditioning", ratio)
        by_sat = {link.code.satellite: link for link in observations}
        phase = {sat: by_sat[sat] for sat in floating.phase_satellites}
        _, rows, r = solver._batch(phase, ref, carrier=True, state=x_fixed)
        if any(
            not isfinite(res.residual_m)
            or abs(res.residual_m) > self.fix.max_phase_residual_sigma * sqrt(r[i][i])
            for i, res in enumerate(rows)
        ):
            return StaticFixSolution(floating, floating, "phase_residual", ratio)
        fixed = replace(
            floating,
            status="fixed" if len(targets) == len(phase_sats) - 1 else "partial_fixed",
            ecef_m=tuple(x_fixed[:3]),
            phase_residuals=tuple(rows),
            position_covariance_m2=p_xyz,
        )
        integers = tuple(zip(targets, best.cycles, strict=True))
        return StaticFixSolution(fixed, floating, "accepted", ratio, integers, integer_ref)
