# pygnss

Scientific GNSS data input and output for Python. This project is developed and tested
using native Windows Python managed by uv.

```powershell
uv sync
uv run pytest
uv build
```

Pytest uses four workers by default. Run `uv run pytest -n 0` for a serial run.

See [gnssio documentation](docs/gnssio/index.md) and its coverage matrix for supported
versions and limits. See [gsdcio documentation](docs/gsdcio/index.md) for Google
Smartphone Decimeter Challenge tables, logs and trip discovery. No positioning
solver is included.
