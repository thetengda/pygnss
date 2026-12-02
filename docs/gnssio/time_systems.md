# Time systems

Calendar epochs preserve sub-nanosecond labels as Decimal and are tagged with the file's scale.
Unknown stays unknown; parsers do not silently re-label it as GPS. SINEX/BIA day-of-year is
one-based and its all-zero open endpoint is handled separately. Week/time-of-week uses full
weeks, not rolled-over truncated broadcast counters.

```python
from pygnss.gnssio import Epoch, LeapSecondTable, TimeSystem

leaps = LeapSecondTable.read("leap-seconds.list")
gps = Epoch(2017, 1, 1, 0, 0, "18", TimeSystem.GPS)
utc = leaps.convert(gps, TimeSystem.UTC)
assert utc == Epoch(2017, 1, 1, 0, 0, 0, TimeSystem.UTC)
```

Use a current IETF/IANA/NIST table for UTC conversion. Expired tables are rejected for UTC
epochs at or after expiry. Nominal GPS/GST/QZS/IRN are aligned for date labels; BDT is 14 s
behind GPS. The GLO tag denotes UTC(SU)-style calendar labels in this API. A raw GLONASS
broadcast time-of-day reported in UTC(SU)+3h must be transformed at that message boundary.
UTC(SU)−UTC and broadcast intersystem offsets are not inferred or estimated. Leap instants
have a 23:59:60 label. JD/MJD helpers are same-scale calendar conversions, not a substitute
for leap-aware comparisons; use `LeapSecondTable.instant` for that purpose.
