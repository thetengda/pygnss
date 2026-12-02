"""Regression coverage for the forward static float arc lifecycle."""

from math import dist

import pytest

from pygnss.gnssio import Epoch, TimeSystem
from pygnss.rtk.engine import CodeLink
from pygnss.rtk.static_float import PhaseLink, StaticFloat

BASE = (6378137.0, 0.0, 0.0)
TRUTH = (6378146.0, 12.0, 7.0)
SAT = (
    (26500000.0, 1000000.0, 4000000.0),
    (20000000.0, 16000000.0, -5000000.0),
    (22000000.0, -13000000.0, 7000000.0),
    (19000000.0, -4000000.0, -17000000.0),
    (16000000.0, 7000000.0, 19000000.0),
    (24000000.0, -16000000.0, -11000000.0),
)


def _time(seconds):
    return Epoch(2025, 1, 1, 0, seconds // 60, seconds % 60, TimeSystem.GPS)


def _range(p, s):
    """Synthetic Sagnac range: norm(p-s) + omega/c * (s_x*p_y-s_y*p_x), in m."""
    return dist(p, s) + 7.2921151467e-5 / 299792458 * (s[0] * p[1] - s[1] * p[0])


def _links(t, *, lose=(), slip=None, lli=None):
    """Construct code and phase SD with a common phase datum shift and fractional biases."""
    links = []
    for i, sv in enumerate(SAT, 1):
        if i in lose:
            continue
        sr, sb = _range(TRUTH, sv), _range(BASE, sv)
        code = CodeLink(f"G{i:02}", sv, sv, sr + 125.0, sb + 153.0, float(i))
        phase = sr - sb + i * 20.123 + t / 5 + (0.19029367 if i == slip else 0)
        links.append(PhaseLink(code, phase, i * 2e-5, i == lli))
    return links


def test_reference_change_and_phase_jump_keep_position_and_restart_only_bad_arc():
    solver = StaticFloat(BASE)
    first = solver.step(_time(0), _links(0))
    assert first.reference_satellite == "G01"
    assert len(first.new_arcs) == 6
    # Retire the reference, then introduce an unflagged full L1 cycle on G05.
    pivot = solver.step(_time(30), _links(30, lose=(1,)))
    assert pivot.reference_satellite == "G02"
    assert pivot.new_arcs == ()
    after = solver.step(_time(60), _links(60, lose=(1,), slip=5, lli=6))
    assert dict(after.new_arcs) == {"G05": "phase_jump", "G06": "lli"}
    for result in (first, pivot, after):
        assert result.status == "float"
        assert result.ecef_m == pytest.approx(TRUTH, rel=0, abs=1e-5)
        assert max(abs(row.residual_m) for row in result.phase_residuals) < 1e-5


def test_gap_expires_all_phase_arcs_without_restarting_static_position():
    solver = StaticFloat(BASE)
    solver.step(_time(0), _links(0))
    prior = solver.step(_time(30), _links(30))
    after = solver.step(_time(120), _links(120))
    assert all(reason == "gap" for _, reason in after.new_arcs)
    assert len(after.new_arcs) == 6
    assert after.ecef_m == pytest.approx(TRUTH, rel=0, abs=1e-5)
    assert after.position_covariance_m2[0][0] < prior.position_covariance_m2[0][0]


def test_missing_phase_not_labeled_as_float_and_requires_new_arc():
    solver = StaticFloat(BASE)
    solver.step(_time(0), _links(0))
    code_only = [PhaseLink(link.code) for link in _links(30)]
    mid = solver.step(_time(30), code_only)
    assert mid.status == "code_update"
    assert mid.phase_residuals == ()
    after = solver.step(_time(60), _links(60))
    assert dict(after.new_arcs) == {f"G{i:02}": "acquisition" for i in range(1, 7)}


def test_reference_basis_transform_keeps_position_ambiguity_cross_covariance():
    solver = StaticFloat(BASE)
    links = _links(0)[:3]
    usable = {link.code.satellite: link for link in links[1:]}
    solver.arc = {"G02": (2, None, None), "G03": (3, None, None)}
    solver.ref, solver.ids = 1, (2, 3)
    solver.x = [1.0, 2.0, 3.0, 7.0, 11.0]
    solver.p = [
        [10.0, 0.0, 0.0, 1.0, 4.0],
        [0.0, 10.0, 0.0, 2.0, 6.0],
        [0.0, 0.0, 10.0, 3.0, 8.0],
        [1.0, 2.0, 3.0, 20.0, 2.0],
        [4.0, 6.0, 8.0, 2.0, 30.0],
    ]
    assert solver._rebase(usable) == "G02"
    assert solver.x == [1.0, 2.0, 3.0, 4.0]
    assert solver.p == [
        [10.0, 0.0, 0.0, 3.0],
        [0.0, 10.0, 0.0, 4.0],
        [0.0, 0.0, 10.0, 5.0],
        [3.0, 4.0, 5.0, 46.0],
    ]
