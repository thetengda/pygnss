# Format coverage

**Partial** means a real subset is implemented with explicit exclusions. **Experimental** means
the implementation has not yet had sufficient independent or real-product verification.
**Planned** means no reader. No family is marked fully specification-certified in this release.
Read validation is for the covered grammar only. "Stream" means a public iterator is available,
not that `read()` returns a lazy object.

| Format / versions | Read | Write | Stream | Validation and evidence | Primary spec / limitations |
|---|---|---|---|---|---|
| RINEX OBS 2.x, 3.x, 4.x | Partial | 2.00/2.01/2.10–2.12, 3.00–3.05, 4.00–4.02 (same version) | Yes | Archived 2.10/3.05/4.00 round trips; synthetic 4.02 picosecond round trip | [IGS RINEX](https://files.igs.org/pub/data/format/); corrections remain source metadata |
| RINEX NAV 2.x, 3.x, 4.x | Partial | Same-version | Yes | Archived 2.01/2.10/3.04/4.02 round trips; synthetic 3.05 GLONASS fourth line | [IGS RINEX](https://files.igs.org/pub/data/format/); version-aware named fields (see [models](data_models.md)); positional cells also preserved |
| RINEX MET 2.x, 3.x, 4.x | Partial | Same-version | Yes | BKG 2.00/3.05 and GFZ 4.00 archive round trips | [IGS RINEX](https://files.igs.org/pub/data/format/); additional revisions and sensor fields not exhaustively checked |
| CRINEX 1.0 / 3.0 | Partial | Codec helper | No | Real CRINEX 3 and 2.10 observation round-trip via CRINEX 1 | [RNXCMP](https://terras.gsi.go.jp/ja/crx2rnx.html); optional Hatanaka extra, whole file, RNXCMP 4.1.0 rejects RINEX 4.02 high-precision OBS |
| SP3-a/c/d | Partial | Yes | Yes | Real c/d numeric cross-check and round trips; SP3-a synthetic | [IGS SP3](https://files.igs.org/pub/data/format/); writer requires parsed header/layout, not arbitrary generated orbits |
| CLK 2.00 / 3.00 / 3.02 / 3.04 | Partial | Same-version | Yes | Real CODE 2.00, IGS 3.00, QZSS 3.02 and CODE 3.04 (30 s / 5 s) | [IGS CLK](https://files.igs.org/pub/data/format/); writer keeps source revision, time scale and header; no header synthesis |
| ANTEX 1.4 / 2.0 | Partial | Typed subset | Yes | Real IGS 1.4 and v2 receiver/satellite; CODE/GAIN synthetic | [IGS ANTEX](https://files.igs.org/pub/data/format/); modeled calibration records |
| IONEX 1.0 | Partial | Same-version | Yes | Real CODE TEC/RMS; HEIGHT and missing sentinel tests | [IGS IONEX](https://files.igs.org/pub/data/format/ionex1.pdf); typed satellite and station DCB; no interpolation |
| IGS ERP v2 | Partial | Same-version | Yes | Real archive and independent numeric comparison | [IGS ERP](https://files.igs.org/pub/data/format/erp.txt); IERS EOP is separate |
| SINEX 2.02 | Partial | Typed subset | No | Real IGS20 estimates and PSD | [IERS SINEX](https://www.iers.org/IERS/EN/Organization/AnalysisCoordinator/SinexFormat/sinex.html); unmodeled blocks are raw |
| Bias-SINEX 1.00 | Partial | Yes | No | Real WUM/CAS/CODE write round trips; 33,782 CAS/CODE records also checked independently | [IGS Bias-SINEX](https://files.igs.org/pub/data/format/sinex_bias_100.pdf); OSB/DSB/DCB, no inference of reference conventions or application of discontinuities |
| SINEX_TRO 1.x / 2.00 | Partial | Typed subset | No | Real NGL 1.x zenith and CODE 2.00 zenith/gradients; 2.00 slant synthetic | [IGS SINEX_TRO](https://files.igs.org/pub/data/format/sinex_tro_v2.00.pdf); site/covariance blocks raw |
| Satellite metadata SINEX 1.10 | Partial | Typed subset | No | Real metadata inside 2.02 SINEX envelope | [IGS satellite metadata](https://files.igs.org/pub/station/general/); writes selected typed blocks; opaque blocks preserved |
| GEO SBAS | Experimental | No | Yes | IGS/CNES format example and synthetic structural tests | [IGS GEO SBAS](https://files.igs.org/pub/data/format/geo_sbas.txt); raw payload, no full-day archive regression or navigation solution |
| ORBEX draft 0.09 | Partial | Typed subset | See parser | WUM real daily ATT and synthetic POS/ATT | [NOAA ORBEX](https://geodesy.noaa.gov/pub/ORBEX/ORBEX009.pdf); not every record layout tested on real products |
| IGS SSR v1.0 | Partial | No | Yes | Real CNES 4076: eight IDF001=3 subtypes; additional synthetic payloads | [IGS SSR](https://files.igs.org/pub/data/format/igs_ssr_v1.pdf); see [message coverage](rtcm.md) |
| RTCM 3/MSM1–7/RTCM SSR | Partial | No | Yes | Real RTCM3 transport and some native station records compared | [RTCM](https://www.rtcm.org/); 1005/1006/4076 native, optional adapter for many bodies, coverage by ID in [message coverage](rtcm.md) |
| RTCM 2.x | Partial | No | Yes | Real stream in recovery mode; strict parity and synthetic checks | [RTCM](https://www.rtcm.org/); 1/3/9 native, others raw |
| BINEX | Experimental | No | Yes | GSI receiver capture plus synthetic endian/CRC fixtures | [EarthScope BINEX](https://www.unavco.org/data/gps-gnss/data-formats/binex/binex.html); forward regular CRC records, selected prefixes; observation/navigation bodies raw |
| NMEA 0183 | Partial | No | Yes | RMC/GGA positioning output and synthetic checksum/navigation fixtures | [NMEA](https://www.nmea.org/); GGA/GLL/GSA/GSV/RMC/VTG/ZDA subset, no proprietary payload semantics |
| IGS site log v2.0 | Partial | No | No | Four real station logs | [IGS site log instructions](https://files.igs.org/pub/station/general/sitelog_instr_v2.0.txt); no station DB reconciliation |
| GeodesyML XML | Experimental | No | No | Official MOBS 0.5 example; optional caller-supplied XSD | [GeodesyML](https://github.com/International-GNSS-Service/GeodesyML); external entities disabled, no embedded schema bundle |
| IGS SUM v2.0 | Partial | No | No | Real final orbit weekly summary | [IGS product reports](https://files.igs.org/pub/mail/igsreport/); raw quantitative tables with parsed report structure |
| JSON/YAML product metadata | Partial | No | No | Real IGS Network JSON and NOAA CORS catalogue YAML; malformed cases synthetic | Generic JSON/YAML, not domain schema validation; optional PyYAML for YAML |
| IGS v2.2 filename / legacy week-day | Partial | No | N/A | Actual-style agency names and station, nominal cadence, date validation | [IGS v2.2 names](https://files.igs.org/pub/resource/guidelines/Guidelines_for_Long_Product_Filenames_in_the_IGS_v2.2_EN.pdf); does not validate every catalog code combination; legacy not all campaigns |
| BLQ | Partial | No | See parser | Onsala official sample and synthetic cases | [Onsala ocean loading](https://holt.oso.chalmers.se/loading/); coefficients, no tide computation |
| VMF1 / VMF3 | Partial | No | See parser | Real VMF1/VMF3 grids; VMF3 station synthetic | [TU Wien products](https://vmf.geo.tuwien.ac.at/products.html); not all grid/station variants |
| GPT2w / GPT3 | Partial | No | See parser | Genuine 64,800/2,592-node grids | [TU Wien products](https://vmf.geo.tuwien.ac.at/products.html); reader, not atmosphere evaluation |
| IERS C04 / Bulletin A finals variants | Partial | No | See parser | Genuine C04 and finals2000A | [IERS C04](https://datacenter.iers.org/products/eop/long-term/c04_operational/) · [USNO finals](https://maia.usno.navy.mil/ser7/readme.finals2000A); no prose bulletin parser |
| Leap-seconds.list | Partial | No | N/A | Known independent transition and epoch anchors | [IANA tzdata](https://data.iana.org/time-zones/tzdb/leap-seconds.list); caller supplies current table, no network on import |
| UBX, SBF, NovAtel OEM, Trimble RT17 | Planned | No | No | None | Optional receiver extensions; no generic signatures that imply support |

Use `gnssio.write()` for the registered writers. **Typed subset** means supported
scientific records are generated from fields; unmodeled extensions may be retained
as opaque data. The Hatanaka codec helper is `compress_crinex` in
`pygnss.gnssio.formats.rinex`.
