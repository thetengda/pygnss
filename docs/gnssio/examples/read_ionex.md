# Read IONEX

```python
from pygnss.gnssio import IonexReader, iter_records
print(IonexReader.read("map.inx.gz").header)
for grid in iter_records("map.inx.gz"):
    print(grid)
```
