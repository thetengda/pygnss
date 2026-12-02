# Testing and provenance

```powershell
uv sync --all-extras --no-extra backend
uv run ruff check pygnss
uv run pytest -q -rs
uv build
```

The development environment includes pytest-xdist. Pytest defaults to four workers
for this repository; pass `-n 0` for serial debugging or `-n auto` to let pytest-xdist
choose the worker count.

The default suite runs locally without downloading samples. Fetch the
[real-data catalog](../../tests/data/README.md) into `tests/data/archives` and run
`uv run pytest --real-data -q -rs` for strict coverage, including all five Wuhan
University WUM0MGXRAP product types. Existing environment variables may still
point the legacy checks to separately staged directories:

| Environment variable | Data |
|---|---|
| `GNSSIO_IGS_FIXTURES` | BKG IGS/CODE SP3, CLK and ERP |
| `PYGNSS_RINEX_ARCHIVE` | BKG BRDC, DLR BRD400 (local file brd400_full.rnx.gz) and WTZR Compact RINEX |
| `PYGNSS_RINEX_LEGACY` | RTKLIB RINEX fixtures directory |
| `PYGNSS_ANTEX_FIXTURES` | IGS ANTEX 1.4 and GPS week 2447 version 2.0 antenna products |
| `PYGNSS_IONEX_FIXTURES` | BKG CODE GIM |
| `PYGNSS_SINEX_TEST_DATA` | CAS/CODE Bias-SINEX, IGS20/PSD and NGL TRO |
| `PYGNSS_SINEX_SATELLITES` | Official IGS satellite metadata file path |
| `PYGNSS_AUX_DATA`, `PYGNSS_AUDIT_INPUT` | VMF/GPT/IERS/SUM plus audit source fixtures |

Primary archives: [BKG IGS/MGEX data](https://igs.bkg.bund.de/root_ftp/),
[IGS metadata](https://files.igs.org/pub/station/general/),
[IGS product reports](https://files.igs.org/pub/mail/igsreport/),
[Nevada Geodetic Laboratory](https://geodesy.unr.edu/),
[TU Wien VMF products](https://vmf.geo.tuwien.ac.at/products.html),
[IERS EOP](https://datacenter.iers.org/products/eop/long-term/c04_operational/),
[USNO EOP](https://maia.usno.navy.mil/ser7/),
and [RTKLIB sample files](https://github.com/tomojitakasu/RTKLIB/tree/master/test/data).

Independent comparison against gnssanalysis agreed for 29,842 SP3 position/clock records
(counting all position records from three products), 211,762 CLK bias records, and seven
ERP rows of MJD/xp/yp/UT1−UTC/LOD. All three SP3 products passed scientific round trips.
For Bias-SINEX, check date/value/unit directly against the archive's source fields rather
than trusting another parser: the previously audited gnssanalysis build was one day late.
RINEX 3.05 observations and LLI were checked against independently sliced decompressed
fixed-column source. See exact expected file names and counts in the opt-in tests. The
suite does not download or vendor archives during pytest.


## Windows verification of 0.1.0

Python 3.13.17 under uv: 114 passed, 0 failed, 0 skipped, with all fixture variables
configured. Ruff passed with public-docstring rules enabled. Both wheel and source
distribution built. The wheel installed without dependencies in a separate uv
environment outside the checkout; its registry resolved 28 readers and its SP3 reader
parsed and validated the 289-epoch CODE file.
