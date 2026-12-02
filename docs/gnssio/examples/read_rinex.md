# Read and stream RINEX

```python
from pygnss.gnssio import RinexReader, iter_records
rnx = RinexReader.read("station.rnx.gz")
print(rnx.header, len(rnx.observations))
for epoch in iter_records("station.rnx.gz"):
    print(epoch)
```
