from math import cos, dist, sin, sqrt

import pytest

from pygnss.gnssio import Epoch, TimeSystem
from pygnss.rtk import run_rinex
from pygnss.rtk.engine import CodeLink, solve_code_epoch

BASE = (6378137.0, 0.0, 0.0)
ROVER = (6378150.0, 40.0, -16.0)
TIME = Epoch(2025, 1, 1, 0, 0, 0, TimeSystem.GPS)
SAT = (
    (26500000.0, 1000000.0, 3000000.0),
    (20000000.0, 16000000.0, -5000000.0),
    (22000000.0, -13000000.0, 7000000.0),
    (19000000.0, -4000000.0, -17000000.0),
    (16000000.0, 7000000.0, 19000000.0),
)


def modeled_range(receiver, satellite):
    x, y, _ = receiver
    sx, sy, _ = satellite
    return dist(receiver, satellite) + 7.2921151467e-5 / 299792458 * (sx * y - sy * x)


def links(coords=SAT):
    result = []
    for i, sv in enumerate(coords, 1):
        # Emulate a distinct satellite bias and a common bias in each receiver.
        result.append(
            CodeLink(
                f"G{i:02}",
                sv,
                sv,
                modeled_range(ROVER, sv) + 14000.0 - i * 110.0,
                modeled_range(BASE, sv) + 8000.0 - i * 110.0,
                i * 1.0,
            )
        )
    return result


def test_code_only_epoch_recovers_baseline_and_preserves_reference_covariance():
    sol = solve_code_epoch(TIME, links(), base_ecef=BASE, initial_ecef=BASE)
    assert sol.status == "code_dd"
    assert sol.ecef_m == pytest.approx(ROVER, rel=0, abs=1e-5)
    assert sol.reference_satellite == "G01"
    assert sol.dd_covariance_m2[0] == (3.0, 1.0, 1.0, 1.0)
    assert max(abs(row.residual_m) for row in sol.residuals) < 1e-6


def test_degenerate_geometry_is_not_a_solution():
    sol = solve_code_epoch(TIME, links((SAT[0],) * 5), base_ecef=BASE, initial_ecef=BASE)
    assert sol.status == "weak_geometry"
    assert sol.ecef_m is None


def test_too_few_common_links_is_not_a_solution():
    sol = solve_code_epoch(TIME, links(SAT[:3]), base_ecef=BASE, initial_ecef=BASE)
    assert sol.status == "insufficient_satellites"
    assert sol.ecef_m is None


def _header(payload, label):
    return f"{payload:<60}{label}\n"


def _number(value):
    return f"{value:19.12E}".replace("E", "D")


def _circular_codes(receiver, argument, node, inc, clock):
    # Independent circular-orbit case. The phase and node are referenced to
    # midnight, 30 s after the preceding observation in the test.
    radius = 26_560_000.0
    n = sqrt(3.986005e14 / radius**3)
    omega_e = 7.2921151467e-5
    c = 299792458.0
    code = 24e6
    for _ in range(5):
        dt = -code / c - clock
        u = argument + n * dt
        o = node - omega_e * dt
        exact = (
            radius * (cos(o) * cos(u) - sin(o) * sin(u) * cos(inc)),
            radius * (sin(o) * cos(u) + cos(o) * sin(u) * cos(inc)),
            radius * sin(u) * sin(inc),
        )
        code = modeled_range(receiver, exact) - c * clock
    return code


def test_rinex_positioning_pairs_only_exact_gpst_epochs(tmp_path):
    _, tow = TIME.to_week_tow()
    week, _ = TIME.to_week_tow()
    arcs = [
        (0.0, 0.0, 0.95),
        (0.6, 0.38, 1.01),
        (-0.48, 0.61, 0.94),
        (0.85, -0.68, 1.02),
        (-0.93, -0.47, 0.98),
    ]
    nav = _header(f"{3.04:9.2f}{'':11}N{'':19}G", "RINEX VERSION / TYPE")
    nav += _header("", "END OF HEADER")
    for i, (argument, node, inc) in enumerate(arcs, 1):
        clock = i * 1e-6
        nav += f"G{i:02} 2025 01 01 00 00 00" + "".join(map(_number, (clock, 0, 0))) + "\n"
        rows = (
            (1, 0, 0, argument),
            (0, 0, 0, sqrt(26_560_000.0)),
            (float(tow), 0, node + 7.2921151467e-5 * float(tow), 0),
            (inc, 0, 0, 0),
            (0, 0, week, 0),
            (2, 0, 0, 1),
            (float(tow) - 30, 4, 0, 0),
        )
        nav += "".join("    " + "".join(map(_number, row)) + "\n" for row in rows)
    nav_path = tmp_path / "gps.nav"
    nav_path.write_text(nav, encoding="ascii")

    paths = []
    for name, position in (("rover", ROVER), ("base", BASE)):
        obs = _header(f"{3.04:9.2f}{'':11}O{'':19}G", "RINEX VERSION / TYPE")
        obs += _header("G    1 C1C", "SYS / # / OBS TYPES")
        obs += _header("", "END OF HEADER")
        for second in (0, 30) if name == "rover" else (0,):
            obs += f"> 2025 01 01 00 00 {second:10.7f}  0{len(arcs):3d}\n"
            for i, args in enumerate(arcs, 1):
                code = _circular_codes(position, *args, i * 1e-6)
                obs += f"G{i:02}{code:14.3f}  \n"
        path = tmp_path / f"{name}.obs"
        path.write_text(obs, encoding="ascii")
        paths.append(path)

    (solution,) = run_rinex(*paths, nav_path, base_ecef=BASE)
    assert solution.epoch == TIME
    assert solution.status == "code_dd"
    assert solution.ecef_m == pytest.approx(ROVER, rel=0, abs=0.005)
