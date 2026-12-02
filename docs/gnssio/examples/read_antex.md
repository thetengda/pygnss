# Read ANTEX

```python
from pygnss.gnssio import AntexReader, inspect
print(inspect("igs20.atx").metadata["header"])
calibrations = AntexReader.read("igs20.atx")
```
