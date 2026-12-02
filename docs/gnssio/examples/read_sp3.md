# Read and write SP3

```python
from pygnss.gnssio import Sp3Reader, inspect, write
print(inspect("orbit.sp3.gz").time_range)
orbit = Sp3Reader.read("orbit.sp3.gz")
write(orbit, "copy.sp3", format="sp3")
```
