# Automatic detection

```python
from pygnss import gnssio
print(gnssio.supported_formats())
print(gnssio.inspect("orbit.sp3.gz"))
print(gnssio.validate("station.rnx", format="rinex"))
```
