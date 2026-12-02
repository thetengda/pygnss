# pygnss.rtk

The first implementation is independent-epoch GPS L1 C/A **code-only**
double-difference positioning. It is not carrier-phase RTK.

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
- For each common satellite, the GPS LNAV model uses one healthy in-fit
  ephemeris for both stations, computes transmit-time satellite positions
  and L1 clocks, and applies first-order Earth rotation to the range.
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
The next milestone is carrier-phase float positioning with explicit arc
tracking. Integer fixing and GSDC remain out of scope for this implementation.
