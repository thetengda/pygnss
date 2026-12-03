from math import cos, dist, sin, sqrt

import pytest

from pygnss.backend.wls import score_postfit_faults
from pygnss.gnssio import Epoch, TimeSystem
from pygnss.rtk import (
    CodeConfig,
    DopplerSlipConfig,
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
    with_doppler=False,
    phase_step=None,
    moving=False,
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
        signals = "G    2 C1C L1C" if with_phase else "G    1 C1C"
        if with_doppler:
            signals = "G    3 C1C L1C D1C"
        obs += _header(signals, "SYS / # / OBS TYPES")
        obs += _header("", "END OF HEADER")
        for second in rover_seconds if name == "rover" else base_seconds:
            this_event = (
                event[1] if event is not None and (name, second) == (event[0], 10) else None
            )
            flag = int(this_event == "power")
            obs += f"> 2025 01 01 00 00 {second:10.7f}  {flag}{len(arcs):3d}\n"
            for i, (argument, node, inc) in enumerate(arcs, 1):

                def code_at(
                    t,
                    xyz=position,
                    moving_rover=moving and name == "rover",
                    orbit=(argument, node, inc, i * 1e-6),
                ):
                    """Use ECEF y(t)=y0+2t+0.6t^2 and z(t)=z0+0.2t^2, in meters."""
                    angle, lan, inclination, dt_clock = orbit
                    n = sqrt(3.986005e14 / 26_560_000.0**3)
                    if moving_rover:
                        xyz = (xyz[0], xyz[1] + 2 * t + 0.6 * t * t, xyz[2] + 0.2 * t * t)
                    return _circular_codes(
                        xyz, angle + n * t, lan - 7.2921151467e-5 * t, inclination, dt_clock
                    )

                code = code_at(second)
                obs += f"G{i:02}{code:14.3f}  "
                if with_phase:
                    lli = {"lli": 1, "half_cycle": 2}.get(this_event, 0) if i == 1 else 0
                    scale = 1575420000.0 / 299792458.0
                    shift = phase_step(name, second, i) if phase_step else 0.0
                    if shift is None:
                        obs += " " * 16
                    else:
                        obs += f"{code * scale + i + shift:14.3f}{lli} "
                if with_doppler:
                    doppler = -scale * (code_at(second + 0.005) - code_at(second - 0.005)) / 0.01
                    obs += f"{doppler:14.3f}  "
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


@pytest.mark.parametrize("station,cycles", [("rover", 1), ("base", -1)])
def test_dynamic_doppler_slip_on_reference_rebases_only_affected_arc(tmp_path, station, cycles):
    """A persistent slip on the pivot restarts only its own arc, with continuous output."""
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=(0, 1, 2, 3),
        base_seconds=(0, 1, 2, 3),
        with_phase=True,
        with_doppler=True,
        phase_step=lambda name, t, i: cycles if name == station and t >= 2 and i == 1 else 0,
    )
    a, b, slip, recovery = run_dynamic_float(
        *paths, base_ecef=BASE, doppler_slip=DopplerSlipConfig()
    )
    assert a.reference_satellite == b.reference_satellite == "G01"
    assert slip.reference_satellite != "G01"
    assert dict(slip.new_arcs) == {"G01": "doppler_slip"}
    assert recovery.new_arcs == ()
    assert slip.status == "float"
    assert slip.ecef_m == pytest.approx(ROVER, rel=0, abs=0.02)


def test_dynamic_turn_and_common_clock_jump_do_not_break_arcs(tmp_path):
    """Distinct range rates plus a sudden common phase offset preserve the DD arcs."""
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=tuple(range(7)),
        base_seconds=tuple(range(7)),
        with_phase=True,
        with_doppler=True,
        moving=True,
        phase_step=lambda name, t, i: 36 if name == "rover" and t >= 3 else 0,
    )
    results = run_dynamic_float(*paths, base_ecef=BASE, doppler_slip=DopplerSlipConfig())
    assert all(r.status == "float" for r in results)
    assert all(not r.new_arcs for r in results[1:])
    assert set(dict(results[3].doppler_checks).values()) == {"consistent"}
    assert results[-1].ecef_m == pytest.approx(
        (ROVER[0], ROVER[1] + 33.6, ROVER[2] + 7.2), abs=0.1, rel=0
    )


@pytest.mark.parametrize("station", ["rover", "base"])
@pytest.mark.parametrize("kind", ["missing_phase", "doppler_slip", "clean"])
def test_dynamic_phase_tracking_consumes_unpaired_station_epochs(tmp_path, station, kind):
    """A missing or slipping phase at an unpaired epoch breaks only the affected arc."""

    def step(name, t, i):
        if name != station or i != 3:
            return 0
        if t == 2 and kind == "missing_phase":
            return None
        return 1 if t >= 2 and kind == "doppler_slip" else 0

    paths = _rinex_pair(
        tmp_path,
        rover_seconds=(0, 1, 2, 3, 4) if station == "rover" else (0, 1, 3, 4),
        base_seconds=(0, 1, 2, 3, 4) if station == "base" else (0, 1, 3, 4),
        with_phase=True,
        with_doppler=True,
        phase_step=step,
    )
    _, _, resumed, next_epoch = run_dynamic_float(
        *paths,
        base_ecef=BASE,
        doppler_slip=None if kind == "missing_phase" else DopplerSlipConfig(),
    )
    assert resumed.epoch.second == 3
    assert resumed.reference_satellite == "G01"
    expected = {"missing_phase": "phase_gap", "doppler_slip": "doppler_slip"}
    assert dict(resumed.new_arcs) == ({"G03": expected[kind]} if kind in expected else {})
    check = {"missing_phase": "unverified", "doppler_slip": "slip", "clean": "consistent"}
    assert dict(resumed.doppler_checks)["G03"] == check[kind]
    assert next_epoch.new_arcs == ()


@pytest.mark.parametrize("with_doppler,second", [(False, 1), (True, 3)])
def test_dynamic_doppler_check_is_unverified_for_missing_data_or_long_interval(
    tmp_path, with_doppler, second
):
    """A skipped consistency test is not presented as a successful observation check."""
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=(0, second),
        base_seconds=(0, second),
        with_phase=True,
        with_doppler=with_doppler,
    )
    _, result = run_dynamic_float(*paths, base_ecef=BASE, doppler_slip=DopplerSlipConfig())
    assert result.status == "float"
    assert result.new_arcs == ()
    assert set(dict(result.doppler_checks).values()) == {"unverified"}


def test_dynamic_can_disable_doppler_check_for_replay_control(tmp_path):
    """Unconfigured Doppler leaves D1C out of the phase consistency check."""
    paths = _rinex_pair(
        tmp_path,
        rover_seconds=(0, 1, 2, 3),
        base_seconds=(0, 1, 2, 3),
        with_phase=True,
        with_doppler=True,
        phase_step=lambda name, t, i: 1 if name == "rover" and t >= 2 and i == 3 else 0,
    )
    _, _, result, _ = run_dynamic_float(*paths, base_ecef=BASE, doppler_slip=None)
    assert result.new_arcs == ()
    assert set(dict(result.doppler_checks).values()) == {"unverified"}


@pytest.mark.parametrize(
    "station,already_applied,offset_s",
    [
        (0, False, "0.001"),
        (1, False, "0.001"),
        (0, True, "0.001"),
        (1, True, "0.001"),
        (1, False, "0.001000020"),
    ],
)
def test_relative_rinex_normalizes_reported_receiver_clock(
    tmp_path, station, already_applied, offset_s
):
    """Identical physical epochs pair even if one station reports uncorrected tags."""
    from decimal import Decimal

    paths = _rinex_pair(
        tmp_path, rover_seconds=(0, 1, 2, 3), base_seconds=(0, 1, 2, 3), with_phase=True
    )
    reference = run_dynamic_float(*paths, base_ecef=BASE)
    offset = Decimal(offset_s)
    changed = []
    path = paths[station]
    for line in path.read_text(encoding="ascii").splitlines():
        if line[60:].strip() == "END OF HEADER":
            changed.append(
                _header(f"{int(already_applied):6d}", "RCV CLOCK OFFS APPL").rstrip("\n")
            )
        if line.startswith(">"):
            seconds = Decimal(line[19:29].strip()) + (0 if already_applied else offset)
            line = line[:19] + f"{seconds:10.7f}" + line[29:].rstrip().ljust(12)
            line += f"{offset:15.12f}"
        elif not already_applied and line.startswith("G0") and len(line) >= 33:
            code = float(line[3:17]) + float(offset) * 299792458
            phase = float(line[19:33]) + float(offset) * 1575420000
            line = line[:3] + f"{code:14.3f}" + line[17:19] + f"{phase:14.3f}" + line[33:]
        changed.append(line)
    path.write_text("\n".join(changed) + "\n", encoding="ascii")
    result = run_dynamic_float(*paths, base_ecef=BASE)
    assert [r.epoch for r in result] == [r.epoch for r in reference]
    for actual, expected in zip(result, reference, strict=True):
        assert actual.ecef_m == pytest.approx(expected.ecef_m, abs=0.001, rel=0)


def test_rinex_reports_flag6_without_treating_repaired_values_as_observations(tmp_path):
    """A reported repair is visible but does not automatically cut a clean phase arc."""
    paths = _rinex_pair(tmp_path, rover_seconds=(0, 1, 2), base_seconds=(0, 1, 2), with_phase=True)
    path = paths[0]
    text = path.read_text(encoding="ascii")
    event = f"> 2025 01 01 00 00 {0.5:10.7f}  6{1:3d}\n" + "G01" + " " * 16 + f"{1:14.0f}  \n"
    marker = f"> 2025 01 01 00 00 {1:10.7f}"
    path.write_text(text.replace(marker, event + marker), encoding="ascii")
    with pytest.warns(RuntimeWarning, match=r"flag 6.*G01"):
        result = run_dynamic_float(*paths, base_ecef=BASE)
    assert [r.epoch.second for r in result] == [0, 1, 2]
    assert result[1].new_arcs == ()


def test_postfit_fault_projection_with_correlated_measurement_noise():
    """With a fitted common mean the residual contrast is 2 m with 1 m sigma."""
    j, z, g = score_postfit_faults(
        [[1.0], [1.0]],
        [3.0, 1.0],
        [[1.0, 0.5], [0.5, 1.0]],
        ([1.0, 0.0], [0.0, 1.0], [1.0, 1.0]),
    )
    assert j == pytest.approx(4.0)
    assert z[:2] == pytest.approx((2.0, -2.0))
    assert z[2] is None
    assert g == pytest.approx((1.0, 1.0, 0.0))
