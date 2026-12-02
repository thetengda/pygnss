# Real GNSS test data

Run from the project root:

```powershell
uv sync --all-extras
uv run python tests/data/fetch.py
uv run pytest --real-data -q -rs
```

The downloader uses curl, checks gzip integrity, installs files atomically, and
records the URLs in [manifest.json](manifest.json). The optional `--group` flag
selects one or more groups: `igs`, `rinex`, `legacy`, `antenna`, `aux`, `realtime`,
or `wum`. Files go under `tests/data/archives`, which is ignored by Git. Do not
commit or redistribute the downloaded originals. Check the source terms first.

Wuhan University's [PRIDE-PPPAR](https://github.com/PrideLab/PRIDE-PPPAR)
lists `ftps://bdspride.com/wum/` as the WUM archive. The suite uses GPS week
2417, 2026 DOY 123, and verifies the captured bytes of the five WUM0MGXRAP files
with SHA-256. The server may reject connections when its anonymous slots are full,
and its certificate may not be trusted by the local OS. If necessary, retry the
WUM group with the explicitly scoped flag below. It follows the publisher's
download procedure but does not disable HTTPS verification for other servers.
The hashes pin the captured fixtures; they are not publisher signatures.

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
| RINEX and compression | BKG OBS 3.05 Compact RINEX, NAV 3.04 and RINEX 4.02; MET 2.00 UNIX compress and 3.05 gzip; legacy RTKLIB observation/navigation samples, including a CRINEX 1 round trip |
| Precise products | BKG/IGS SP3, CLK and ERP; CODE SP3/IONEX/OSB and CAS DCB; IGS ANTEX 1.4/2.0; WUM SP3, CLK, ERP, code/phase OSB, ORBEX attitude |
| Solutions, troposphere and metadata | IGS20 SSC plus discontinuities and PSD, NGL station TRO, IGS satellite/site metadata and station JSON, IGS SUM bulletin, published MOBS GeodesyML example |
| Auxiliary geodesy | TU Wien VMF1/VMF3 and GPT2w/GPT3, IERS C04, USNO finals2000A, IANA leap seconds, Onsala BLQ example |
| Receiver/real-time | RTCM2 recovery, RTCM3 station coordinates, four MSM7 constellation profiles and conventional RTCM SSR; GSI BINEX frame counts and NMEA positioning output |
| Published format example only | IGS/CNES GEO SBAS specification example (six payloads), not a full archived daily file |

Not yet covered by real archive samples: IGS SSR message 4076 (the recorded
IGS RTS example contains conventional RTCM SSR, not 4076), production YAML
product metadata, full-day GEO SBAS exchange, and some revisions/variants
including RINEX 4 OBS/MET, SP3-a, CLK 3.02/3.04 and SINEX_TRO 2.00. Those
already supported by the reader retain synthetic or published example tests.
