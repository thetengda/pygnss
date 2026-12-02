"""GPS L1 code double-difference regression on an independent surveyed baseline."""

from math import cos, isfinite, radians, sin, sqrt
from statistics import mean

import pytest

from pygnss.gnssio import Epoch, TimeSystem
from pygnss.rtk import FixConfig, run_rinex, run_static_fixed, run_static_float

# Antenna reference points in CHTRF/ETRF93, published by swisstopo:
# https://pnac.swisstopo.admin.ch/pages/en/zimm.html
# https://pnac.swisstopo.admin.ch/pages/en/zim2.html
BASE = (4331297.348, 567555.639, 4633133.728)
ROVER = (4331300.160, 567537.081, 4633133.510)
LAT = radians(46 + 52 / 60 + 37.526842 / 3600)
LON = radians(7 + 27 / 60 + 54.097423 / 3600)


def _enu(xyz):
    """Rotate ECEF error into ENU about the published rover antenna coordinates.

    t = cos(lon)*dx + sin(lon)*dy, E = -sin(lon)*dx + cos(lon)*dy,
    N = -sin(lat)*t + cos(lat)*dz, U = cos(lat)*t + sin(lat)*dz.
    Angles are radians; input XYZ and output E/N/U are in meters.
    """
    dx, dy, dz = (x - ref for x, ref in zip(xyz, ROVER, strict=True))
    t = cos(LON) * dx + sin(LON) * dy
    return (
        -sin(LON) * dx + cos(LON) * dy,
        -sin(LAT) * t + cos(LAT) * dz,
        cos(LAT) * t + sin(LAT) * dz,
    )


def test_zimmerwald_gps_l1_code_short_baseline(archived):
    """Solve the entire real 30 s day without using rover truth as an initial position."""
    rover = archived("rtk-zimmerwald/ZIM200CHE_R_20250010000_01D_30S_MO.crx.gz")
    base = archived("rtk-zimmerwald/ZIMM00CHE_R_20250010000_01D_30S_GO.crx.gz")
    nav = archived("rtk-zimmerwald/BRDC00IGS_R_20250010000_01D_MN.rnx.gz")
    pytest.importorskip("hatanaka")
    results = run_rinex(rover, base, nav, base_ecef=BASE)

    expected = [
        Epoch(2025, 1, 1, t // 3600, t % 3600 // 60, t % 60, TimeSystem.GPS)
        for t in range(0, 86400, 30)
    ]
    assert [result.epoch for result in results] == expected
    errors = []
    residuals = []
    for result in results:
        assert result.status == "code_dd", result.epoch
        assert result.ecef_m is not None
        assert all(isfinite(value) for value in result.ecef_m)
        errors.append(_enu(result.ecef_m))
        assert result.reference_satellite in result.satellites
        assert {row.satellite for row in result.residuals} == set(result.satellites) - {
            result.reference_satellite
        }
        assert len(result.residuals) == len(result.satellites) - 1 >= 3
        for row in result.residuals:
            assert row.residual_m == pytest.approx(row.observed_m - row.modeled_m, abs=1e-9)
            residuals.append(row.residual_m)

    # Rounded release guards leave margin around observed performance
    # (E/N/U 0.082/0.098/0.187 m; DD residual RMS 0.146 m).
    e_rms = sqrt(mean(e**2 for e, _, _ in errors))
    n_rms = sqrt(mean(n**2 for _, n, _ in errors))
    u_rms = sqrt(mean(u**2 for _, _, u in errors))
    assert (e_rms, n_rms, u_rms) == pytest.approx((0.082, 0.098, 0.187), abs=0.04)
    assert sqrt(e_rms**2 + n_rms**2) < 0.16
    assert sqrt(e_rms**2 + n_rms**2 + u_rms**2) < 0.28
    assert all(isfinite(v) for v in residuals)
    assert sqrt(mean(v**2 for v in residuals)) < 0.20
    assert max(abs(v) for v in residuals) < 2.50


def test_zimmerwald_gps_l1_static_float(archived):
    """Verify a complete forward-only C1C/L1C replay with surveyed XYZ and no integer constraint."""
    rover = archived("rtk-zimmerwald/ZIM200CHE_R_20250010000_01D_30S_MO.crx.gz")
    base = archived("rtk-zimmerwald/ZIMM00CHE_R_20250010000_01D_30S_GO.crx.gz")
    nav = archived("rtk-zimmerwald/BRDC00IGS_R_20250010000_01D_MN.rnx.gz")
    pytest.importorskip("hatanaka")
    results = run_static_float(rover, base, nav, base_ecef=BASE)
    expected = [
        Epoch(2025, 1, 1, t // 3600, t % 3600 // 60, t % 60, TimeSystem.GPS)
        for t in range(0, 86400, 30)
    ]
    assert [result.epoch for result in results] == expected
    assert all(result.status == "float" and result.ecef_m is not None for result in results)
    assert len({result.reference_satellite for result in results}) >= 2
    assert any(reason == "lli" for result in results for _, reason in result.new_arcs)

    errors = [_enu(result.ecef_m) for result in results]
    pos_3d_rms = sqrt(mean(e * e + n * n + u * u for e, n, u in errors))
    assert pos_3d_rms < 0.025
    assert sqrt(mean(e * e + n * n + u * u for e, n, u in errors[30:])) < 0.012
    residuals = [row.residual_m for result in results for row in result.phase_residuals]
    assert len(residuals) >= len(results) * 3
    assert sqrt(mean(value * value for value in residuals)) < 0.008


def test_zimmerwald_gps_l1_static_fixed(archived):
    """Check availability, startup and same-epoch position accuracy against a survey."""
    rover = archived("rtk-zimmerwald/ZIM200CHE_R_20250010000_01D_30S_MO.crx.gz")
    base = archived("rtk-zimmerwald/ZIMM00CHE_R_20250010000_01D_30S_GO.crx.gz")
    nav = archived("rtk-zimmerwald/BRDC00IGS_R_20250010000_01D_MN.rnx.gz")
    pytest.importorskip("hatanaka")
    results = run_static_fixed(rover, base, nav, base_ecef=BASE)
    assert len(results) == 2880
    fixed = [r for r in results if r.solution.status == "fixed"]
    assert len(fixed) / len(results) > 0.90
    assert fixed[0].solution.epoch == Epoch(2025, 1, 1, 0, 21, 0, TimeSystem.GPS)
    assert all(r.solution == r.float_solution for r in results if r.ar_status != "accepted")
    assert any(r.ar_status == "arc_age" and r.solution.new_arcs for r in results[43:])
    errors = [sum(v * v for v in _enu(r.solution.ecef_m)) for r in fixed]
    control = [sum(v * v for v in _enu(r.float_solution.ecef_m)) for r in fixed]
    assert mean(errors) < mean(control)
    assert sqrt(max(errors)) < 0.012


def test_zimmerwald_gps_l1_static_partial_fix(archived):
    """Check PAR recovers missed epochs without changing full fixes or float states."""
    rover = archived("rtk-zimmerwald/ZIM200CHE_R_20250010000_01D_30S_MO.crx.gz")
    base = archived("rtk-zimmerwald/ZIMM00CHE_R_20250010000_01D_30S_GO.crx.gz")
    nav = archived("rtk-zimmerwald/BRDC00IGS_R_20250010000_01D_MN.rnx.gz")
    pytest.importorskip("hatanaka")
    full = run_static_fixed(rover, base, nav, base_ecef=BASE)
    par = run_static_fixed(rover, base, nav, base_ecef=BASE, fix=FixConfig(partial=True))
    assert len(full) == len(par) == 2880
    assert [r.float_solution for r in full] == [r.float_solution for r in par]
    recovered = []
    for f, p in zip(full, par, strict=True):
        if f.solution.status == "fixed":
            assert p == f
        if p.solution.status == "partial_fixed":
            assert f.solution.status == "float"
            assert 4 <= len(p.integer_ambiguities) < len(p.solution.phase_satellites) - 1
            recovered.append((f, p))
    assert recovered[0][1].solution.epoch == Epoch(2025, 1, 1, 0, 14, 0, TimeSystem.GPS)
    assert sum(f.ar_status == "arc_age" for f, p in recovered) >= 140
    fixed_errors = [sum(v * v for v in _enu(p.solution.ecef_m)) for f, p in recovered]
    float_errors = [sum(v * v for v in _enu(f.solution.ecef_m)) for f, p in recovered]
    assert mean(fixed_errors) < mean(float_errors)
    assert sqrt(max(fixed_errors)) < 0.025
