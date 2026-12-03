"""Behavior tests for forward GPS L1 dynamic float RTK."""

from dataclasses import replace
from decimal import Decimal
from math import cos, dist, isfinite, sin, sqrt, tau

import pytest
from test_rtk_static_float import BASE, SAT, _range, _time

from pygnss.rtk import CodeQualityConfig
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


@pytest.mark.parametrize("satellite", ["G01", "G03"])
def test_dynamic_fde_isolates_code_fault_even_on_reference(satellite):
    """A fault in code must not retire any carrier arcs or pollute the position."""
    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig(method="fde"))
    for t in range(12):
        solver.step(_time(t), _moving_links(t))
    links = _code_fault(_moving_links(12), satellite, 35)
    result = solver.step(_time(12), links)
    assert result.code_quality.excluded_satellite == satellite
    assert result.code_quality.action == "excluded"
    assert dict(result.code_quality.applied_weights) == {
        link.code.satellite: 1.0 for link in links if link.code.satellite != satellite
    }
    assert result.new_arcs == ()
    assert result.status == "float"
    assert satellite in result.phase_satellites
    assert dist(result.ecef_m, _trajectory(12)) < 0.1


def _code_fault(links, satellite, meters):
    """Add a rover-only code gross error in meters without touching phase."""
    return [
        replace(link, code=replace(link.code, rover_code_m=link.code.rover_code_m + meters))
        if link.code.satellite == satellite
        else link
        for link in links
    ]


def test_dynamic_huber_downweights_reference_in_code_only():
    """Soft-weighting a code fault reduces its effect and does not change phase arcs."""
    normal = DynamicFloat(BASE)
    robust = DynamicFloat(BASE, code_quality=CodeQualityConfig(method="huber"))
    for t in range(12):
        a = normal.step(_time(t), _moving_links(t))
        b = robust.step(_time(t), _moving_links(t))
        assert a.ecef_m == b.ecef_m
    links = _code_fault(_moving_links(12), "G01", 2.5)
    a = normal.step(_time(12), links)
    b = robust.step(_time(12), links)
    d = b.code_quality
    assert d.action == "downweighted"
    assert d.reference_satellite == "G01"
    assert min(d.downweighted, key=lambda item: item[1])[0] == "G01"
    assert d.excluded_satellite is None
    assert dict(d.applied_weights)["G01"] == dict(d.downweighted)["G01"]
    assert b.new_arcs == a.new_arcs == ()
    assert b.phase_satellites == a.phase_satellites
    assert dist(b.ecef_m, _trajectory(12)) < dist(a.ecef_m, _trajectory(12)) / 2


def test_dynamic_fde_refuses_to_drop_fourth_code_satellite():
    """When four code links cannot support exclusion, return a prediction."""
    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig(method="fde"))
    for t in range(12):
        solver.step(_time(t), _moving_links(t))
    links = _code_fault(_moving_links(12, phase=False, drop=(5, 6)), "G03", 25)
    result = solver.step(_time(12), links)
    assert result.status == "prediction"
    assert result.code_quality.action == "rejected_unresolved"
    assert result.code_quality.excluded_satellite is None
    assert result.code_quality.applied_weights == ()
    assert dist(result.ecef_m, _trajectory(12)) < 0.1


def test_dynamic_code_quality_scores_do_not_depend_on_dd_reference():
    """Changing only the pivot changes neither physical satellite scores nor posterior."""
    a = DynamicFloat(BASE, code_quality=CodeQualityConfig())
    b = DynamicFloat(BASE, code_quality=CodeQualityConfig())
    swap = {"G01": "G02", "G02": "G01"}

    def rename(links, *, swapped):
        return [
            replace(
                link,
                code=replace(
                    link.code,
                    sd_variance_m2=0.1,
                    satellite=swap.get(link.code.satellite, link.code.satellite)
                    if swapped
                    else link.code.satellite,
                ),
            )
            for link in links
        ]

    for t in range(9):
        links = _moving_links(t, phase=False)
        if t == 8:
            links = _code_fault(links, "G01", 6)
        x = a.step(_time(t), rename(links, swapped=False))
        y = b.step(_time(t), rename(links, swapped=True))
    assert x.code_quality.action == y.code_quality.action == "downweighted"
    assert x.code_quality.reference_satellite == y.code_quality.reference_satellite == "G01"
    assert x.code_quality.nis == pytest.approx(y.code_quality.nis, abs=1e-5)
    assert dict(x.code_quality.scores) == pytest.approx(
        {swap.get(i, i): z for i, z in y.code_quality.scores}, abs=1e-6
    )
    assert x.ecef_m == pytest.approx(y.ecef_m, rel=0, abs=1e-6)


def test_dynamic_fde_phase_only_expires_code_anchor_and_recovers():
    """Phase updates do not indefinitely renew the pseudorange anchor."""
    solver = DynamicFloat(
        BASE,
        dynamics=DynamicConfig(max_prediction_s=2),
        code_quality=CodeQualityConfig(method="fde"),
    )
    for t in range(12):
        solver.step(_time(t), _moving_links(t))

    for t in range(12, 19):
        bad = _code_fault(_moving_links(t, drop=(5, 6)), "G01", 35)
        result = solver.step(_time(t), bad)
        assert result.code_quality.action == "rejected_unresolved"
        assert result.code_anchor_age_s == t - 11
        assert result.status == ("phase_only" if t <= 13 else "stale_code")
        assert (result.ecef_m is not None) == (t <= 13)
        if t > 13:
            assert result.velocity_ecef_mps is None
            assert result.position_covariance_m2 == ()

    recovered = solver.step(_time(19), _moving_links(19, drop=(5, 6)))
    assert recovered.status == "float"
    assert recovered.code_anchor_age_s == 0
    assert recovered.new_arcs == ()
    assert dist(recovered.ecef_m, _trajectory(19)) < 0.1


def test_dynamic_huber_unrepresentable_weights_reject_code_and_continue():
    """Unrepresentable robust weights cannot interrupt the phase track."""
    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig(huber_cutoff=5e-324))
    solver.step(_time(0), _moving_links(0))
    result = solver.step(_time(1), _code_fault(_moving_links(1), "G01", 35))
    assert result.code_quality.action == "rejected_numerical"
    assert result.code_quality.applied_weights == ()
    assert result.status == "phase_only"
    assert result.new_arcs == ()
    next_result = solver.step(_time(2), _moving_links(2))
    assert next_result.ecef_m is not None
    assert next_result.new_arcs == ()


@pytest.mark.parametrize("method", ["huber", "fde"])
@pytest.mark.parametrize("satellite", ["G01", "G03"])
def test_dynamic_seed_excludes_code_fault_without_discarding_phase(method, satellite):
    """Cold-start screening uses redundant code without dropping valid carrier."""
    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig(method=method))
    result = solver.step(_time(0), _code_fault(_moving_links(0), satellite, 35))
    assert result.status == "float"
    assert result.code_quality.stage == "seed"
    assert result.code_quality.action == "excluded"
    assert result.code_quality.excluded_satellite == satellite
    assert result.code_quality.residual_dof == 2
    assert satellite not in dict(result.code_quality.applied_weights)
    assert satellite in result.phase_satellites
    assert result.code_anchor_age_s == 0
    assert dist(result.ecef_m, _trajectory(0)) < 0.1


def test_dynamic_seed_needs_redundancy_and_resumes_from_clean_redundant_code():
    """A solvable four-satellite seed is not validated and cannot start tracking."""
    links = _moving_links(0, drop=(5, 6))
    assert DynamicFloat(BASE).step(_time(0), links).ecef_m is not None
    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig())
    result = solver.step(_time(0), links)
    assert result.status == "seed_unverified"
    assert result.code_quality.residual_dof == 0
    assert result.code_quality.applied_weights == ()
    assert result.ecef_m is result.velocity_ecef_mps is result.code_anchor_age_s is None
    result = solver.step(_time(1), _moving_links(1, drop=(6,)))
    assert result.status == "float"
    assert result.code_quality.action == "accepted"
    assert result.code_quality.residual_dof == 1
    assert len(result.new_arcs) == 5


def test_dynamic_reseed_rejects_fault_when_exclusion_cannot_be_validated():
    """After timeout, five satellites can detect but not safely isolate a fault."""
    solver = DynamicFloat(
        BASE, dynamics=DynamicConfig(max_prediction_s=2), code_quality=CodeQualityConfig()
    )
    assert solver.step(_time(0), _moving_links(0)).status == "float"
    bad = _code_fault(_moving_links(4, drop=(6,)), "G01", 35)
    result = solver.step(_time(4), bad)
    assert result.status == "seed_rejected"
    assert result.code_quality.stage == "seed"
    assert result.code_quality.action == "rejected_unresolved"
    assert result.ecef_m is result.velocity_ecef_mps is result.code_anchor_age_s is None
    recovered = solver.step(_time(5), _moving_links(5))
    assert recovered.status == "float"
    assert recovered.code_quality.stage == "seed"
    assert recovered.velocity_ecef_mps == (0, 0, 0)
    assert len(recovered.new_arcs) == len(SAT)
    assert dist(recovered.ecef_m, _trajectory(5)) < 0.1


def test_dynamic_seed_checks_geometry_even_with_redundant_satellite_count():
    """A repeated sight line cannot provide a validated startup position."""
    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig())
    template = _moving_links(0)[0]
    links = [
        replace(template, code=replace(template.code, satellite=f"G{i:02}")) for i in range(1, 7)
    ]
    failed = solver.step(_time(0), links)
    assert failed.status == "weak_geometry"
    assert failed.code_quality.stage == "seed"
    assert failed.code_quality.applied_weights == ()
    assert failed.ecef_m is None
    assert solver.step(_time(1), _moving_links(1)).status == "float"


def _cold_geometry(axial_fraction, *, perturb_m=0):
    """Create code geometry with one satellite uniquely constraining radial motion."""
    rover = (BASE[0] + 10, 0.0, 0.0)
    radius = 20_000_000.0
    width = radius * sqrt(1 - axial_fraction**2)
    sats = [
        (rover[0] + radius * axial_fraction, width * cos(tau * i / 4), width * sin(tau * i / 4))
        for i in range(4)
    ]
    sats[0] = (sats[0][0] + perturb_m, sats[0][1], sats[0][2])
    sats.append((rover[0] + radius, 0.0, 0.0))
    return rover, [
        PhaseLink(
            CodeLink(f"G{i:02}", sat, sat, _range(rover, sat), _range(BASE, sat), 1.0),
            None,
        )
        for i, sat in enumerate(sats, 1)
    ]


@pytest.mark.parametrize("perturb_m", [0, 2000])
def test_dynamic_seed_does_not_publish_undetectable_or_weak_satellite_fault(perturb_m):
    """Residual DOF alone cannot detect an error that looks like radial motion."""
    truth, links = _cold_geometry(0.95, perturb_m=perturb_m)
    bad = _code_fault(links, "G05", 35)
    control = DynamicFloat(BASE).step(_time(0), bad)
    assert dist(control.ecef_m, truth) > 690

    solver = DynamicFloat(BASE, code_quality=CodeQualityConfig())
    result = solver.step(_time(0), bad)
    assert result.status == "seed_unverified"
    assert result.code_quality.action == "unverified_geometry"
    assert "G05" in result.code_quality.weak_seed_satellites
    assert result.code_quality.residual_dof == 1
    assert result.code_quality.applied_weights == ()
    assert result.ecef_m is result.code_anchor_age_s is None
    assert solver.step(_time(1), _moving_links(1)).status == "float"


def test_dynamic_seed_revalidates_sensitivity_after_exclusion():
    """A clean retained residual cannot validate a weak satellite geometry."""
    bad = _code_fault(_moving_links(0), "G01", 35)
    config = CodeQualityConfig(seed_min_sensitivity_per_m=1.0)
    result = DynamicFloat(BASE, code_quality=config).step(_time(0), bad)
    decision = result.code_quality
    assert min(dict(decision.seed_sensitivity_per_m).values()) > 1.0
    assert max(decision.scores, key=lambda entry: abs(entry[1]))[0] == "G01"
    assert "G05" in decision.weak_seed_satellites
    assert result.status == "seed_unverified"
    assert decision.applied_weights == ()
    assert result.ecef_m is None


def test_huber_rejects_inconsistent_batch_without_refreshing_anchor():
    """Multiple conflicting code faults must not keep a phase outage alive."""
    solver = DynamicFloat(
        BASE, dynamics=DynamicConfig(max_prediction_s=2), code_quality=CodeQualityConfig()
    )
    for t in range(12):
        solver.step(_time(t), _moving_links(t))
    truth = _trajectory(11)
    for t in range(12, 15):
        links = [
            replace(link, code=replace(link.code, rover_code_m=link.code.rover_code_m + delta))
            for link, delta in zip(
                _moving_links(t, position=truth, phase=False),
                (35, -35, 35, -35, 35, -35),
                strict=True,
            )
        ]
        result = solver.step(_time(t), links)
        assert result.code_quality.action == (
            "rejected_huber_consistency" if t < 14 else "rejected_unresolved"
        )
        assert result.code_quality.applied_weights == ()
        assert result.status == ("prediction" if t < 14 else "seed_rejected")
    recovered = solver.step(_time(15), _moving_links(15, position=truth))
    assert recovered.status == "float"
    assert recovered.code_anchor_age_s == 0
    assert dist(recovered.ecef_m, truth) < 0.1
