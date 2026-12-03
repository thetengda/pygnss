# GREAT dynamic float RTK experiment

A forward GPS C1C/L1C replay compared the dynamic float solver with
independent-epoch GPS L1 double-difference code. Both used the same RINEX
observations, broadcast navigation, base coordinates from the XML,
10-degree elevation mask and 1 m zenith code sigma. Dynamic defaults:
5 mm phase zenith sigma, 1 m²/s³ acceleration PSD, 10 m/s initial velocity
sigma and 10 s prediction timeout. No Doppler, integer fixing, smoothing
or external corrections were used. The supplied reference trajectories
were used only to evaluate, not to initialize or update the filter.
These are separate reference estimates, not guaranteed independent of
the GNSS observations used by the test solver.

| Dataset | Compared epochs | Maximum reference baseline | Code H / 3D RMS (m) | Dynamic float H / 3D RMS (m) | Dynamic float 3D P95 (m) |
|---|---:|---:|---:|---:|---:|
| CAMP–WUH2, campus 01 | 607 | 0.905 km | 1.237 / 4.402 | 1.164 / 3.621 | 5.539 |
| CAMP–WUH2, campus 02 | 809 | 1.283 km | 0.813 / 3.140 | 0.676 / 3.046 | 5.510 |
| SEPT–WUDA, 2020-351 | 6,508 | 19.524 km | 11.645 / 15.294 | 3.999 / 10.818 | 23.028 |

Windows from the dataset XML (GPST): campus 01 02:00–03:00;
campus 02 02:20–03:00; SEPT–WUDA 07:00–08:50. Metrics use the
intersection of successful coordinates from both methods and the
reference at exactly equal 1 Hz GPST tags, without interpolation or
error-based epoch rejection. The campus reference trajectories cover
only part of each XML search window. For SEPT–WUDA, 6,601 reference
epochs were available and 6,508 met the common-epoch criterion.

Campus 01/02 velocity 3D RMS was 0.572/0.499 m/s. Their largest position
errors (21.81/21.59 m in 3D, largely in Up) occurred during code-only
updates. Restricting to phase-updated epochs yields 3D RMS of 2.502 m
(486 epochs) and 2.397 m (673 epochs), respectively. SEPT–WUDA reached
60.14 m 3D error in a phase-updated epoch. These are metre-level
benchmarks, not evidence of centimetre-level kinematic positioning.
The dynamic filter now rejects pseudorange and phase batches whose
whitened XYZ geometry fails the code WLS rank and conditioning checks.
The three replay RMS values and peak magnitudes above were unchanged
at the reported precision. This gate does not reject geometrically
valid but biased observations; unflagged slips and code fallback
residuals remain separate quality-control questions.

## Reproduce

From the repository root, with the two dataset folders already unpacked:

```powershell
uv run python tools/great/replay_dynamic.py ../URBAN_DATA/GREAT-dataset/MSF_20201027 ../workspace/pygnss_dynamic_rtk/campus01 --campus 01
uv run python tools/great/replay_dynamic.py ../URBAN_DATA/GREAT-dataset/MSF_20201027 ../workspace/pygnss_dynamic_rtk/campus02 --campus 02
uv run python tools/great/replay_dynamic.py ../URBAN_DATA/GREAT-dataset/RTKFLT_2020351 ../workspace/pygnss_dynamic_rtk/great_2020351_final
```

The script extracts C1C/L1C and optional D1C by each source
file's own observation header before joining segmented base RINEX. The
cropped copies are replay intermediates, not general-purpose published
RINEX outputs. Raw inputs stay unchanged. Each run emits dynamic and code
CSV files with epoch, status, ENU, horizontal/3D error and reference speed.

## Doppler cycle-slip check

Run the same sample commands with `--doppler-slip` to enable the optional
check. `phase_checks.csv` records the modeled phase links, Doppler check
status, and arc restart reason. `consistent` requires passing the test
at both receivers; `slip` indicates that one or both reported a Doppler
arc break. Other modeled links are `unverified`, not necessarily invalid.
Missing D1C does not reject carrier phase. A short-interval phase change
and mean Doppler are compared in cycles after subtracting the median
same-receiver closure. This assumes most testable links are continuous
and cannot identify a simultaneous common jump as individual slips.
Confirmed or suspected discontinuities start new float arcs; no integer
slip repair, AR, or velocity update from Doppler is performed.

The first pass uses at least four satellite closures, a maximum 2 s
interval, nominal L1C sigma 0.03 cycles, D1C sigma 0.15 Hz, a 4-sigma
multiplier and 0.6-cycle threshold floor. These are experimental settings,
not a calibrated false-alarm rate. For example, in the RTKFLT window,
the WUDA base declares D1C but all 54,388 valid base L1C samples lack
D1C values; only rover-side Doppler detection is possible there.

| Dataset | Common epochs | 3D RMS without / with (m) | 3D P95 without / with (m) | 3D max without / with (m) |
|---|---:|---:|---:|---:|
| Campus 01 | 607 | 3.621 / 3.687 | 5.539 / 5.942 | 21.812 / 21.812 |
| Campus 02 | 809 | 3.046 / 3.031 | 5.510 / 5.525 | 21.594 / 21.633 |
| RTKFLT 2020-351 | 6,508 | 10.817 / 12.587 | 23.028 / 31.148 | 60.143 / 43.885 |

The check is opt-in: the campus pseudorange-fallback peaks are not
removed, and the RTKFLT RMS and P95 deteriorate. Counts of detected
events on real data are not counts of independently verified slips.


## Pseudorange quality-control replay

Repeat the baseline commands with `--code-quality huber` or
`--code-quality fde`, using separate output directories. Keep Doppler
slip screening off for this comparison. `code_quality.csv` records
the original pivot, prefit test score, anchor age and solution status.
`proposed_weight` records the Huber proposal; `used` and `applied_weight`
describe the effective measurement batch. Scored satellites excluded
or rejected have `used=0` and `applied_weight=0`. Placeholder rows for
unscored geometry failures leave both fields blank. Both policies are
opt-in.

### Replay before code-anchor expiry

3D errors, in meters. Each cell shows RMS / P50 / P95 / maximum, over
the intersection of successful coordinates of all three variants,
independent code WLS and the same GPST reference. Solution coverage
against the reference was equal across variants (607, 809 and 6,511
epochs respectively); the table also requires code WLS, removing
three extra prediction epochs from the latter dataset.

| Dataset | Common epochs | Off | Huber | Single-satellite FDE |
|---|---:|---:|---:|---:|
| Campus 01 | 607 | 3.621 / 2.213 / 5.539 / 21.812 | 3.575 / 2.213 / 5.539 / 21.812 | 3.566 / 2.213 / 5.539 / 21.812 |
| Campus 02 | 809 | 3.046 / 1.357 / 5.510 / 21.594 | 2.986 / 1.357 / 5.312 / 21.353 | 2.947 / 1.337 / 5.127 / 21.594 |
| RTKFLT 2020-351 | 6,508 | 10.817 / 0.442 / 23.028 / 60.143 | 9.031 / 0.263 / 17.658 / 56.882 | 23.615 / 0.344 / 42.803 / 347.260 |

At the Campus 02 peak, Huber identified G30 in three of the four preceding
seconds but its weights were still 0.936 to 0.996; FDE did not remove it
in this interval. Campus 01 also did not pass the rejection thresholds
near its peak. This is consistent with masking by an already biased
prior; it does not establish how the physical code bias arose.

At 07:11:27 GPST the RTKFLT FDE variant produced its 347 m peak. Its
code batch was repeatedly rejected while phase updates (including
nine phase satellites at the peak) were still labeled float. The
phase geometry gate is not a test of joint position observability with
real-valued ambiguities; a float label alone does not ensure reliable
position during sustained pseudorange rejection. Do not enable this
single-satellite FDE gate by default.

### Replay with code-anchor expiry, before seed QC

On RTKFLT the same FDE settings now withhold coordinates at 459 epochs
without a fresh code anchor, including the former 347.260 m peak at
07:11:27 GPST (anchor age 274 s). Phase tracking continues internally.
Reference-matched coordinates fall from 6,511 to 6,052; the maximum
3D error among the remaining coordinates is 45.645 m. This is an output
availability trade-off, not a correction of the withheld coordinates.
In this historical replay, the cold-start/restart WLS was not screened.

On the 6,049 common epochs that also have independent code WLS, 3D RMS
is 7.784 m with QC off, 5.788 m with Huber and 5.716 m with FDE (rounded).
Huber has no loss of reference-matched epochs on the three replays.
Withheld coordinates are not fed back as the RINEX replay's next geometry
hint; retained RTKFLT FDE errors can therefore also change slightly.


### Replay with seed QC enabled

Seed diagnostics use `stage=seed`, `residual_dof` and `postfit_chi_square`
instead of the tracking NIS. `seed_sensitivity_per_m` is the original
postfit sensitivity; `weak_seed_satellite` flags a satellite that
prevented validation in the original or refitted batch.
Before the per-satellite sensitivity floor, both tracked-code modes
accepted the first seed on all three natural GREAT replays. With the
default floor of 0.10 1/m, Campus 01 first initializes at 02:00:07 GPST
instead of 02:00:00. The seven deferred epochs precede the reference
overlap. Campus 02 and RTKFLT pass their original first seed.

As a controlled stress test, add either +35 m or -35 m to one rover
pseudorange at a time in the first RTKFLT epoch (eight GPS satellites).
The seed gate identified and excluded the injected satellite in all
16 trials. The faulty unscreened solution moved 9.57 to 40.64 m from the
unmodified epoch's solution; with seed QC the displacement was 0.03 to
0.74 m. These are displacements relative to the unmodified solution,
not errors against reference truth. This test does not cover multiple
simultaneous faults or demonstrate integrity in other geometries.


### Replay with Huber whole-batch consistency gate

At the default reweighted NIS limit of 12 per DD row, RTKFLT rejected
210 Huber code batches. Original versus gated Huber had 6,511 versus
6,334 reference-matched coordinates. Their 3D RMS on the same 6,334
epochs was 6.532 versus 7.008 m. The gate prevents strongly inconsistent
batches from renewing the code anchor; it is not an accuracy improvement
on this route. Campus 01/02 retained 607/809 reference-matched coordinates
after bounding corrected clock-tag pairing by 100 ns. QC is still opt-in.
