# Scientific models and units

Models use typed records and tuples rather than requiring a DataFrame. Original metadata,
time-system labels, and unknown blocks/fields are retained where the parser supports them.
`None` means absent/missing; a numerical zero is not implicitly a missing observation.

| Quantity | Representation |
|---|---|
| Time | `Epoch`: calendar label, `Decimal` seconds and explicit scale |
| RINEX | Native satellite/observation IDs, pseudorange in m, phase in cycles, Doppler in Hz, SNR per source; LLI and signal strength digits separate |
| SP3 | Source positions km, velocity dm/s, clock µs, clock rate from SP3 scale; explicit SI properties on record types |
| CLK | Clock bias in seconds, rate/acceleration and uncertainties in corresponding SI units |
| ANTEX | PCO and PCV in mm; zenith and azimuth in degrees |
| IONEX | TEC/RMS after exponent rescaling in TECU; HEIGHT offsets in km relative to HGT1; 9999 becomes missing |
| BIA | Source units, observable IDs, time scale, validity endpoints as declared by the product; no automatic sign or datum changes |
| ERP/IERS | Product-specific source fields and typed convenience properties; consult reader docstrings for arcseconds vs microarcseconds and calendar units |
| NMEA | Decimal degrees, mean-sea-level altitude and geoid separation in m; speed values carry explicit units |

Use `pygnss.gnssio.utils.convert_units(value, "km", "m")` for compatible physical units.
No implicit conversion between frames, phase cycles and range, or analysis-center bias datums.
For now, typed records are intentionally format-specific; there is no unified orbit propagator
or harmonized navigation schema.
