# gnssio

A native Python I/O layer for GNSS scientific products. Install with `uv sync`;
for the optional codecs and metadata engines, use `uv sync --all-extras --no-extra backend`.

```python
from pygnss import gnssio

info = gnssio.inspect("example.sp3.gz")
print(info.format, info.version, info.compression, info.time_range)
product = gnssio.read("example.sp3.gz")
gnssio.write(product, "copy.sp3", format="sp3")
report = gnssio.validate("station.rnx")
print(report.is_valid, report.errors, report.warnings)
for record in gnssio.iter_records("station.rnx"):
    print(record)
```

- [Architecture](architecture.md)
- [Format and version coverage](supported_formats.md)
- [API reference](api_reference.md)
- [Models and units](data_models.md)
- [Time systems](time_systems.md)
- [Compression](compression.md)
- [Validation](validation.md)
- [Testing and source provenance](testing.md)
- [Examples](examples/automatic_detection.md)
