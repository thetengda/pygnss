# RTCM and BINEX coverage

- **RTCM3 native:** synchronization, length, CRC24Q and frame recovery; ITRF/coordinates/height
  for 1005 and 1006; IGS SSR 4076 separately identified, with typed headers and supported
  constellation/subtype orbit, clock, combined, code/phase-bias, high-rate clock and URA fields.
  Unrecognized messages are returned with their transport payload, never marked decoded.
- **Optional backend:** install `pygnss[rtcm]` for the `pyrtcm` field dictionary. Its own
  message definitions cover station, ephemeris, legacy observations, MSM and RTCM SSR subsets.
  Use `use_pyrtcm=False` to request only native payload decoding. See the adapter/module
  definitions for supported message IDs. This is not blanket RTCM 3 or 4076 coverage.
- **RTCM2 native:** 6-of-8 word framing and parity; payload fields for messages 1, 3 and 9.
  Other message IDs are preserved raw.
- **BINEX:** regular forward records, selected metadata/time prefixes and CRC verification.
  No reverse/enhanced framing or full high-volume observation/ephemeris decoding.
- Set `strict=False` for parsers with documented recovery behavior; recovery diagnostics
  must be reviewed rather than interpreted as valid decoded measurements.

On real captures: 429 RTCM3 frames, with 19 station records matching an independent
parser to 1e-9 m, plus 410 adapter records; a second receiver capture provided 1,143 adapter
records and two transport diagnostics. The MADOCA capture had 6,918 frames, including 6,204
adapter records and 714 retained raw draft phase-bias/related messages (IDs 1265–1268 and
1270). A real RTCM2 capture recovered 1,706 frames in non-strict mode, 203 decoded and 1,503
raw; strict mode reports a parity error on that capture.


## IGS 4076 subtype matrix

| System | Orbit / clock / combined / high-rate / code bias / phase bias / URA |
|---|---|
| GPS | IM021–027 |
| GLONASS | IM041–047 |
| Galileo | IM061–067 |
| QZSS | IM081–087 |
| BeiDou | IM101–107 |
| SBAS | IM121–127 |
| Global ionosphere | IM201 VTEC spherical harmonics |

The optional compatibility path for version indicator 0 is experimental.
Version indicator 3 is accepted only for IM023/025/043/045/063/065/103/201,
checked against a real CNES stream. IDF001 is specific to each subtype.
Other indicator-3 layouts remain unsupported. For the installed optional pyrtcm adapter, the explicit per-ID dictionary is available below; native implementations always take precedence for 1005, 1006 and 4076.

```python
from pyrtcm import RTCM_PAYLOADS_GET, RTCM_PAYLOADS_GET_MSM

print(sorted(set(RTCM_PAYLOADS_GET) | set(RTCM_PAYLOADS_GET_MSM)))
```
