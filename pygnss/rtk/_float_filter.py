"""Shared GPS L1 forward float estimation and phase arc handling."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from statistics import median

from pygnss.backend.kalman import update
from pygnss.frontend.gps import gps_seconds
from pygnss.gnssio import Epoch

from .engine import CodeLink, CodeResidual, Ecef, _geometric, solve_code_epoch


@dataclass(frozen=True, slots=True)
class PhaseLink:
    """A modeled code link with optional valid, clock-adjusted SD phase, in meters."""

    code: CodeLink
    phase_sd_m: float | None = None
    phase_sd_variance_m2: float = 0.0
    loss_of_lock: bool = False
    arc_break: str | None = None
    doppler_consistent: bool = False


@dataclass(frozen=True, slots=True)
class FloatSolution:
    """Forward estimate with phase reference, new arcs, and postfit DD residuals."""

    epoch: Epoch
    status: str
    ecef_m: Ecef | None = None
    reference_satellite: str | None = None
    phase_satellites: tuple[str, ...] = ()
    new_arcs: tuple[tuple[str, str], ...] = ()
    phase_residuals: tuple[CodeResidual, ...] = ()
    position_covariance_m2: tuple[tuple[float, ...], ...] = ()


class _FloatFilter:
    """Shared forward DD arc management, geometry and Kalman updates."""

    _motion_size = 3
    _detect_phase_jumps = True

    def __init__(self, base_ecef: Ecef, *, max_gap_s=45.0, slip_threshold_m=0.12):
        """Set a fixed base and positive GPST gap (s) and jump threshold (m)."""
        if not isfinite(max_gap_s) or max_gap_s <= 0:
            raise ValueError("maximum phase gap must be finite and positive")
        if not isfinite(slip_threshold_m) or slip_threshold_m <= 0:
            raise ValueError("phase jump threshold must be finite and positive")
        self.base = base_ecef
        self.max_gap = Decimal(str(max_gap_s))
        self.threshold = slip_threshold_m
        self.x = None
        self.p = None
        self.arc = {}
        self.last_time = None
        self.anchor = None
        self.ids = ()
        self.ref = None
        self.serial = 0

    def _sd(self, position, link):
        """Return g = rho_r(X) - rho_b in meters and its rover XYZ derivative."""
        rover, grad = _geometric(position, link.code.rover_sat_ecef_m)
        base, _ = _geometric(self.base, link.code.base_sat_ecef_m)
        return rover - base, grad

    def _arcs(self, instant, usable, reset):
        """Track valid phase arcs using LLI, absence, GPST gaps and a jump test.

        q_i(t) = L_SD,i(t) - rho_SD,i(anchor), in meters. For at least four
        continuously tracked links compute d_i = q_i(t) - q_i(t_prev).
        If |d_i - median(d)| > threshold, start a new arc. Centering cancels
        common receiver clock changes; a majority of clean links is assumed.
        The static anchor is the first code-derived position, never rover
        truth. Dynamic mode disables this fixed-anchor jump test because
        rover movement would also appear as a jump.
        """
        saved, changes, jumps = {}, [], {}
        for sat, link in usable.items():
            q = None
            if self._detect_phase_jumps:
                geom, _ = self._sd(self.anchor, link)
                q = link.phase_sd_m - geom
            old = self.arc.get(sat)
            if reset:
                reason = "epoch_reset"
            elif link.arc_break is not None:
                reason = link.arc_break
            elif link.loss_of_lock:
                reason = "lli"
            elif old is None:
                reason = "start" if self.last_time is None else "acquisition"
            elif instant - old[1] > self.max_gap:
                reason = "gap"
            else:
                reason = None
                if self._detect_phase_jumps:
                    jumps[sat] = q - old[2]
            saved[sat] = (q, old, reason)
        center = median(jumps.values()) if len(jumps) >= 4 else None
        active = {}
        for sat, (q, old, reason) in saved.items():
            if center is not None and sat in jumps and abs(jumps[sat] - center) > self.threshold:
                reason = "phase_jump"
            if reason is None:
                arc = old[0]
            else:
                self.serial += 1
                arc = self.serial
                changes.append((sat, reason))
            active[sat] = (arc, instant, q)
        # Missing/invalid links retire immediately, including half-cycle states.
        self.arc = active
        return tuple(changes)

    def _rebase(self, usable):
        """Change DD basis, retaining historical information for the surviving arcs.

        For a surviving pivot j, b_i(new) = b_i(old) - b_j(old), and the
        old reference has b_old_ref(old) = 0. Transform x' = T x and
        P' = T P T^T, including XYZ/bias cross-covariances. Dropped arcs
        are marginalized by row selection. New biases get independent
        N(0, 1e12 m^2) diffuse priors. If no arcs overlap, retain only motion states.
        """
        if not usable:
            n = self._motion_size
            self.x = self.x[:n]
            self.p = [row[:n] for row in self.p[:n]]
            self.ref, self.ids = None, ()
            return None
        old_idx = self._arc_columns()
        old_idx[self.ref] = None
        candidates = [sat for sat in usable if self.arc[sat][0] in old_idx]
        ref_sat = min(
            candidates or usable,
            key=lambda sat: (
                usable[sat].phase_sd_variance_m2,
                sat,
            ),
        )
        ref_arc = self.arc[ref_sat][0]
        ids = tuple(self.arc[sat][0] for sat in usable if sat != ref_sat)
        pivot = old_idx.get(ref_arc)
        rows = [((i, 1.0),) for i in range(self._motion_size)]
        new_rows = []
        for arc in ids:
            if arc not in old_idx:
                new_rows.append(len(rows))
                rows.append(())
                continue
            parts = []
            if old_idx[arc] is not None:
                parts.append((old_idx[arc], 1.0))
            if pivot is not None:
                parts.append((pivot, -1.0))
            rows.append(tuple(parts))
        self.x = [sum(self.x[i] * a for i, a in row) for row in rows]
        self.p = [
            [sum(a * b * self.p[i][j] for i, a in u for j, b in v) for v in rows] for u in rows
        ]
        for i in new_rows:
            self.p[i][i] = 1e12
        self.ref, self.ids = ref_arc, ids
        return ref_sat

    def _arc_columns(self):
        """Map active non-reference arc IDs to their state columns."""
        return {arc: i for i, arc in enumerate(self.ids, self._motion_size)}

    def ambiguity_columns(self) -> dict[str, int]:
        """Map satellites to current ambiguity columns; omit the float reference."""
        columns = self._arc_columns()
        return {sat: columns[arc] for sat, (arc, _, _) in self.arc.items() if arc in columns}

    def _batch(self, links, ref, *, carrier, state=None):
        """Form observed-minus-modeled DD and full reference-induced covariance.

        y_i = SD_i - SD_ref. h_i = g_i - g_ref (+ b_i for phase).
        H_i = [grad(g_i)-grad(g_ref), zeros for any velocity states,
        unit_i for phase or zeros for code].
        R_ij = var(SD_ref) + delta_ij*var(SD_i). Each result is in meters;
        DD covariance R is in m^2. Code and phase blocks are independent.
        Evaluate h at the supplied state, or at the current float state.
        """
        state = self.x if state is None else state
        position = state[:3]
        index = self.ambiguity_columns() if carrier else {}
        ref_g, ref_grad = self._sd(position, links[ref])
        ref_link = links[ref]
        if carrier:
            ref_obs = ref_link.phase_sd_m
            var_ref = ref_link.phase_sd_variance_m2
        else:
            ref_obs = ref_link.code.rover_code_m - ref_link.code.base_code_m
            var_ref = ref_link.code.sd_variance_m2
        h, rows, variances = [], [], []
        for sat, link in links.items():
            if sat == ref:
                continue
            g, grad = self._sd(position, link)
            model = g - ref_g
            jac = [a - b for a, b in zip(grad, ref_grad, strict=True)] + [0.0] * (len(state) - 3)
            if carrier:
                i = index[sat]
                model += state[i]
                jac[i] = 1.0
                sd = link.phase_sd_m
                var = link.phase_sd_variance_m2
            else:
                sd = link.code.rover_code_m - link.code.base_code_m
                var = link.code.sd_variance_m2
            observed = sd - ref_obs
            rows.append(CodeResidual(sat, observed, model, observed - model))
            h.append(jac)
            variances.append(var)
        r = [
            [var_ref + (vi if j == i else 0.0) for j in range(len(rows))]
            for i, vi in enumerate(variances)
        ]
        return h, rows, r

    def _prepare_epoch(self, instant):
        """Use the static identity prediction x-=x, P-=P (Q=0)."""

    def _solve_seed(self, epoch, links, initial_ecef):
        """Find a code WLS seed without committing any filter state."""
        return solve_code_epoch(epoch, links, base_ecef=self.base, initial_ecef=initial_ecef)

    def _seed_motion(self, code):
        """Initialize ECEF XYZ (m) and its m^2 covariance from the code solution."""
        self.x = list(code.ecef_m)
        self.p = [list(row) for row in code.position_covariance_m2]
        self.anchor = code.ecef_m

    def _accept_batch(self, h, r):
        """Preserve static measurement admission by satellite count."""
        return True

    def _code_batch(self, links):
        """Build one prior-linearized DD code batch, or reject its geometry."""
        ref = min(links, key=lambda sat: (links[sat].code.sd_variance_m2, sat))
        h, rows, r = self._batch(links, ref, carrier=False)
        return (h, rows, r) if self._accept_batch(h, r) else None

    def step(self, epoch: Epoch, observations, *, initial_ecef=None, reset=False) -> FloatSolution:
        """Run one forward GPST epoch; seed from code WLS then update with code and phase.

        Startup uses the code WLS posterior as the position prior for the
        phase update, without reusing the same code. Apply the configured
        motion prediction first when already initialized. Sequential updates
        use v = y - h(x^-) with the
        full covariance for each measurement type. At least four usable
        phase satellites and an accepted phase batch are required for 'float'.
        """
        instant = gps_seconds(epoch)
        if self.last_time is not None and instant <= self.last_time:
            raise ValueError("float epochs must strictly increase")
        links = {}
        for link in sorted(observations, key=lambda o: o.code.satellite):
            if link.code.satellite in links:
                raise ValueError("duplicate satellite links")
            links[link.code.satellite] = link
        self._prepare_epoch(instant)
        seed = self.x is None
        if seed:
            code = self._solve_seed(
                epoch, tuple(o.code for o in links.values()), initial_ecef or self.base
            )
            if code.ecef_m is None:
                self.last_time = instant
                return FloatSolution(epoch, code.status)
            self._seed_motion(code)
        usable = {sat: link for sat, link in links.items() if link.phase_sd_m is not None}
        new_arcs = self._arcs(instant, usable, reset)
        ref = self._rebase(usable)
        self.last_time = instant

        batch = self._code_batch(links) if not seed and len(links) >= 4 else None
        code_update = batch is not None
        if code_update:
            h, rows, r = batch
            self.x, self.p = update(self.x, self.p, h, [v.residual_m for v in rows], r)
        rows = ()
        status = "code_update" if code_update or seed else "prediction"
        if len(usable) >= 4:
            h, phase_rows, r = self._batch(usable, ref, carrier=True)
            if self._accept_batch(h, r):
                self.x, self.p = update(self.x, self.p, h, [v.residual_m for v in phase_rows], r)
                _, phase_rows, _ = self._batch(usable, ref, carrier=True)
                rows = tuple(phase_rows)
                status = "float"
        return FloatSolution(
            epoch,
            status,
            tuple(self.x[:3]),
            ref,
            tuple(usable),
            new_arcs,
            rows,
            tuple(tuple(row[:3]) for row in self.p[:3]),
        )
