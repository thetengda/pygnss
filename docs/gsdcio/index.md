# pygnss.gsdcio

Read extracted Google Smartphone Decimeter Challenge (GSDC) files without
pandas or any other optional dependency. This package is independent of
[gnssio](../gnssio/index.md); use gnssio directly for supplemental RINEX and NMEA.

```python
from contextlib import closing

from pygnss import gsdcio

for trip in gsdcio.discover_trips("sdc2023", split="train"):
    with closing(gsdcio.iter_records(trip.files["device_gnss"])) as records:
        first = next(records)
        print(trip.drive, trip.phone, first.values["RawPseudorangeMeters"])
```

| File | Kind | Coverage |
| --- | --- | --- |
| `*_derived.csv` | `derived` | 2021 derived GNSS table |
| `*_GnssLog.txt`, `gnss_log.txt` | `android_log` | Section headers define rows such as Raw, UncalAccel, UncalGyro, Fix and Status; fields may vary by phone and logger |
| `device_gnss.csv`, `device_imu.csv` | `device_gnss`, `device_imu` | Both 2022 and 2023–24 column layouts |
| `ground_truth.csv` | `ground_truth` | Both GPS-epoch and Unix-epoch table layouts |
| `baseline_locations_*.csv` | `baseline` | 2021 baseline positions |
| `sample_submission.csv` | `submission` | Legacy `phone` and modern `tripId` position tables |

- `iter_records(source, *, kind=None)` accepts UTF-8 paths (optional gzip) or
  open text streams. A CSV header identifies the kind, and an explicit kind checks
  it. For an unnamed Android log stream use `kind="android_log"`.
- `read(source, *, kind=None)` returns a tuple of the same records. Use the iterator
  for large files. Caller-supplied streams stay open.
- Each record has `kind`, `message_type`, the physical `line` number (last line of
  a row if quoted across lines), and a read-only `values` mapping. Known fields
  retain native names and units; numeric blanks/NaN are `None`, zero remains zero,
  and unrecognized nonblank fields remain strings. Integral clocks are decoded as
  Python integers. For 2022 scientific notation, only digits published in the
  source can be recovered.
- `discover_trips(root, *, split=None)` indexes recognized files under
  `train/<drive>/<phone>` and `test/<drive>/<phone>`. Supplemental Android text logs
  appear under `files["android_log"]`; other companion paths are in `supplemental`.
  A missing truth file is not an error. Root baseline and submission tables are
  read directly via `read` or `iter_records`, not as per-trip files.
- Invalid column counts or typed values raise `GsdcParseError` rather than
  silently skipping measurements. This package does not convert time scales,
  modify signal names, align sensor data, calculate pseudoranges, write RINEX,
  or perform positioning. It does not download or redistribute datasets.
