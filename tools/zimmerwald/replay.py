"""Replay the Zimmerwald GPS L1 controls, optionally including integer fixing."""

import argparse
import csv
from collections import Counter
from dataclasses import replace
from math import cos, hypot, radians, sin, sqrt
from pathlib import Path
from statistics import mean, quantiles

from pygnss.rtk import CodeConfig, FixConfig
from pygnss.rtk.engine import solve_code_epoch
from pygnss.rtk.rinex import _epoch_links
from pygnss.rtk.static_fixed import StaticFixed
from pygnss.rtk.static_float import StaticFloat

ROOT = Path(__file__).resolve().parents[2]
BASE = (4331297.348, 567555.639, 4633133.728)
TRUTH = (4331300.160, 567537.081, 4633133.510)
LAT = radians(46 + 52 / 60 + 37.526842 / 3600)
LON = radians(7 + 27 / 60 + 54.097423 / 3600)
FILES = (
    "ZIM200CHE_R_20250010000_01D_30S_MO.crx.gz",
    "ZIMM00CHE_R_20250010000_01D_30S_GO.crx.gz",
    "BRDC00IGS_R_20250010000_01D_MN.rnx.gz",
)
LABELS = ("Independent code", "Forward static code", "Forward static float")
POSITION_FILES = ("positions.csv", "static_code_positions.csv", "float_positions.csv")


def _enu(position):
    """Rotate estimated minus reference ECEF XYZ into ENU, all in meters.

    For geodetic lat and lon in radians, let dx,dy,dz = estimated - surveyed,
    z_h = cos(lon)*dx + sin(lon)*dy. E = -sin(lon)*dx + cos(lon)*dy,
    N = -sin(lat)*z_h + cos(lat)*dz, U = cos(lat)*z_h + sin(lat)*dz.
    """
    dx, dy, dz = (x - ref for x, ref in zip(position, TRUTH, strict=True))
    z_h = cos(LON) * dx + sin(LON) * dy
    return (
        -sin(LON) * dx + cos(LON) * dy,
        -sin(LAT) * z_h + cos(LAT) * dz,
        cos(LAT) * z_h + sin(LAT) * dz,
    )


def _rms(values):
    """Compute sqrt(mean(v_i^2)) in the input unit."""
    return sqrt(mean(v * v for v in values))


def _metrics(rows):
    """Compute signed ENU means, RMS values and the inclusive horizontal P95.

    Errors are in meters: h_i = hypot(E_i, N_i), d_i = hypot(E_i, N_i, U_i).
    RMS(a) = sqrt(mean(a_i^2)); P95 linearly interpolates the sorted h_i at
    zero-indexed rank (n-1)*0.95. Return all metrics in millimeters.
    """
    axes = tuple(zip(*(row[2:] for row in rows), strict=True))
    horizontal = [hypot(e, n) for e, n, _ in zip(*axes, strict=True)]
    spatial = [hypot(*xyz) for xyz in zip(*axes, strict=True)]
    return {
        "mean_enu_mm": [round(mean(a) * 1000, 3) for a in axes],
        "rms_enu_mm": [round(_rms(a) * 1000, 3) for a in axes],
        "h_rms_mm": round(_rms(horizontal) * 1000, 3),
        "3d_rms_mm": round(_rms(spatial) * 1000, 3),
        "h_p95_mm": round(quantiles(horizontal, n=100, method="inclusive")[94] * 1000, 3),
    }


def _write(path, header, rows):
    with path.open("w", newline="", encoding="ascii") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def main():
    """Use the archived reference day to reproduce the alignment and statistics."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir", type=Path, default=ROOT / "tests/data/archives/rtk-zimmerwald"
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    fix_mode = parser.add_mutually_exclusive_group()
    fix_mode.add_argument("--integer-fix", action="store_true")
    fix_mode.add_argument("--partial-fix", action="store_true")
    args = parser.parse_args()
    files = [args.data_dir / name for name in FILES]
    if missing := [p for p in files if not p.is_file()]:
        parser.error(f"missing Zimmerwald input: {missing[0]}")
    code_only = StaticFloat(BASE)
    fixing = args.integer_fix or args.partial_fix
    float_solver = (
        StaticFixed(BASE, fix=FixConfig(partial=args.partial_fix)) if fixing else StaticFloat(BASE)
    )
    fixed_positions, decisions = [], []
    positions = ([], [], [])
    residuals = []
    for rover, links, reset in _epoch_links(*files, BASE, BASE, CodeConfig(), phase_sigma=0.005):
        epoch = rover.epoch
        sec = epoch.hour * 3600 + epoch.minute * 60 + epoch.second
        independent = solve_code_epoch(
            epoch, (link.code for link in links), base_ecef=BASE, initial_ecef=BASE
        )
        code = code_only.step(epoch, (replace(link, phase_sd_m=None) for link in links))
        result = float_solver.step(epoch, links, reset=reset)
        if fixing:
            floating = result.float_solution
            selected = result.solution
            fixed_positions.append((float(sec), selected.status, *_enu(selected.ecef_m)))
            decisions.append(
                (
                    float(sec),
                    result.ar_status,
                    result.ratio,
                    selected.reference_satellite,
                    len(result.integer_ambiguities),
                    result.integer_reference_satellite,
                )
            )
        else:
            floating = result
        for rows, estimate, expected in zip(
            positions,
            (independent, code, floating),
            ("code_dd", "code_update", "float"),
            strict=True,
        ):
            if estimate.ecef_m is None or estimate.status != expected:
                raise RuntimeError(f"unexpected {estimate.status} at {epoch}")
            rows.append((float(sec), estimate.status, *_enu(estimate.ecef_m)))
        residuals.extend(
            (float(sec), v.satellite, floating.reference_satellite, v.residual_m)
            for v in floating.phase_residuals
        )
    if [row[0] for row in positions[0]] != list(range(0, 86400, 30)) or not residuals:
        raise RuntimeError("the expected full reference day or phase residuals are missing")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for label, filename, rows in zip(LABELS, POSITION_FILES, positions, strict=True):
        _write(args.output_dir / filename, ("gpst_sod", "status", "E", "N", "U"), rows)
        print(label, len(rows), _metrics(rows))
        print(" after 15 min:", _metrics(rows[30:]))
    _write(
        args.output_dir / "float_phase_residuals.csv",
        ("gpst_sod", "target", "reference", "residual_m"),
        residuals,
    )
    if fixing:
        _write(
            args.output_dir / "fixed_positions.csv",
            ("gpst_sod", "status", "E", "N", "U"),
            fixed_positions,
        )
        _write(
            args.output_dir / "integer_decisions.csv",
            ("gpst_sod", "ar_status", "ratio", "reference", "n_dd_fixed", "integer_reference"),
            decisions,
        )
        accepted = [
            i for i, row in enumerate(fixed_positions) if row[1] in ("fixed", "partial_fixed")
        ]
        print("AR decisions:", Counter(row[1] for row in decisions))
        print("Selected statuses:", Counter(row[1] for row in fixed_positions))
        print("Fixed:", len(accepted), "/", len(fixed_positions))
        print("Selected outputs:", _metrics(fixed_positions))
        if len(accepted) >= 2:
            print("First fix GPST s:", fixed_positions[accepted[0]][0])
            print("Fixed epochs:", _metrics([fixed_positions[i] for i in accepted]))
            print("Float on fixed epochs:", _metrics([positions[2][i] for i in accepted]))
            print("Max fixed 3D mm:", max(hypot(*fixed_positions[i][2:]) for i in accepted) * 1000)
    peak = max(residuals, key=lambda r: abs(r[-1]))
    print("Carrier residuals:", len(residuals), "RMS mm:", _rms(r[-1] for r in residuals) * 1000)
    print("Peak carrier residual (GPST s, target, reference, m):", peak)


if __name__ == "__main__":
    main()
