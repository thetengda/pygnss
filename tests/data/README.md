# Real GNSS test data

Run from the project root:

```powershell
uv sync --all-extras --no-extra backend
uv run python tests/data/fetch.py
uv run pytest --real-data -q -rs
```

The downloader uses curl, checks gzip integrity, installs files atomically, and
records the URLs in [manifest.json](manifest.json). The optional `--group` flag
selects one or more groups: `igs`, `rinex`, `legacy`, `antenna`, `aux`, `realtime`,
`revisions`, `code-clk`, `code-tro`, `rtk-zimmerwald`, or `wum`. Files go under `tests/data/archives`, which is ignored by Git. Do not
commit or redistribute the downloaded originals. Check the source terms first.

The `rtk-zimmerwald` group pins two BKG RINEX observation files (ZIM2 and
ZIMM) and the matching IGS daily broadcast NAV for 2025-001. These files
reproduce the [18.771 m static RTK baseline check](../../docs/rtk/index.md#first-real-data-check).
Use `uv run python tests/data/fetch.py --group rtk-zimmerwald` to fetch or
verify the three archives. Run the full-day regression with
`uv run pytest --real-data -n 0 -q tests/test_rtk_real.py` when the whole
archive catalog is installed. With only the Zimmerwald group installed, omit
`--real-data`. Compact RINEX decoding requires the Hatanaka extra.


Wuhan University's [PRIDE-PPPAR](https://github.com/PrideLab/PRIDE-PPPAR)
lists `ftps://bdspride.com/wum/` as the WUM archive. The suite uses GPS week
2417, 2026 DOY 123, and verifies the captured bytes of the five WUM0MGXRAP files
with SHA-256. The server may reject connections when its anonymous slots are full,
and its certificate may not be trusted by the local OS. If necessary, retry the
WUM group with the explicitly scoped flag below. It follows the publisher's
download procedure but does not disable HTTPS verification for other servers.
The hashes pin the captured fixtures; they are not publisher signatures.

The `revisions` group pins the GFZ [RINEX 4.00 trial files](https://lists.igs.org/pipermail/igsmail/2022/008203.html)
from the [BKG parallel archive](https://igs.bkg.bund.de/root_ftp/IGS/obs_v4/2022/142/),
the QZSS [final clock product](https://sys.qzss.go.jp/dod/en/archives/pnt_detail/finalp.html)
for GPS week 2417 day 0, and the [NOAA CORS registry entry](https://github.com/awslabs/open-data-registry/blob/main/datasets/noaa-ncn.yaml).
The [QZSS API terms](https://sys.qzss.go.jp/dod/en/api.html) restrict use to
non-profit tools and services; keep the original local and do not redistribute it.

```powershell
uv run python tests/data/fetch.py --group wum --allow-wum-untrusted
```

`pytest` never downloads. By default, absent archive data skips the affected
tests. `pytest --real-data` checks catalog completeness and fails if any test
skips. A no-skip result means that the catalog passed, not that every revision
or upstream message type has been validated. Rolling IGS/IERS metadata may
receive updates; intentionally review changed archive content before updating
expected results.

| Family | Reference inputs |
| --- | --- |
| RINEX and compression | BKG OBS 3.05 Compact RINEX, NAV 3.04 and RINEX 4.02; GFZ parallel OBS and MET 4.00; MET 2.00 UNIX compress and 3.05 gzip; legacy RTKLIB observation/navigation samples, including a CRINEX 1 round trip |
| Precise products | BKG/IGS SP3, CLK and ERP; QZSS final CLK 3.02; CODE final CLK 3.04 (30 s / 5 s); CODE SP3/IONEX/OSB and CAS DCB; IGS ANTEX 1.4/2.0; WUM SP3, CLK, ERP, code/phase OSB, ORBEX attitude |
| Solutions, troposphere and metadata | IGS20 SSC plus discontinuities and PSD, NGL station TRO and CODE SINEX_TRO 2.00 zenith and gradients; CODE rapid SINEX 2.02 normal-equation product, IGS satellite/site metadata and station JSON, NOAA CORS catalogue YAML, IGS SUM bulletin, published MOBS GeodesyML example |
| Auxiliary geodesy | TU Wien VMF1/VMF3 and GPT2w/GPT3, IERS C04, USNO finals2000A, IANA leap seconds, Onsala BLQ example |
| Receiver/real-time | RTCM2 recovery, RTCM3 station coordinates, four MSM7 constellation profiles and conventional RTCM SSR; 11 real IGS SSR 4076 frames from CNES; GSI BINEX frame counts and NMEA positioning output |
| Published format example only | IGS/CNES GEO SBAS specification example (six payloads), not a full archived daily file |

Not yet covered by real archive samples: IGS SSR 4076 subtypes outside the CNES capture,
production YAML
product metadata, full-day GEO SBAS exchange, and some revisions/variants
including native high-precision RINEX 4.02 OBS, SP3-a and SINEX_TRO 2.00 slant delays. Those
already supported by the reader retain synthetic or published example tests.

The `code-clk` group covers the [CODE final clocks](https://code.aiub.unibe.ch/s3_script/aiub_s3_bucket_listing.php?path=CODE%2F2021)
for GPS week 2173 day 0 at 30 s and 5 s satellite cadence. If the CODE download
host is unreachable, stage the original `COD21730*.CLK*.Z` files in
`tests/data/archives/code-clk/` and run `fetch.py --group code-clk` to verify their
SHA-256. The two 3.04 compressed inputs matched the catalogue's published MD5.
The parallel `COD21730.CLK.Z` is CLK 2.00 (read-only). All 234,651 rows of
the 30 s pair agreed on the record type, epoch and numeric fields after
mapping the nine-character station identifiers to their four-character
prefixes for this file.

The `code-tro` group contains the [CODE final daily SINEX_TRO 2.00 product](https://garner.ucsd.edu/pub/products/2353/)
and a [CODE rapid SINEX 2.02 product](https://code.aiub.unibe.ch/s3_script/aiub_s3_bucket_listing.php?path=CODE).
The rapid file contains troposphere estimates and normal equations but is not
a SINEX_TRO file; the in-file signature takes precedence over the filename.
The CODE rapid directory is rolling; keep the original file locally for
reproducibility and verify the catalog's SHA-256 if staging it manually.

The [pyrtcm capture reference](https://github.com/semuconsulting/pyrtcm/blob/83c3d1862e60eb4232e8a6c8a5d7e216c621b810/tests/test_stream.py#L289-L314)
attributes the 4076 recording to the IGS caster's CNES stream, `SSRA00CNE1`.
It covers subtype-local version indicator 3 for combined orbit/clock,
code bias and VTEC. It does not establish coverage of phase bias or all
versions/subtypes. The test checks both the IGS SSR and RTCM3 read APIs.
