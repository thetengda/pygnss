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

Reserved subpackages (no implementations yet):

- `pygnss.frontend`: GNSS observation models and physical corrections.
- `pygnss.backend`: numerical estimation and external solver adapters.
- [`pygnss.rtk`](docs/rtk/index.md): receiver-independent relative positioning workflows.
- [`pygnss.gsdcgo`](docs/gsdcgo/index.md): GSDC positioning workflows.

The optional `backend` extra declares FilterPy and GTSAM 4.3 or newer. On a
platform with a compatible GTSAM distribution, install it with
`uv sync --extra backend`. Neither dependency is required by the base package.

On native Windows, GTSAM 4.3.0 has no PyPI wheel. Use the locked Pixi
environment in [environments/backend-win](environments/backend-win/pixi.toml).
It uses conda-forge Windows x64 packages and stays separate from the uv `.venv`.
From the repository root:

~~~powershell
pixi install --locked --manifest-path environments/backend-win/pixi.toml
pixi run --locked --manifest-path environments/backend-win/pixi.toml -- python -c "import gtsam, filterpy"
~~~

For Windows GNSS I/O development, use `uv sync --all-extras --no-extra backend`.
