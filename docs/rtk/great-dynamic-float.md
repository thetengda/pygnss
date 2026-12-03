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

The script extracts C1C/L1C and their indicator columns by each source
file's own observation header before joining segmented base RINEX. The
cropped copies are replay intermediates, not general-purpose published
RINEX outputs. Raw inputs stay unchanged. Each run emits dynamic and code
CSV files with epoch, status, ENU, horizontal/3D error and reference speed.
