# pygnss.rtk

The first implementation is independent-epoch GPS L1 C/A **code-only**
double-difference positioning. A separate forward static float mode uses GPS L1 carrier phase.

```python
from pygnss.rtk import CodeConfig, run_rinex

results = run_rinex(
    "rover.rnx", "base.rnx", "broadcast.nav",
    base_ecef=(4331297.348, 567555.639, 4633133.728),
    config=CodeConfig(min_elevation_deg=10.0, zenith_sigma_m=1.0),
)
for result in results:
    print(result.epoch, result.status, result.ecef_m, result.reference_satellite)
```

- The base antenna reference point is required in ECEF meters. The initial
  rover position defaults to the base; do not use this for a distant rover.
- The input adapter uses RINEX 2 C1 or RINEX 3/4 C1C. It matches normalized GPST
  epoch labels and omits unpaired epochs, without smoothing or extrapolation.
  Non-GPST data and RINEX observation scale factors are not supported.
- For each common satellite, select an in-fit GPS LNAV record first, then
  omit the satellite if that record is unhealthy. Use the same record at
  both stations for transmit-time states and L1 clocks; apply first-order
  Earth rotation to the range.
  This is an offline replay, not a causal navigation-message scheduler.
- Independent per-link code errors are weighted by elevation. A reference
  with minimum single-difference variance is used; off-diagonal entries of
  the double-difference covariance retain its shared noise. The backend
  whitens the residual and design and uses QR for the nonlinear WLS steps.
- Missing or weak geometry yields no coordinates. Successful epochs expose
  individual observed, modeled and postfit double differences, and formal
  ECEF covariance. There is no robust rejection or integrity guarantee;
  differential atmospheric effects and antenna offsets are not modeled.
- Gzip/Compact RINEX support follows gnssio; Compact RINEX needs the optional
  Hatanaka extra. No FilterPy, GTSAM or NumPy dependency is required.

## First real-data check

Swisstopo [ZIM2](https://pnac.swisstopo.admin.ch/pages/en/zim2.html) (rover)
and [ZIMM](https://pnac.swisstopo.admin.ch/pages/en/zimm.html) (base) are
distinct reference stations with a published CHTRF/ETRF93 baseline of
18.771 m, zero antenna height and 30-second sampling on 2025-01-01.
Use the [BKG observation archive](https://igs.bkg.bund.de/root_ftp/IGS/obs/2025/001/)
and [IGS broadcast navigation archive](https://igs.bkg.bund.de/root_ftp/IGS/BRDC/2025/001/):
`ZIM200CHE_R_20250010000_01D_30S_MO.crx.gz`,
`ZIMM00CHE_R_20250010000_01D_30S_GO.crx.gz`, and
`BRDC00IGS_R_20250010000_01D_MN.rnx.gz`.
With default parameters, 2,880 of 2,880 paired epochs yielded code-only
solutions. E/N/U RMS were 0.082/0.098/0.187 m (horizontal 0.128 m, 3D
0.227 m), relative to the published rover coordinates. This is a short
static baseline check, not a claim for longer baselines or moving rovers.

Broadcast orbit and clock reference: [IS-GPS-200N](https://archive.gps.gov/technical/icwg/IS-GPS-200N.pdf).

## GPS L1 static float

Use `run_static_float(rover_obs, base_obs, nav, base_ecef=...)` for
RINEX 3/4 C1C and L1C, without integer fixing. It returns the forward
estimate at each epoch of a **stationary** rover, not separate moving
positions or a full-day smoothed trajectory. Receiver positions and DD
real-valued phase biases have zero process noise while their arcs remain
valid. The first code WLS solution initializes XYZ and covariance.

- Default phase zenith sigma is 0.005 m per receiver. Code and phase blocks
  use separate elevation-dependent variances and retain full DD covariance.
- Half-cycle-marked phase is omitted; a missing link ends its arc. Loss of
  lock, epoch reset, GPST gaps above 45 s or a median-centered SD phase jump
  above 0.12 m start a new arc. The jump test needs four continuously tracked
  links and assumes a majority are clean; it is not an integrity guarantee.
  A receiver power failure, L1C loss of lock or L1C half-cycle flag in
  an unmatched observation epoch is honored at the next matched epoch.
- When the reference changes, the retained ambiguity differences and their
  covariance (including cross terms with XYZ) move to the new basis. A new
  real-valued bias has a diffuse prior; no integer value is imposed.
- Status `float` means at least four valid phase links entered that update,
  not that ambiguities have converged. If fewer remain, distinguish a code
  update from a prediction. No antenna, differential atmosphere or wind-up
  correction is included at this stage.

The same Zimmerwald day produces 2,880 float updates. All-epoch E/N/U RMS
is 8.02/3.07/7.46 mm; horizontal RMS is 8.59 mm and 3D RMS is 11.38 mm.
After minute 15 the 3D RMS is 5.35 mm. A matched forward static code-only
control (same position dynamics, no phase) gives 31.44 mm horizontal
RMS and 47.45 mm 3D RMS over the full day. These are repeat estimates of a
single static point on an 18.771 m baseline; they do not demonstrate the
same precision in kinematic operation. The surveyed rover coordinates are
used only for evaluation.

See the [Zimmerwald experiment record](zimmerwald-2025-001.md) for the
reproduction commands and results.

### Receiver clock offsets and explicit slip records

Before epoch pairing, a reported unapplied receiver clock offset
`dt` is subtracted from the GPST time tag, `c*dt` from GPS L1 code,
and `f_L1*dt` from GPS L1 phase. Inputs declaring that the correction
is already applied are not corrected again. Doppler is unchanged.
Tags without a correction still require an exact match. If either
station was corrected, allow up to 100 ns (one 7-decimal RINEX epoch
tag unit) for text quantization. Evaluate each satellite state at
its own corrected receive time.
For phase processing, the first explicit L1C slip-count record
(RINEX flag 6) in each station stream emits a diagnostic. Its counts
may already have been repaired, so they are not used as observations,
subtracted again or used alone to restart arcs.
See [RINEX 3.04](https://files.igs.org/pub/data/format/rinex304.pdf),
Table 1 and Appendix A14.

## GPS L1 static integer fixing

```python
from pygnss.rtk import FixConfig, run_static_fixed

for result in run_static_fixed(
    "rover.rnx", "base.rnx", "broadcast.nav",
    base_ecef=(4331297.348, 567555.639, 4633133.728),
    fix=FixConfig(partial=True),  # omit this argument to require a full fix
):
    print(result.solution.status, result.solution.ecef_m, result.ar_status, result.ratio)
```

The same static float estimator runs underneath. For the current DD basis,
convert the bias posterior from meters into cycles:
`a = b / λ`, `Q = P_bb / λ²`, with `λ = c / 1575420000 Hz`.
Bounded integer least squares ranks the two distinct vectors by
`(z − a)ᵀ Q⁻¹ (z − a)`, retaining correlations. This uses Cholesky-based
sphere enumeration, not independent rounding or decorrelated LAMBDA.
An exhausted search fails closed.

Defaults (`FixConfig`): at least five phase satellites, each arc observed in
three consecutive phase updates, every DD ambiguity sigma ≤ 0.25 cycles,
second/best **squared-cost** ratio ≥ 3, and all fixed phase DD postfit
residuals ≤ 4 times their modeled marginal measurement sigma. The last
check reuses the observations and is not an integrity test.

For accepted integers, condition the position on `b_z = λz`:
`X_z = X + P_xb P_bb⁻¹(b_z − b)`,
`P_z = P_xx − P_xb P_bb⁻¹P_bx`. The fixed estimate is output-only: no fixed
state or covariance is fed back. The next epoch still starts from the
float history. Rejected epochs return the unchanged float, code-only or
prediction output; `result.float_solution` is always available. Accepted
integer cycles are relative to integer_reference_satellite. This is for
short, static GPS L1 baselines only.

### Partial ambiguity resolution (opt-in)

In partial mode, observations from new or imprecise arcs still contribute
to the unmodified float solution. Only mature arcs enter integer fixing.
Select the mature reference with the largest number of DDs passing the
same 0.25-cycle sigma gate, preferring the float reference on ties.
Require at least five eligible satellites including that reference.
Candidate selection does not inspect integer-search outcomes. Run only
one ratio test, with no retry on smaller subsets.

With sparse rows H representing selected target-minus-reference
differences, search a = Hx / λ with covariance Q = HPHᵀ / λ², rather than
dropping rows from the observations. Condition the full state with
K = PHᵀ(HPHᵀ)⁻¹ and x_fixed = x + K(λz − Hx).
Unconstrained ambiguities remain real-valued. Validate phase residuals
for all phase observations in the original float-reference basis.
Outputs distinguish partial_fixed and fixed. The two references can
differ: solution.reference_satellite describes the residual basis, while
integer_reference_satellite describes integer_ambiguities. No integer is
fed back into the forward filter.

## GPS L1 dynamic float

```python
from pygnss.rtk import DynamicConfig, run_dynamic_float

trajectory = run_dynamic_float(
    "rover.rnx", "base.rnx", "broadcast.nav",
    base_ecef=(-2267761.0442, 5009370.8908, 3220970.5961),
    dynamics=DynamicConfig(),
)
for row in trajectory:
    print(row.epoch, row.status, row.ecef_m, row.velocity_ecef_mps)
```

Forward-only GPS C1C/L1C on RINEX 3/4, with a fixed base and a moving rover.
The first usable code DD least-squares solution initializes ECEF position.
Velocity starts at zero with a 10 m/s one-axis standard deviation, and
is inferred from subsequent updates; Doppler is not used to estimate velocity. Coordinates in
the reference trajectory are never passed to the solver.

The state is ECEF XYZ (m), Vxyz (m/s), and real-valued DD biases (m).
For GPST interval dt, X(t+dt) = X(t)+V(t)dt and the mean velocity and
surviving biases stay constant. The acceleration PSD q defaults to
1 m²/s³ and yields per-axis process covariance blocks q dt³/3,
q dt²/2, q dt (position, position/velocity, velocity). Position,
velocity and ambiguity cross-covariances are retained when the reference
changes. Code and carrier phase use full DD covariance. Rover elevation
weights use the most recent measurement-updated position.

- Each code and carrier batch needs at least four links and a full-rank,
  sufficiently conditioned ECEF XYZ Jacobian after whitening by its DD
  covariance, using the same QR criteria as the code WLS. The carrier
  check is geometric only; it does not establish joint instantaneous
  observability with freely estimated ambiguities.
- `float`: an accepted phase update; this does not imply convergence. `code_update`: no accepted phase batch
  but code coordinates were seeded or updated. `prediction`: no
  measurement update. More than 10 seconds since the last measurement
  update requires a fresh code seed; no stale coordinate is reported
  if that seed fails. This timeout must exceed the normal data cadence.
  Unpaired epochs are not output or filled in. If motion prediction
  produces a non-finite state or covariance, it raises `ValueError`
  and leaves the previous epoch intact.
- Loss of lock, half-cycle flags and missing phase retire affected arcs.
  Each receiver's observations are checked for continuity before pairing:
  an unpaired observation is not itself an outage, but a phase gap or LLI
  on it still propagates to the next pair. Reacquired phase starts a new
  float ambiguity; unaffected arcs and motion states survive. If the
  previous phase reference breaks, the filter switches to a surviving arc
  and transforms its state and covariance.
- The stationary-anchor slip test is disabled in moving mode. To detect
  additional unflagged slips, call
  `run_dynamic_float(..., doppler_slip=DopplerSlipConfig())`.
  The check compares adjacent L1C phase increments with integrated D1C
  separately per receiver, then removes a robust receiver-wide offset.
  See [GREAT replay and limitations](great-dynamic-float.md#doppler-cycle-slip-check)
  before enabling it.
- This first implementation has no AR, fix-and-hold, backward smoothing,
  phase fault exclusion, dual-frequency ionosphere handling or independent
  velocity observations. Use the position error, not just the output
  status, to evaluate results.

See the [GREAT dynamic float experiment](great-dynamic-float.md) for
matched-epoch short-baseline results, limitations and replay commands.


### Optional pseudorange quality control

Use `run_dynamic_float(..., code_quality=CodeQualityConfig(method="huber"))`
for one-pass pseudorange downweighting or use `method="fde"` for a
single-satellite detection/exclusion experiment. The default, `None`,
does not apply either policy. Neither changes the phase model or retires
ambiguities. With either mode enabled, cold starts and reinitializations
run the same independent postfit check before installing a code WLS seed.

Scores use the predicted innovation covariance `S = H P^- H^T + R`
and one trial fault pattern `a` per satellite, including the reference.
The score is `z = a^T S^-1 v / sqrt(a^T S^-1 a)` with observed-minus-modeled
innovation `v` in meters. Huber uses `w = min(1, 2.5/abs(z))` and rebuilds
the full double-difference covariance after inflating each affected
single-difference variance by `1/w`. FDE needs `|z| > 3.5`, a margin of
at least 0.5 over the runner-up, and at least four satellites, usable
geometry and consistent scores in the retained batch. The reduced NIS
must improve and be at most 3 per measurement. Unresolved rejected
code updates do not block a usable phase update. Nonrepresentable
Huber weights or inflated covariance reject only the code batch.
After Huber reweighting, the dimensionless whole-batch statistic
`v^T (H P^- H^T + R_huber)^-1 v / m` must not exceed
`huber_max_mean_nis` (default 12, with `m` DD rows). Rejected
batches do not refresh the last accepted code time. This is an
engineering gate, not a chi-square test calibrated after reweighting.

When code QC is on, the solution reports `code_anchor_age_s`, elapsed GPST
seconds since the last accepted code update or WLS seed. A carrier update
without accepted code is labeled `phase_only` while the anchor is within
`DynamicConfig.max_prediction_s`. Beyond that limit the solver returns
`stale_code` without position, velocity or their covariances, while tracking
phase internally. A newly accepted code update can resume output without
discarding surviving phase arcs. The ordinary no-measurement timeout
still requires a fresh WLS seed. The age gate cannot detect biased
accepted code or guarantee integrity.

The seed check projects the three WLS position directions out of the
whitened code residual and each satellite fault signature. An exactly
determined four-satellite fit has zero residual degrees of freedom and
returns `seed_unverified` without coordinates. A converged seed needs at
least five common satellites and acceptable geometry. With residual
degrees of freedom `d = n_sat - 4`, the defaults require `J/d <= 3`
and satellite scores `|z| <= 3.5`. Positive residual degrees of
freedom do not ensure that every individual satellite fault is detectable.
The seed gate also requires `||M L^-1 a_i|| >= 0.10 1/m` for every
retained satellite, configurable via `seed_min_sensitivity_per_m`.
Here `L L^T` is the DD covariance, `M` projects out the whitened
position Jacobian from the converged WLS fit, and `a_i` is the
satellite's rover-minus-base fault signature. This floor corresponds to
a 35 m bias giving an expected absolute score of 3.5 in the local,
noise-free linearized model; it is not a detection guarantee. Low
sensitivity gives `seed_unverified` if no valid exclusion repairs it.
If inconsistent, at least six initial satellites are needed for one
exclusion, leaving at least five for a new WLS fit and validation,
including a fresh sensitivity check on the retained set. The excluded satellite must
exceed the score threshold and lead the runner-up by at least 0.5. Otherwise the solver
returns `seed_rejected` without initializing state. These are engineering
screening thresholds, not calibrated integrity bounds. The replay CSV
labels seed diagnostics separately from tracking NIS.
