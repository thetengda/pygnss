# pygnss.gsdcgo

GSDC positioning application for the datasets read by
[gsdcio](../gsdcio/index.md). This package is an importable scaffold; it does
not yet produce a position or trajectory.

| Package | Responsibility |
| --- | --- |
| `gsdcio` | Read native GSDC files and discover runs by drive and phone. |
| `gnssio` | Read standard GNSS files such as RINEX and precise products when needed. |
| `frontend` | Model the observations and apply physical corrections. |
| `backend` | Estimate states using the selected numerical solver. |
| `gsdcgo` | Select inputs, coordinate per-trip or batch runs, and export and evaluate trajectories. |

An initial milestone is one complete training trip: read the measurements,
produce a trajectory with an explicitly selected method, and compare the
trajectory to ground truth at matched epochs. Ground truth belongs to the
evaluation step, not to the solver inputs.

Use the existing uv environment for development without solver dependencies,
or the [locked Windows backend environment](../../environments/backend-win/pixi.toml)
when running GTSAM or FilterPy. Importing `gsdcgo` does not load either solver.
