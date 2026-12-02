"""Regression tests for output-only static integer fixing."""

from dataclasses import replace

import pytest
from test_rtk_static_float import BASE, TRUTH, _links, _time

from pygnss.rtk.static_fixed import FixConfig, StaticFixed
from pygnss.rtk.static_float import StaticFloat

L1_WAVELENGTH = 299792458 / 1575420000


def _integer_links(t, *, lli=None, fractional_sat=None):
    """Replace fractional synthetic ambiguities with known integer cycles."""
    return [
        replace(
            link,
            code=replace(link.code, sd_variance_m2=1e-6 * i),
            phase_sd_m=link.phase_sd_m
            - i * 20.123
            + (i * 13 + (0.5 if i == fractional_sat else 0)) * L1_WAVELENGTH,
        )
        for i, link in enumerate(_links(t, lli=lli), 1)
    ]


def test_fix_falls_back_after_lli_and_never_changes_float_history():
    fixing, floating = StaticFixed(BASE), StaticFloat(BASE)
    for i, t in enumerate((0, 30, 60, 90, 120, 150)):
        links = _integer_links(t, lli=4 if t == 90 else None)
        output = fixing.step(_time(t), links)
        control = floating.step(_time(t), links)
        assert output.float_solution == control
        if i in (2, 5):
            assert output.solution.status == "fixed"
            assert output.solution.ecef_m == pytest.approx(TRUTH, abs=1e-5, rel=0)
            assert output.integer_ambiguities == tuple(
                (f"G{j:02}", (j - 1) * 13) for j in range(2, 7)
            )
            assert (
                output.solution.position_covariance_m2[0][0] < control.position_covariance_m2[0][0]
            )
        else:
            assert output.solution == control
            assert output.ar_status == "arc_age"


def test_ambiguous_half_integer_candidate_keeps_float():
    solver = StaticFixed(BASE, fix=FixConfig(max_phase_residual_sigma=1000.0))
    for t in (0, 30, 60):
        output = solver.step(_time(t), _integer_links(t, fractional_sat=6))
    assert output.ar_status == "ratio"
    assert output.solution == output.float_solution
    assert output.ratio == pytest.approx(1.0, abs=1e-3)


def test_reference_change_preserves_fixed_differences_and_position():
    solver = StaticFixed(BASE)
    for t in (0, 30, 60):
        assert solver.step(_time(t), _integer_links(t)).solution.reference_satellite == "G01"
    links = [link for link in _integer_links(90) if link.code.satellite != "G01"]
    output = solver.step(_time(90), links)
    assert output.solution.status == "fixed"
    assert output.solution.reference_satellite == "G02"
    assert output.integer_ambiguities == (("G03", 13), ("G04", 26), ("G05", 39), ("G06", 52))
    assert output.solution.ecef_m == pytest.approx(TRUTH, abs=1e-5, rel=0)


def test_candidate_is_rejected_if_fixed_phase_residual_fails():
    solver = StaticFixed(BASE, fix=FixConfig(max_phase_residual_sigma=0.05))
    for t in (0, 30):
        solver.step(_time(t), _integer_links(t))
    links = _integer_links(60)
    links[-1] = replace(links[-1], phase_sd_m=links[-1].phase_sd_m + 0.01)
    output = solver.step(_time(60), links)
    assert output.ar_status == "phase_residual"
    assert output.ratio > 3.0
    assert output.solution == output.float_solution


@pytest.mark.parametrize("slipped", [1, 4])
def test_partial_fix_can_keep_mature_arcs_even_when_float_reference_slips(slipped):
    solver = StaticFixed(BASE, fix=FixConfig(partial=True))
    floating = StaticFloat(BASE)
    for t in (0, 30, 60, 90):
        links = _integer_links(t, lli=slipped if t == 90 else None)
        output = solver.step(_time(t), links)
        control = floating.step(_time(t), links)
        assert output.float_solution == control
    assert output.solution.status == "partial_fixed"
    assert output.solution.ecef_m == pytest.approx(TRUTH, abs=1e-5, rel=0)
    assert len(output.solution.phase_residuals) == 5
    ref = 2 if slipped == 1 else 1
    assert output.integer_reference_satellite == f"G{ref:02}"
    assert output.integer_ambiguities == tuple(
        (f"G{j:02}", (j - ref) * 13) for j in range(1, 7) if j not in (ref, slipped)
    )


def test_partial_fix_requires_five_eligible_phase_satellites_including_reference():
    solver = StaticFixed(BASE, fix=FixConfig(partial=True))
    for t in (0, 30, 60):
        output = solver.step(_time(t), _integer_links(t)[:5])
    assert output.solution.status == "fixed"
    output = solver.step(_time(90), _integer_links(90, lli=4)[:5])
    assert output.ar_status == "arc_age"
    assert output.solution == output.float_solution


def test_partial_fix_uses_a_different_reference_when_float_pivot_is_immature():
    solver = StaticFixed(BASE, fix=FixConfig(partial=True))
    for t in (0, 30, 60):
        solver.step(_time(t), _integer_links(t)[1:])
    solver.step(_time(90), _integer_links(90))
    output = solver.step(_time(120), _integer_links(120))
    assert output.float_solution.reference_satellite == "G01"
    assert output.integer_reference_satellite == "G02"
    assert output.solution.status == "partial_fixed"
    assert output.integer_ambiguities == (("G03", 13), ("G04", 26), ("G05", 39), ("G06", 52))
    assert output.solution.ecef_m == pytest.approx(TRUTH, abs=1e-5, rel=0)
    assert output.solution.phase_residuals[0].satellite == "G02"


def test_partial_fix_excludes_imprecise_bias_but_keeps_it_in_float_solution():
    full, partial = StaticFixed(BASE), StaticFixed(BASE, fix=FixConfig(partial=True))
    for t in (0, 30, 60):
        links = _integer_links(t, fractional_sat=6)
        links[-1] = replace(links[-1], phase_sd_variance_m2=1.0)
        whole = full.step(_time(t), links)
        selected = partial.step(_time(t), links)
    assert whole.ar_status == "ambiguity_sigma"
    assert selected.solution.status == "partial_fixed"
    assert selected.float_solution == whole.float_solution
    assert selected.integer_ambiguities == (("G02", 13), ("G03", 26), ("G04", 39), ("G05", 52))
    assert selected.solution.phase_residuals[-1].satellite == "G06"
