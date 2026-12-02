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
- The input adapter uses RINEX 2 C1 or RINEX 3/4 C1C. It matches exact GPST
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
  A receiver power failure or L1C loss of lock carried by an unmatched
  observation epoch is honored at the next matched epoch.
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
