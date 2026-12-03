"""Behavior tests for forward GPS L1 dynamic float RTK."""

from dataclasses import replace
from decimal import Decimal
from math import dist, isfinite, sqrt

import pytest
from test_rtk_static_float import BASE, SAT, _range, _time

from pygnss.rtk.dynamic_float import DynamicConfig, DynamicFloat
from pygnss.rtk.engine import CodeLink
from pygnss.rtk.static_float import PhaseLink


def _trajectory(t):
    return (BASE[0] + 10.0, 20.0 + 2.0 * t, -3.0 + 0.5 * t)


def _moving_links(t, *, position=None, phase=True, drop=(), lli=None):
    position = _trajectory(t) if position is None else position
    links = []
    for i, sat in enumerate(SAT, 1):
        if i in drop:
            continue
        rr, rb = _range(position, sat), _range(BASE, sat)
        sd = rr - rb + i * 13.0 + 0.01 * t
        code = CodeLink(f"G{i:02}", sat, sat, rr + 140.0, rb + 190.0, 0.01 * i)
        links.append(PhaseLink(code, sd if phase else None, 2e-5 * i, i == lli))
    return links


def test_dynamic_tracks_large_displacement_without_restarting_phase_arcs():
    solver = DynamicFloat(BASE)
    results = [solver.step(_time(t), _moving_links(t)) for t in range(61)]
    assert all(r.status == "float" for r in results)
    assert all(not r.new_arcs for r in results[1:])
    assert sqrt(sum(dist(r.ecef_m, _trajectory(t)) ** 2 for t, r in enumerate(results)) / 61) < 0.05
    assert results[-1].velocity_ecef_mps == pytest.approx((0, 2, 0.5), abs=0.05)


def test_dynamic_short_dropout_is_prediction_then_new_arcs():
    solver = DynamicFloat(BASE)
    for t in range(12):
        solver.step(_time(t), _moving_links(t))
    prediction = solver.step(_time(12), ())
    assert prediction.status == "prediction"
    assert prediction.phase_satellites == ()
    assert dist(prediction.ecef_m, _trajectory(12)) < 0.1
    recovery = solver.step(_time(13), _moving_links(13))
    assert recovery.status == "float"
    assert len(recovery.new_arcs) == len(SAT)
    assert dist(recovery.ecef_m, _trajectory(13)) < 0.1


def test_dynamic_long_dropout_requires_fresh_code_seed():
    solver = DynamicFloat(BASE, dynamics=DynamicConfig(max_prediction_s=3.0))
    for t in range(8):
        solver.step(_time(t), _moving_links(t))
    assert solver.step(_time(10), ()).status == "prediction"
    stale = solver.step(_time(11), ())
    assert stale.ecef_m is None
    seeded = solver.step(_time(12), _moving_links(12))
    assert seeded.status == "float"
    assert len(seeded.new_arcs) == len(SAT)
    assert seeded.velocity_ecef_mps == (0, 0, 0)


def test_dynamic_follows_starts_turns_and_stops():
    from math import cos, sin

    # Smooth accelerating quarter-circle turn, then a steady stop.
    def xy(t):
        angle = (min(t, 40) / 40) ** 2 * 1.57
        return (BASE[0] + 10, 80 * sin(angle), 80 * (1 - cos(angle)))

    solver = DynamicFloat(BASE)
    results = [solver.step(_time(t), _moving_links(t, position=xy(t))) for t in range(52)]
    assert all(r.status == "float" for r in results)
    assert all(not r.new_arcs for r in results[1:])
    assert max(dist(r.ecef_m, xy(t)) for t, r in enumerate(results)) < 0.2
    assert results[-1].velocity_ecef_mps == pytest.approx((0, 0, 0), abs=0.1)


def test_dynamic_switches_reference_without_retiring_other_arcs():
    solver = DynamicFloat(BASE)
    for t in range(8):
        solver.step(_time(t), _moving_links(t))
    switched = solver.step(_time(8), _moving_links(8, drop=(1,)))
    assert switched.status == "float"
    assert switched.reference_satellite == "G02"
    assert switched.new_arcs == ()
    assert dist(switched.ecef_m, _trajectory(8)) < 0.1
    reacquired = solver.step(_time(9), _moving_links(9))
    assert reacquired.new_arcs == (("G01", "acquisition"),)
    assert dist(reacquired.ecef_m, _trajectory(9)) < 0.1


@pytest.mark.parametrize("phase", [False, True])
@pytest.mark.parametrize("unique_directions", [1, 3])
def test_dynamic_degenerate_batches_do_not_extend_prediction(phase, unique_directions):
    """Expire the position despite four links with fewer than three DD directions."""
    solver = DynamicFloat(BASE, dynamics=DynamicConfig(max_prediction_s=3.0))
    for t in range(8):
        solver.step(_time(t), _moving_links(t))

    def degenerate(t):
        links = _moving_links(t, phase=phase)[:unique_directions]
        return [
            *links,
            *(
                replace(links[0], code=replace(links[0].code, satellite=f"G{20 + i}"))
                for i in range(4 - unique_directions)
            ),
        ]

    assert solver.step(_time(8), degenerate(8)).status == "prediction"
    assert solver.step(_time(10), degenerate(10)).ecef_m is not None
    assert solver.step(_time(11), degenerate(11)).status == "weak_geometry"
    assert solver.step(_time(12), _moving_links(12)).status == "float"


def test_dynamic_prediction_overflow_leaves_previous_epoch_intact():
    """Reject unrepresentable covariance and allow retry at an earlier valid epoch."""
    config = DynamicConfig(acceleration_psd_m2_s3=1e308)
    solver = DynamicFloat(BASE, dynamics=config)
    control = DynamicFloat(BASE, dynamics=config)
    for instance in (solver, control):
        instance.step(_time(0), _moving_links(0))

    with pytest.raises(ValueError, match="non-finite dynamic prediction"):
        solver.step(_time(2), ())
    assert solver.step(_time(1), ()) == control.step(_time(1), ())

def test_dynamic_full_rank_code_updates_extend_prediction():
    """A valid code-only position update sustains the track beyond the seed timeout."""
    solver = DynamicFloat(BASE, dynamics=DynamicConfig(max_prediction_s=3.0))
    assert solver.step(_time(0), _moving_links(0)).status == "float"
    for t in range(1, 6):
        result = solver.step(_time(t), _moving_links(t, phase=False))
        assert result.status == "code_update"
        assert dist(result.ecef_m, _trajectory(t)) < 0.1
    assert solver.step(_time(8), ()).status == "prediction"
    assert solver.step(_time(9), ()).ecef_m is None


def test_dynamic_large_finite_process_covariance_avoids_intermediate_overflow():
    """Predict when the formulas are representable after division."""
    solver = DynamicFloat(BASE, dynamics=DynamicConfig(acceleration_psd_m2_s3=1e308))
    solver.step(_time(0), _moving_links(0))
    epoch = replace(_time(1), second=Decimal("1.25"))
    predicted = solver.step(epoch, ())
    assert predicted.status == "prediction"
    assert isfinite(predicted.position_covariance_m2[0][0])
    assert predicted.position_covariance_m2[0][0] == pytest.approx(6.510416666666666e307)
