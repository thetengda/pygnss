# Read CLK

```python
from pygnss.gnssio import ClockReader
clock = ClockReader.read("satellite.clk.gz")
print(clock.records[0].bias_s)
```
