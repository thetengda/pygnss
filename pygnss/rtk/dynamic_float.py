"""Forward GPS L1 dynamic float estimation with a near-constant velocity model."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from pygnss.backend.wls import WeakGeometryError, weighted_least_squares

from ._float_filter import FloatSolution, _FloatFilter
from .code_quality import CodeQualityDecision, _screen_code, _screen_seed
from .engine import Ecef


@dataclass(frozen=True, slots=True)
class DynamicConfig:
    """Motion prior for the ECEF Kalman filter (velocity in m/s and time in s)."""

    acceleration_psd_m2_s3: float = 1.0
    initial_velocity_sigma_mps: float = 10.0
    max_prediction_s: float = 10.0

    def __post_init__(self):
        """Validate finite positive motion noise, velocity uncertainty and timeout."""
        if any(
            not isfinite(v) or v <= 0
            for v in (
                self.acceleration_psd_m2_s3,
                self.initial_velocity_sigma_mps,
                self.max_prediction_s,
            )
        ):
            raise ValueError("dynamic configuration values must be finite and positive")
        if not isfinite(self.initial_velocity_sigma_mps * self.initial_velocity_sigma_mps):
            raise ValueError("initial velocity variance must be finite")


DEFAULT_DYNAMICS = DynamicConfig()


@dataclass(frozen=True, slots=True)
class DynamicFloatSolution(FloatSolution):
    """An epoch estimate with ECEF velocity, covariance and L1 arc checks.

    doppler_checks gives (satellite, status) for modeled phase links.
    'consistent' means both receiver tests passed; 'slip' is a Doppler
    arc break at either receiver. Other links are 'unverified'.
    code_quality describes seed postfit or tracking prefit screening.
    None means disabled or not applicable to a tracking epoch.
    With code QC on, code_anchor_age_s is GPST seconds since the last
    accepted code update or WLS seed. 'phase_only' uses a recent anchor
    without fresh code; 'stale_code' withholds position and velocity.
    """

    velocity_ecef_mps: Ecef | None = None
    velocity_covariance_m2_s2: tuple[tuple[float, ...], ...] = ()
    doppler_checks: tuple[tuple[str, str], ...] = ()
    code_quality: CodeQualityDecision | None = None
    code_anchor_age_s: float | None = None


class DynamicFloat(_FloatFilter):
    """Track a moving rover with state [XYZ, Vxyz, real DD phase biases]."""

    _motion_size = 6
    _detect_phase_jumps = False

    def __init__(
        self, base_ecef: Ecef, *, dynamics=DEFAULT_DYNAMICS, max_gap_s=45.0, code_quality=None
    ):
        """Set the fixed base, motion model and maximum uninterrupted phase gap."""
        super().__init__(base_ecef, max_gap_s=max_gap_s)
        self.dynamics = dynamics
        self.max_prediction = Decimal(str(dynamics.max_prediction_s))
        self.last_measurement = None
        self.code_quality = code_quality
        self.code_decision = None
        self._last_code_anchor = None
        self._accepted_code = False

    def _solve_seed(self, epoch, links, initial_ecef):
        """When code QC is enabled, validate a seed before changing state."""
        solve = super()._solve_seed
        nominal = solve(epoch, links, initial_ecef)
        if self.code_quality is None:
            return nominal
        seed, self.code_decision = _screen_seed(
            self.code_quality, nominal, links, lambda subset: solve(epoch, subset, initial_ecef)
        )
        return seed

    def _seed_motion(self, code):
        """Initialize position from code WLS, V=0, P_vv=sigma_v^2 I.

        XYZ is in ECEF meters and V in ECEF m/s. Position/velocity prior
        cross-covariances are zero. The velocity seed is not a measurement.
        """
        super()._seed_motion(code)
        self._accepted_code = True
        self.x.extend([0.0] * 3)
        variance = self.dynamics.initial_velocity_sigma_mps**2
        self.p = [row + [0.0] * 3 for row in self.p] + [
            [variance if j == i + 3 else 0.0 for j in range(6)] for i in range(3)
        ]

    def _prepare_epoch(self, instant):
        """Apply x^-=F x, P^-=F P F^T+Q, or require a fresh code seed.

        For elapsed GPST dt (s), F_XV=dt*I in addition to the identity;
        X^- = X + dt*V in ECEF m, V^- = V in ECEF m/s. All surviving DD
        biases (m) are constant. Continuous white acceleration of spectral
        density q (m^2/s^3) gives per-axis Q_XX=q*dt^3/3, Q_XV=q*dt^2/2,
        Q_VV=q*dt. Propagate the cross-covariances with ambiguities as
        well. If time since the last update exceeds the prediction
        limit, discard old motion and phase states before code WLS.
        If the predicted state or covariance is non-finite, raise
        ValueError without advancing the filter.
        """
        if self.x is None:
            return
        if instant - self.last_measurement > self.max_prediction:
            self.x = self.p = None
            self.arc.clear()
            self.ref, self.ids = None, ()
            self._last_code_anchor = None
            return
        dt = float(instant - self.last_time)
        q = self.dynamics.acceleration_psd_m2_s3
        vv = q * dt
        xv = (vv / 2) * dt
        xx = (vv / 3) * dt * dt
        x = self.x[:]
        for i in range(3):
            x[i] += dt * x[i + 3]
        # Complete the left multiply before using it in the right multiply.
        fp = [row[:] for row in self.p]
        for i in range(3):
            fp[i] = [a + dt * b for a, b in zip(self.p[i], self.p[i + 3], strict=True)]
        for row in fp:
            for j in range(3):
                row[j] += dt * row[j + 3]
        for i in range(3):
            fp[i][i] += xx
            fp[i][i + 3] += xv
            fp[i + 3][i] += xv
            fp[i + 3][i + 3] += vv
        if not all(map(isfinite, x)) or not all(isfinite(v) for row in fp for v in row):
            raise ValueError("non-finite dynamic prediction")
        self.x, self.p = x, fp

    def _accept_batch(self, h, r):
        """Require full-rank, well-conditioned whitened ECEF XYZ geometry.

        For DD covariance R=L L^T (m^2), test A=L^-1 H_xyz (1/m)
        by the code WLS QR criteria. Skip the entire batch on failure,
        rather than renewing the timeout with only partial geometry.
        Phase tests only its position columns, not joint instantaneous
        observability of position and unknown ambiguities.
        """
        try:
            weighted_least_squares([row[:3] for row in h], [0.0] * len(h), r)
        except WeakGeometryError:
            return False
        return True

    def _code_batch(self, links):
        """Apply the configured prefit pseudorange policy, not a phase gate."""
        if self.code_quality is None:
            return super()._code_batch(links)
        batch, self.code_decision = _screen_code(
            self.code_quality, links, self.p, self._batch, self._accept_batch
        )
        self._accepted_code = batch is not None
        return batch

    def step(self, epoch, observations, *, initial_ecef=None, reset=False) -> DynamicFloatSolution:
        """Update one epoch and report only fresh code-anchored QC solutions.

        The anchor age is t - t_code in GPST seconds, where t_code is the
        latest accepted code update or WLS seed. With QC enabled, withhold
        coordinates when age > max_prediction_s; keep updating surviving
        phase arcs internally so fresh accepted code can recover the track.
        """
        self.code_decision = None
        self._accepted_code = False
        observations = tuple(observations)
        result = super().step(epoch, observations, initial_ecef=initial_ecef, reset=reset)
        checks = tuple(
            sorted(
                (
                    link.code.satellite,
                    "slip"
                    if link.arc_break == "doppler_slip"
                    else "consistent"
                    if link.doppler_consistent and not reset
                    else "unverified",
                )
                for link in observations
                if link.phase_sd_m is not None
            )
        )
        if result.status in ("float", "code_update"):
            self.last_measurement = self.last_time
        status = result.status
        age = None
        publish = result.ecef_m is not None
        if self.code_quality is not None:
            if self._accepted_code:
                self._last_code_anchor = self.last_time
            if self._last_code_anchor is not None:
                age = self.last_time - self._last_code_anchor
                if publish and age > self.max_prediction:
                    status, publish = "stale_code", False
                elif status == "float" and not self._accepted_code:
                    status = "phase_only"
        return DynamicFloatSolution(
            result.epoch,
            status,
            result.ecef_m if publish else None,
            result.reference_satellite,
            result.phase_satellites,
            result.new_arcs,
            result.phase_residuals,
            result.position_covariance_m2 if publish else (),
            tuple(self.x[3:6]) if publish else None,
            tuple(tuple(row[3:6]) for row in self.p[3:6]) if publish else (),
            checks,
            self.code_decision,
            float(age) if age is not None else None,
        )
