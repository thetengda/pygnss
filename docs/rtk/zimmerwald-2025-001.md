# Zimmerwald experiment record: GPS L1 code and static float

## Data and comparison

This experiment uses ZIM2 as the stationary rover and ZIMM as the base,
with a published CHTRF/ETRF93 baseline of 18.771 m. See the
[RTK guide](index.md#first-real-data-check) for the station coordinates'
sources and the RINEX observation and broadcast navigation files.
All three runs cover the same 2,880 paired epochs on 2025-01-01
(30 s sampling, GPST). The surveyed rover coordinates are used only for
evaluation. ENU errors are estimated minus surveyed coordinates.

- **Epoch-by-epoch code:** GPS C1C double differences, solved independently.
- **Forward static code:** GPS C1C double differences, with one position
  estimated cumulatively and no position process noise.
- **Forward static float:** same static position model and code weighting,
  plus GPS L1C double-difference carrier phase with real-valued ambiguities.
  No integer ambiguity fixing or backward smoothing was applied.

## Reproduce the experiment

From the repository root:

```powershell
uv sync --extra hatanaka
uv run python tests/data/fetch.py --group rtk-zimmerwald
uv run python tools/zimmerwald/replay.py --output-dir tests/data/outputs/zimmerwald
uv run --with matplotlib python tools/zimmerwald/plot.py --input-dir tests/data/outputs/zimmerwald
```

The replay reports metrics and saves the three position CSVs and phase
residuals. The plot command writes three PNGs and a combined PDF into
the output directory. No archived data or generated output is tracked.

## Full-day position results

All entries are in millimeters. Horizontal P95 is the 95th percentile of
the horizontal error magnitude.

| Solution | E / N / U RMS | Horizontal RMS | 3D RMS | Horizontal P95 |
| --- | ---: | ---: | ---: | ---: |
| Epoch-by-epoch code | 81.58 / 98.10 / 187.50 | 127.59 | 226.79 | 224.40 |
| Forward static code | 10.61 / 29.60 / 35.54 | 31.44 | 47.45 | 44.99 |
| Forward static float | 8.02 / 3.07 / 7.46 | 8.59 | 11.38 | 6.60 |

After excluding the first 15 minutes (30 epochs), the forward static float
horizontal RMS is 4.51 mm and the 3D RMS is 5.35 mm. The 21,332 carrier
double-difference postfit residuals have an RMS of 3.76 mm; the largest
absolute residual is 34.22 mm at 23:19:00 GPST.

## Persistent code-solution offset

Signed ENU means, in millimeters:

| Solution and interval | E | N | U |
| --- | ---: | ---: | ---: |
| Epoch-by-epoch code, full day | +10.42 | -23.29 | -27.87 |
| Forward static code, full day | +6.51 | -28.35 | -34.44 |
| Forward static code, excluding the first 15 minutes | +6.87 | -28.14 | -34.38 |
| Forward static float, excluding the first 15 minutes | +3.51 | +0.03 | -2.00 |

The forward static code solution remains about 24.5 mm south and
26.6 mm low at the final epoch. Dropping the first 15 minutes barely
changes the daily North and Up means, and the independent-epoch code
solution is also displaced in those directions. The static constraint
reduces the scatter, making the offset more visible. Adding phase
substantially reduces the North and Up offsets in this run.

This is a measured offset relative to the published coordinates, not
an established estimator bias across datasets. Code multipath, unmodeled
corrections, and implementation or weighting effects have not been
separated. To investigate, hold both station coordinates fixed and examine
C1C double-difference residuals by satellite, reference satellite, azimuth
and elevation; then test leave-one-satellite-out sensitivity with the
same time span and settings. The result is specific to this one short,
static baseline and is not a kinematic or urban accuracy claim.

## Integer fixing (same forward replay)

Add `--integer-fix` to the replay command above. This also writes
`fixed_positions.csv` (selected fixed-or-fallback output), and
`integer_decisions.csv` (epoch, decision, ratio, reference, DD count).
The estimator does not use the surveyed rover coordinate for initialization
or validation; it is used only for the ENU evaluation.

On this 18.771 m baseline, the first fix was at **00:21:00 GPST** (21 min
from the start at 30 s sampling). **2,692/2,880 (93.47%)** epochs fixed;
152 fell back on the consecutive arc age gate and 36 on the ambiguity sigma
gate. The maximum 3D position error among accepted epochs was 6.07 mm.

| Output / epoch selection | Epochs | E RMS (mm) | N RMS (mm) | U RMS (mm) | Horizontal RMS (mm) | 3D RMS (mm) |
|---|---:|---:|---:|---:|---:|---:|
| Float / entire day | 2,880 | 8.022 | 3.071 | 7.462 | 8.590 | 11.378 |
| Fixed or float fallback / entire day | 2,880 | 7.704 | 3.000 | 7.332 | 8.267 | 11.050 |
| Float / epochs with an accepted fix | 2,692 | 4.329 | 0.834 | 2.786 | 4.408 | 5.215 |
| Fixed / same accepted epochs | 2,692 | 3.659 | 0.479 | 2.391 | 3.690 | 4.397 |

The same-epoch comparison isolates the benefit of conditioning on integers
from the selection of better-converged epochs. Position agreement is
evidence on this baseline; it does not establish the true integer vector
independently, a universal false-fix rate, or kinematic performance.

## Partial ambiguity resolution comparison

Replay with `--partial-fix` in a separate output directory; use
`--integer-fix` for the full-fix control. Each run uses the same
observations and thresholds. Both produce identical float estimates.
The decisions CSV includes the integer reference separately from the
float-reference basis. The position CSV distinguishes `partial_fixed`
from `fixed` and `float`.

| Mode | First fix (GPST) | Full fixes | Partial fixes | No fix | Accepted rate | All-epoch H / 3D RMS (mm) |
|---|---:|---:|---:|---:|---:|---:|
| Full only | 00:21:00 | 2,692 | 0 | 188 | 93.47% | 8.267 / 11.050 |
| Full or partial | 00:14:00 | 2,692 | 160 | 28 | 99.03% | 8.197 / 10.965 |

Of the 152 epochs blocked by arc age in the full-fix control, PAR
recovered 148; two still failed arc age and two then failed sigma.
PAR also recovered 12 of the 36 epochs blocked by the full-fix sigma
gate. The 160 added fixes reduce matched-epoch H/3D RMS from
6.094/7.585 mm (float) to 4.057/4.877 mm (partial); their maximum 3D
error fell from 26.79 to 14.20 mm. PAR used a different integer reference
than the float reference in three accepted epochs. All 2,692 previous
full-fix outputs were unchanged.
