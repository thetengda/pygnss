from math import cos, dist, sin, sqrt

import pytest

from pygnss.gnssio import Epoch, TimeSystem
from pygnss.rtk import (
    CodeConfig,
    FixConfig,
    run_dynamic_float,
    run_rinex,
    run_static_fixed,
    run_static_float,
)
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


def _nav_record(i, clock, toc, rows):
    return (
        f"G{i:02} {toc}"
        + "".join(map(_number, (clock, 0, 0)))
        + "\n"
        + "".join("    " + "".join(map(_number, row)) + "\n" for row in rows)
    )


def _rinex_pair(
    tmp_path,
    *,
    rover_seconds=(0, 30),
    base_seconds=(0,),
    event=None,
    unhealthy=False,
    with_phase=False,
):
    week, tow = TIME.to_week_tow()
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

        rows = (
            (1, 0, 0, argument),
            (0, 0, 0, sqrt(26_560_000.0)),
            (float(tow), 0, node + 7.2921151467e-5 * float(tow), 0),
            (inc, 0, 0, 0),
            (0, 0, week, 0),
            (2, 0, 0, 1),
            (float(tow) - 30, 4, 0, 0),
        )

        if unhealthy and i == 1:
            earlier = (*rows[:2], (float(tow) - 3600, *rows[2][1:]), *rows[3:])
            nav += _nav_record(i, clock, "2024 12 31 23 00 00", earlier)
            rows = (*rows[:5], (2, 63, 0, 1), rows[6])
        nav += _nav_record(i, clock, "2025 01 01 00 00 00", rows)
    nav_path = tmp_path / "gps.nav"
    nav_path.write_text(nav, encoding="ascii")

    paths = []
    for name, position in (("rover", ROVER), ("base", BASE)):
        obs = _header(f"{3.04:9.2f}{'':11}O{'':19}G", "RINEX VERSION / TYPE")
        obs += _header("G    2 C1C L1C" if with_phase else "G    1 C1C", "SYS / # / OBS TYPES")
        obs += _header("", "END OF HEADER")
        for second in rover_seconds if name == "rover" else base_seconds:
            this_event = (
                event[1] if event is not None and (name, second) == (event[0], 10) else None
            )
            flag = int(this_event == "power")
            obs += f"> 2025 01 01 00 00 {second:10.7f}  {flag}{len(arcs):3d}\n"
            for i, (argument, node, inc) in enumerate(arcs, 1):
                argument += sqrt(3.986005e14 / 26_560_000.0**3) * second
                node -= 7.2921151467e-5 * second
                code = _circular_codes(position, argument, node, inc, i * 1e-6)
                obs += f"G{i:02}{code:14.3f}  "
                if with_phase:
                    lli = {"lli": 1, "half_cycle": 2}.get(this_event, 0) if i == 1 else 0
                    obs += f"{code * 1575420000.0 / 299792458.0 + i:14.3f}{lli} "
                obs += "\n"
        path = tmp_path / f"{name}.obs"
        path.write_text(obs, encoding="ascii")
        paths.append(path)

    return (*paths, nav_path)


def test_rinex_positioning_pairs_only_exact_gpst_epochs(tmp_path):
    (solution,) = run_rinex(*_rinex_pair(tmp_path), base_ecef=BASE)
    assert solution.epoch == TIME
    assert solution.status == "code_dd"
    assert solution.ecef_m == pytest.approx(ROVER, rel=0, abs=0.005)


@pytest.mark.parametrize("station", ["rover", "base"])
@pytest.mark.parametrize("event", ["power", "lli", "half_cycle"])
def test_static_float_keeps_arc_breaks_from_unpaired_observations(tmp_path, station, event):
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=(0, 10, 20, 30) if station == "rover" else (0, 20, 30),
        base_seconds=(0, 10, 20, 30) if station == "base" else (0, 20, 30),
        event=(station, event),
        with_phase=True,
    )
    first, resumed, next_epoch = run_static_float(*paths, base_ecef=BASE)
    assert first.status == resumed.status == next_epoch.status == "float"
    assert [result.epoch.second for result in (first, resumed, next_epoch)] == [0, 20, 30]
    expected = (
        dict.fromkeys(first.phase_satellites, "epoch_reset") if event == "power" else {"G01": "lli"}
    )
    assert dict(resumed.new_arcs) == expected
    assert next_epoch.new_arcs == ()


def test_nearest_unhealthy_ephemeris_does_not_fall_back_to_older_healthy_record(tmp_path):
    (solution,) = run_rinex(*_rinex_pair(tmp_path, unhealthy=True), base_ecef=BASE)
    assert solution.status == "insufficient_satellites"
    assert solution.satellites == ("G02", "G03", "G04")


@pytest.mark.parametrize("station", ["rover", "base"])
@pytest.mark.parametrize("partial", [False, True])
def test_unpaired_half_cycle_restarts_arc_before_integer_fix(tmp_path, station, partial):
    common = (0, 5, 8, 20, 30, 40)
    unpaired = (0, 5, 8, 10, 20, 30, 40)
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=unpaired if station == "rover" else common,
        base_seconds=unpaired if station == "base" else common,
        event=(station, "half_cycle"),
        with_phase=True,
    )
    results = run_static_fixed(
        *paths,
        base_ecef=BASE,
        config=CodeConfig(min_elevation_deg=0.1, zenith_sigma_m=0.001),
        fix=FixConfig(partial=partial),
    )
    assert [r.solution.epoch.second for r in results] == list(common)
    assert [r.solution.status for r in results] == [
        "float",
        "float",
        "fixed",
        "float",
        "float",
        "fixed",
    ]
    assert dict(results[3].float_solution.new_arcs) == {"G01": "lli"}
    assert results[3].ar_status == results[4].ar_status == "arc_age"


def test_rinex_dynamic_float_returns_matched_velocity_and_retires_lli_arc(tmp_path):
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=(0, 5, 8, 10, 15),
        base_seconds=(0, 5, 8, 15),
        event=("rover", "lli"),
        with_phase=True,
    )
    solutions = run_dynamic_float(*paths, base_ecef=BASE)
    assert [sol.epoch.second for sol in solutions] == [0, 5, 8, 15]
    assert all(sol.status == "float" for sol in solutions)
    assert solutions[-1].new_arcs == (("G01", "lli"),)
    assert solutions[-1].ecef_m == pytest.approx(ROVER, rel=0, abs=0.02)
    assert solutions[-1].velocity_ecef_mps == pytest.approx((0, 0, 0), abs=0.02)
    assert all(row[i] > 0 for i, row in enumerate(solutions[-1].velocity_covariance_m2_s2))
