"""Observation-level GPS L1 cycle-slip detection before receiver differencing."""

from dataclasses import dataclass
from decimal import Decimal
from math import hypot, isfinite, sqrt
from statistics import median


@dataclass(frozen=True, slots=True)
class DopplerSlipConfig:
    """Thresholds for a short-interval L1C/D1C consistency check.

    Defaults are starting values for 1 Hz survey-grade observations,
    not operating bounds validated for all receivers or sampling rates.
    """

    max_interval_s: float = 2.0
    phase_sigma_cycles: float = 0.03
    doppler_sigma_hz: float = 0.15
    cutoff_sigma: float = 4.0
    min_threshold_cycles: float = 0.6
    min_common: int = 4

    def __post_init__(self):
        """Reject nonpositive or nonfinite scales and satellite counts below four."""
        scales = (
            self.max_interval_s,
            self.phase_sigma_cycles,
            self.doppler_sigma_hz,
            self.cutoff_sigma,
            self.min_threshold_cycles,
        )
        if any(not isfinite(value) or value <= 0 for value in scales):
            raise ValueError("Doppler slip scales must be positive and finite")
        if type(self.min_common) is not int or self.min_common < 4:
            raise ValueError("Doppler slip check needs at least four common satellites")


class _ReceiverPhase:
    """Keep one receiver's previous raw phase and Doppler at actual observation epochs."""

    def __init__(self, config, max_gap_s):
        self.config = config
        self.interval = Decimal(str(config.max_interval_s)) if config is not None else None
        self.arc_gap = Decimal(str(max_gap_s))
        self.previous = {}
        self.time = None

    def step(self, instant, phase, doppler, lli, *, reset):
        """Return per-satellite arc breaks and tests consistent with continuous phase.

        L (cycles), D (Hz, positive approaching) and GPST dt (s) give
        e_i = L_i(t)-L_i(t-dt) + dt*(D_i(t)+D_i(t-dt))/2, in cycles.
        Center by c=median(e_i) across eligible satellites at this receiver
        (assumes a majority of clean channels). Flag |e_i-c| > T, with
        T=max(floor, k*sqrt(2*sigma_L^2+dt^2*sigma_D^2/2)). This is a noise
        scale assuming independent endpoint errors, not a calibrated
        probability test: uncertainty in the median and trapezoidal
        integration error are not explicitly estimated. Do not test
        across missing endpoints, LLI, resets, excessive dt or without
        sufficient consensus. A gap in actual phase invalidates its arc
        even when this receiver epoch has no partner.
        """
        current = {sat: (value, doppler.get(sat)) for sat, value in phase.items()}
        old = self.previous
        dt = instant - self.time if self.time is not None else None
        self.time, self.previous = instant, current
        breaks = {sat: "phase_gap" for sat in old.keys() - current.keys()}
        breaks.update(dict.fromkeys(lli, "lli"))
        if dt is not None and dt > self.arc_gap:
            for sat in old.keys() & current.keys():
                breaks.setdefault(sat, "gap")
        if self.interval is None or reset or dt is None or dt > min(self.interval, self.arc_gap):
            return breaks, set()
        seconds = float(dt)
        closures = {}
        for sat in (current.keys() & old.keys()) - breaks.keys():
            ln, dn = current[sat]
            lp, dp = old[sat]
            if dn is not None and dp is not None:
                e = (ln - lp) + seconds * (dp + dn) / 2
                if isfinite(e):
                    closures[sat] = e
        if len(closures) < self.config.min_common:
            return breaks, set()
        center = median(closures.values())
        sigma = hypot(
            sqrt(2) * self.config.phase_sigma_cycles,
            seconds / sqrt(2) * self.config.doppler_sigma_hz,
        )
        threshold = max(self.config.min_threshold_cycles, self.config.cutoff_sigma * sigma)
        consistent = {sat for sat, e in closures.items() if abs(e - center) <= threshold}
        if not isfinite(threshold) or 2 * len(consistent) <= len(closures):
            return breaks, set()
        breaks.update(dict.fromkeys(closures.keys() - consistent, "doppler_slip"))
        return breaks, consistent
