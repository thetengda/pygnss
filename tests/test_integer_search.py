"""Verify the two closest integer vectors against independently enumerated costs."""

from itertools import product

import pytest

from pygnss.backend.integer import integer_least_squares


@pytest.mark.parametrize("a", [(0.49, -0.49), (1.3, 2.6), (-0.88, 0.11)])
def test_integer_search_uses_full_covariance(a):
    # Inverse of [[1, .95], [.95, 1]] is [[1, -.95], [-.95, 1]] / .0975.
    def cost(z):
        u, v = (zi - ai for zi, ai in zip(z, a, strict=True))
        return (u * u - 1.9 * u * v + v * v) / 0.0975

    expected = sorted((cost(z), z) for z in product(range(-6, 8), repeat=2))[:2]
    candidates = integer_least_squares(a, ((1, 0.95), (0.95, 1)))
    assert [c.squared_distance for c in candidates] == pytest.approx([e[0] for e in expected])
    assert len({c.cycles for c in candidates}) == 2
    assert all(c.squared_distance == pytest.approx(cost(c.cycles)) for c in candidates)


def test_budget_exhaustion_does_not_return_unverified_candidates():
    assert integer_least_squares((0.49, 0.49), ((1.0, 0.0), (0.0, 1.0)), max_nodes=1) is None


def test_non_positive_definite_covariance_does_not_return_candidates():
    assert integer_least_squares((0.2, 0.2), ((1.0, 1.0), (1.0, 1.0))) is None


@pytest.mark.parametrize("scale", [1e-16, 1.0, 1e16])
@pytest.mark.parametrize("reverse", [False, True])
def test_integer_search_rejects_asymmetry_relative_to_covariance_scale(scale, reverse):
    q = ((scale, 9 * scale), (0.0, scale))
    if reverse:
        q = tuple(zip(*q, strict=True))
    assert integer_least_squares((0.1, 0.2), q) is None


@pytest.mark.parametrize("scale", [1e-16, 1.0, 1e16])
def test_integer_search_tolerates_negligible_asymmetry_at_any_scale(scale):
    q = ((scale, 0.25 * scale), ((0.25 + 1e-12) * scale, scale))
    candidates = integer_least_squares((0.1, 0.2), q)
    assert candidates is not None
    assert candidates[0].cycles == (0, 0)
