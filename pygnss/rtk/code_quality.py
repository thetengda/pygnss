"""Optional pseudorange-only quality control on GPS double differences."""

from dataclasses import dataclass, replace
from math import isfinite

from pygnss.backend.kalman import score_innovation


@dataclass(frozen=True, slots=True)
class CodeQualityConfig:
    """Experimental one-pass Huber or single-satellite exclusion policy."""

    method: str = "huber"
    huber_cutoff: float = 2.5
    fde_cutoff: float = 3.5
    fde_min_separation: float = 0.5
    fde_max_mean_nis: float = 3.0

    def __post_init__(self):
        """Check policy and positive, finite dimensionless thresholds."""
        if self.method not in ("huber", "fde"):
            raise ValueError("pseudorange quality control must be huber or fde")
        if any(
            not isfinite(v) or v <= 0
            for v in (
                self.huber_cutoff,
                self.fde_cutoff,
                self.fde_min_separation,
                self.fde_max_mean_nis,
            )
        ):
            raise ValueError("pseudorange quality thresholds must be positive and finite")


@dataclass(frozen=True, slots=True)
class CodeQualityDecision:
    """Prefit score and intervention for one tracked pseudorange batch.

    Scores are signed in the rover-minus-base SD sense. The reference
    is the original code pivot; phase is never screened by this decision.
    """

    action: str
    reference_satellite: str
    nis: float | None = None
    scores: tuple[tuple[str, float], ...] = ()
    downweighted: tuple[tuple[str, float], ...] = ()
    excluded_satellite: str | None = None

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
            for sat, _ in self.scores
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
    underflows to zero or the inflated R is non-finite.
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
        return (h, rows, r), replace(nominal, action="downweighted", downweighted=weights)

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
