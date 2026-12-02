# Read Bias-SINEX

```python
from pygnss.gnssio import BiasSinexReader
biases = BiasSinexReader.read("product.bia.gz")
print(biases.records[0])
```
