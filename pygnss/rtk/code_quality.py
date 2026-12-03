"""Optional pseudorange-only quality control on GPS double differences."""

from dataclasses import dataclass, replace
from math import isfinite

from pygnss.backend.kalman import score_innovation
from pygnss.backend.wls import score_postfit_faults

from .engine import CodeSolution


@dataclass(frozen=True, slots=True)
class CodeQualityConfig:
    """Experimental one-pass Huber or single-satellite exclusion policy."""

    method: str = "huber"
    huber_cutoff: float = 2.5
    fde_cutoff: float = 3.5
    fde_min_separation: float = 0.5
    fde_max_mean_nis: float = 3.0
    seed_min_sensitivity_per_m: float = 0.10
    huber_max_mean_nis: float = 12.0

    def __post_init__(self):
        """Check the policy and positive, finite thresholds (seed sensitivity in 1/m)."""
        if self.method not in ("huber", "fde"):
            raise ValueError("pseudorange quality control must be huber or fde")
        if any(
            not isfinite(v) or v <= 0
            for v in (
                self.huber_cutoff,
                self.huber_max_mean_nis,
                self.fde_cutoff,
                self.fde_min_separation,
                self.fde_max_mean_nis,
                self.seed_min_sensitivity_per_m,
            )
        ):
            raise ValueError("pseudorange quality thresholds must be positive and finite")


@dataclass(frozen=True, slots=True)
class CodeQualityDecision:
    """Code QC decision with tracking NIS or seed postfit chi-square.

    Scores are signed in the rover-minus-base SD sense. The reference
    is the original code pivot; phase is never screened by this decision.
    Seed sensitivities refer to the original fit; weak_seed_satellites
    identifies failed sensitivity checks on the original or retained fit.
    """

    action: str
    reference_satellite: str | None
    nis: float | None = None
    scores: tuple[tuple[str, float], ...] = ()
    downweighted: tuple[tuple[str, float], ...] = ()
    excluded_satellite: str | None = None
    stage: str = "tracking"
    residual_dof: int | None = None
    postfit_chi_square: float | None = None
    tested_satellites: tuple[str, ...] = ()
    seed_sensitivity_per_m: tuple[tuple[str, float], ...] = ()
    weak_seed_satellites: tuple[str, ...] = ()
    reweighted_nis: float | None = None

    @property
    def applied_weights(self) -> tuple[tuple[str, float], ...]:
        """Return the weights actually used for scored code satellites.

        Omit excluded satellites and all satellites in rejected batches.
        The downweighted field separately retains proposed Huber weights.
        """
        if self.action not in ("accepted", "downweighted", "excluded"):
            return ()
        proposed = dict(self.downweighted)
        return tuple(
            (sat, proposed.get(sat, 1.0))
            for sat in self.tested_satellites or tuple(sat for sat, _ in self.scores)
            if sat != self.excluded_satellite
        )


def _coded_batch(links, make_batch):
    """Choose the lowest SD variance satellite as the pseudorange reference."""
    ref = min(links, key=lambda sat: (links[sat].code.sd_variance_m2, sat))
    h, residuals, r = make_batch(links, ref, carrier=False)
    return ref, h, residuals, r


def _scores(p, h, rows, r, reference):
    """Score signed satellite SD faults using the entire DD innovation covariance.

    For DD target-minus-reference residual nu (m), S=HPH^T+R (m^2)
    and fault signature a_i, z_i=(a_i^T S^-1 nu)/sqrt(a_i^T S^-1 a_i).
    The reference signature is all -1; other signatures are unit vectors
    matching their DD rows, so scores do not depend on the choice of pivot
    in exact arithmetic. S uses the same pre-update ECEF state as nu.
    """
    sats = [row.satellite for row in rows]
    signatures = [[-1.0] * len(rows)] + [
        [float(i == j) for j in range(len(rows))] for i in range(len(rows))
    ]
    nis, scores = score_innovation(p, h, [row.residual_m for row in rows], r, signatures)
    return nis, tuple(sorted(zip([reference, *sats], scores, strict=True)))


def _screen_code(config, links, p, make_batch, accept):
    """Return at most one code batch for the existing filter prior.

    Huber inflates each affected SD variance v_i (m^2) to v_i/w_i,
    w_i=min(1,k/|z_i|), and rebuilds R_ij=v_ref+delta_ij*v_i without
    rerunning the state update. Reject the code batch if a weight
    underflows to zero or the inflated R is non-finite. Before applying
    the batch, require nu^T (H P H^T + R_Huber)^-1 nu / m no larger than
    huber_max_mean_nis, with m double differences. This is a consistency
    gate, not a calibrated chi-square test after data-dependent weighting.
    FDE considers each single SD fault. In
    the linearized model the squared score is the reduction in NIS
    when fitting that fault (equivalent to removing its satellite and
    re-differencing). Require a distinct winner, enough retained sats,
    valid geometry, and a clean reduced batch from the unchanged prior.
    Residual checks are engineering gates, not an integrity guarantee.
    """
    ref, h, rows, r = _coded_batch(links, make_batch)
    if not accept(h, r):
        return None, CodeQualityDecision("geometry", ref)
    nis, scores = _scores(p, h, rows, r, ref)
    nominal = CodeQualityDecision("accepted", ref, nis, scores)
    ranked = sorted(scores, key=lambda item: (-abs(item[1]), item[0]))
    sat, score = ranked[0]
    if config.method == "huber":
        weights = tuple(
            (i, config.huber_cutoff / abs(z)) for i, z in scores if abs(z) > config.huber_cutoff
        )
        if not weights:
            if nis / len(rows) > config.huber_max_mean_nis:
                return None, replace(
                    nominal, action="rejected_huber_consistency", reweighted_nis=nis
                )
            return (h, rows, r), nominal
        sd = {i: link.code.sd_variance_m2 for i, link in links.items()}
        numerical_rejection = replace(nominal, action="rejected_numerical", downweighted=weights)
        for i, weight in weights:
            if weight <= 0.0:
                return None, numerical_rejection
            sd[i] /= weight
        r = [
            [sd[ref] + (sd[row.satellite] if i == j else 0.0) for j in range(len(rows))]
            for i, row in enumerate(rows)
        ]
        if not all(isfinite(value) for row in r for value in row):
            return None, numerical_rejection
        if not accept(h, r):
            return None, replace(nominal, action="rejected_geometry", downweighted=weights)
        reweighted_nis, _ = score_innovation(p, h, [row.residual_m for row in rows], r, ())
        decision = replace(nominal, reweighted_nis=reweighted_nis, downweighted=weights)
        if not isfinite(reweighted_nis) or reweighted_nis / len(rows) > config.huber_max_mean_nis:
            return None, replace(decision, action="rejected_huber_consistency")
        return (h, rows, r), replace(decision, action="downweighted")

    if abs(score) <= config.fde_cutoff:
        if nis / len(rows) > config.fde_max_mean_nis:
            return None, replace(nominal, action="rejected_unresolved")
        return (h, rows, r), nominal
    if len(links) <= 4 or abs(score) - abs(ranked[1][1]) < config.fde_min_separation:
        return None, replace(nominal, action="rejected_unresolved")
    subset = {i: link for i, link in links.items() if i != sat}
    new_ref, h2, rows2, r2 = _coded_batch(subset, make_batch)
    if not accept(h2, r2):
        return None, replace(nominal, action="rejected_geometry")
    nis2, scores2 = _scores(p, h2, rows2, r2, new_ref)
    if (
        nis2 >= nis
        or nis2 / len(rows2) > config.fde_max_mean_nis
        or any(abs(z) > config.fde_cutoff for _, z in scores2)
    ):
        return None, replace(nominal, action="rejected_unresolved")
    return (h2, rows2, r2), replace(nominal, action="excluded", excluded_satellite=sat)


def _seed_scores(solution):
    """Test code SD fault signatures at the converged ECEF WLS position.

    For the DD y_i minus its model, H_i=grad(rho_rover,i)-grad(rho_rover,ref),
    evaluated at the WLS position in meters. A rover-minus-base SD fault
    maps to a unit target vector or an all-minus-one pivot signature.
    Project out the three position directions before scoring.
    """
    ref = solution.reference_satellite
    others = tuple(row.satellite for row in solution.residuals)
    signatures = [[-1.0] * len(others)] + [
        [float(i == j) for j in range(len(others))] for i in range(len(others))
    ]
    statistic, z, sensitivity = score_postfit_faults(
        solution.position_jacobian,
        [row.residual_m for row in solution.residuals],
        solution.dd_covariance_m2,
        signatures,
    )
    satellites = (ref, *others)
    scores = tuple(
        (sat, score) for sat, score in zip(satellites, z, strict=True) if score is not None
    )
    return statistic, scores, tuple(zip(satellites, sensitivity, strict=True))


def _screen_seed(config, nominal, observations, refit):
    """Admit only a redundant and consistent code WLS seed.

    For n common satellites there are n-1 DD rows and 3 ECEF unknowns:
    residual dof=n-4 after the full-rank WLS check. Require positive dof,
    J/dof <= fde_max_mean_nis, every |z| <= fde_cutoff, and every
    satellite's projected sensitivity >= seed_min_sensitivity_per_m (1/m).
    A vanishing projected signature is not evidence of a clean satellite.
    These are engineering thresholds, not calibrated integrity bounds.
    If inconsistent, remove at most one distinct fault candidate above
    the score cutoff and separation margin; re-fit with a fresh DD pivot
    and require the retained set to pass the same checks and lower J.
    Huber is not used here: there is no independent filter prior.
    """
    initial = CodeQualityDecision(
        nominal.status,
        nominal.reference_satellite,
        stage="seed",
        tested_satellites=nominal.satellites,
    )
    if nominal.ecef_m is None:
        return nominal, initial
    dof = len(nominal.satellites) - 4
    if dof <= 0:
        return CodeSolution(nominal.epoch, "seed_unverified"), replace(
            initial, action="unverified", residual_dof=0
        )

    def consistent(statistic, scores, df):
        """Apply J/df and max |z| gates to a redundant seed."""
        return (
            isfinite(statistic)
            and statistic / df <= config.fde_max_mean_nis
            and all(isfinite(z) and abs(z) <= config.fde_cutoff for _, z in scores)
        )

    def weak_satellites(sensitivities):
        """List satellites with ||M L^-1 a_i|| below the configured 1/m floor."""
        return tuple(
            sat
            for sat, value in sensitivities
            if not isfinite(value) or value < config.seed_min_sensitivity_per_m
        )

    statistic, scores, sensitivity = _seed_scores(nominal)
    weak = weak_satellites(sensitivity)
    decision = replace(
        initial,
        residual_dof=dof,
        postfit_chi_square=statistic,
        scores=scores,
        seed_sensitivity_per_m=sensitivity,
    )
    if not weak and consistent(statistic, scores, dof):
        return nominal, replace(decision, action="accepted")

    ranked = sorted(scores, key=lambda item: (-abs(item[1]), item[0]))
    if (
        dof >= 2
        and len(ranked) >= 2
        and abs(ranked[0][1]) > config.fde_cutoff
        and abs(ranked[0][1]) - abs(ranked[1][1]) >= config.fde_min_separation
    ):
        excluded = ranked[0][0]
        subset = tuple(link for link in observations if link.satellite != excluded)
        reduced = refit(subset)
        if reduced.ecef_m is not None:
            reduced_statistic, retained, reduced_sensitivity = _seed_scores(reduced)
            reduced_weak = weak_satellites(reduced_sensitivity)
            if reduced_statistic < statistic and consistent(reduced_statistic, retained, dof - 1):
                if not reduced_weak:
                    return reduced, replace(
                        decision, action="excluded", excluded_satellite=excluded
                    )
                weak = reduced_weak

    if weak:
        return CodeSolution(nominal.epoch, "seed_unverified"), replace(
            decision, action="unverified_geometry", weak_seed_satellites=weak
        )
    return CodeSolution(nominal.epoch, "seed_rejected"), replace(
        decision, action="rejected_unresolved"
    )
