# Stream binary corrections

```python
from pygnss.gnssio import iter_records
for message in iter_records("receiver.rtcm3", format="rtcm3", use_pyrtcm=False):
    print(message)
```
