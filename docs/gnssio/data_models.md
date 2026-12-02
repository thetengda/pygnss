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

## RINEX 4 navigation fields

```python
from pygnss import gnssio

for record in gnssio.iter_records("broadcast.rnx"):
    fields = {field.name: field for field in record.named_fields}
    if "toe" in fields:
        print(record.satellite, fields["toe"].value, fields["toe"].unit)
```

`NavigationRecord.named_fields` follows the layouts in
[RINEX 4.02 Appendix A](https://files.igs.org/pub/data/format/rinex_4.02.pdf#page=78).
Each field has a name, a value (including `None` for missing values), and
its source unit or `None` for codes, masks, text and dimensionless numbers.
No unit conversion, time conversion, broadcast bit-field expansion, or model
evaluation is performed. The positions and numeric values in the original
`clock_fields` and `orbit_lines` and the text in `raw_lines` are unchanged.

Named EPH layouts cover GPS/QZSS LNAV, CNAV and CNV2; Galileo INAV and FNAV;
GLONASS FDMA, L1OC and L3OC; BeiDou D1, D2 and CNV1/2/3; NavIC LNAV and
L1NV; and SBAS. Known STO/EOP and Klobuchar, NeQuick, BDGIM and GLONASS LXOC ION
layouts are also named. GPS CNV2, GLONASS L1OC/L3OC and NavIC L1NV ephemerides,
and GLONASS LXOC ionosphere coefficients are not present in the current mixed real archive.

Legacy navigation records expose their source revision as `rinex_version` and leave
`message_type` and `subtype` unset. RINEX 2.x names GPS, GLONASS and the published
2.10/2.11 SBAS layouts, plus the 2.12 Galileo and QZSS extension layouts. RINEX 3.x
names GPS, Galileo, GLONASS, BeiDou, QZSS, SBAS and NavIC where supported by the
source revision. GPS fit interval is not named before 2.10. GLONASS 3.05 adds status
flags, group delay difference, accuracy index and health flags. Dashes/spares and
unverified legacy extensions are never assigned a meaning.
Unknown layouts and incompatible row counts return an empty named view.

See the IGS [RINEX 2.00](https://files.igs.org/pub/data/format/rinex2.txt),
[RINEX 2.10 announcement](https://lists.igs.org/pipermail/igsmail/1999/003736.html),
[RINEX 2.11](https://files.igs.org/pub/data/format/rinex211.txt), and
[RINEX 3.05 appendix](https://files.igs.org/pub/data/format/rinex305.pdf#page=69);
for the 2.12 extensions see the [JAXA layout, tables A20/A22](https://www.yumpu.com/en/document/view/24452965/rinex-212-qzss-extention).
