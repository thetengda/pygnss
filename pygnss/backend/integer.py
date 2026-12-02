"""Bounded integer least squares for small correlated ambiguity systems."""

from dataclasses import dataclass
from math import floor, isfinite

from .kalman import _cholesky


@dataclass(frozen=True, slots=True)
class IntegerCandidate:
    """An integer vector in cycles and its dimensionless squared distance."""

    cycles: tuple[int, ...]
    squared_distance: float


def integer_least_squares(estimate, covariance, *, max_nodes=10_000):
    """Find the two distinct integers z minimizing (z-a)^T Q^-1 (z-a).

    The estimate a is in cycles and SPD covariance Q in cycles squared.
    Write Q = L L^T and let y = L^-1(z-a). At level i, enumerate integers
    around c_i = a_i + sum_{j<i} L_ij y_j, nearest first. The partial cost
    is sum_{j<=i} y_j^2 with y_i = (z_i-c_i)/L_ii; all remaining costs
    are nonnegative. Seed the radius with a sequentially rounded vector
    and a last-coordinate neighbor. Require covariance symmetry to
    1e-10 times the largest absolute entry in each (i,j) principal block,
    then factor the symmetrized matrix. Return None for invalid covariance
    or if the node budget prevents proving the two best costs.
    """
    a = tuple(estimate)
    q = tuple(tuple(row) for row in covariance)
    n = len(a)
    if not 1 <= n <= 64 or len(q) != n or any(len(row) != n for row in q):
        raise ValueError("expected an ambiguity vector and matching 1..64 square covariance")
    if not isinstance(max_nodes, int) or max_nodes < 1:
        raise ValueError("integer search budget must be a positive integer")
    if not all(isfinite(x) for x in a) or not all(isfinite(v) for row in q for v in row):
        return None
    symmetric = [list(row) for row in q]
    for i in range(n):
        for j in range(i):
            lo, hi = q[i][j], q[j][i]
            scale = max(abs(lo), abs(hi), abs(q[i][i]), abs(q[j][j]))
            if abs(lo - hi) > 1e-10 * scale:
                return None
            symmetric[i][j] = symmetric[j][i] = lo + (hi - lo) * 0.5
    try:
        lower = _cholesky(symmetric)
    except (ValueError, ZeroDivisionError):
        return None
    if any(not isfinite(row[i]) or row[i] <= 0 for i, row in enumerate(lower)):
        return None

    z, y = [0] * n, [0.0] * n
    best = []
    nodes = 0

    def center(i):
        """Return c_i = a_i + sum_{j<i} L_ij y_j in cycles.

        a_i is the floating ambiguity (cycles), L is the Cholesky factor
        (cycles), and y_j = (z_j-c_j)/L_jj is dimensionless.
        """
        return a[i] + sum(lower[i][j] * y[j] for j in range(i))

    def visit(i, cost):
        """Keep prefixes only when d_i = d_prev + ((z_i-c_i)/L_ii)^2 < d_2.

        The trial integer z_i, center c_i and factor diagonal L_ii are
        in cycles. d_prev and d_2 are dimensionless squared costs of
        the prefix and current second candidate. Visit in order of
        increasing |z_i-c_i|; return False when the search budget runs out.
        """
        nonlocal nodes
        c = center(i)
        left = floor(c)
        right = left + 1
        while True:
            if c - left <= right - c:
                value, left = left, left - 1
            else:
                value, right = right, right + 1
            yi = (value - c) / lower[i][i]
            next_cost = cost + yi * yi
            if next_cost >= best[1].squared_distance:
                return True
            nodes += 1
            if nodes > max_nodes:
                return False
            z[i], y[i] = value, yi
            if i + 1 < n:
                if not visit(i + 1, next_cost):
                    return False
            else:
                candidate = IntegerCandidate(tuple(z), next_cost)
                if candidate.cycles != best[0].cycles:
                    best.append(candidate)
                    best.sort(key=lambda item: item.squared_distance)
                    best.pop()

    cost = 0.0
    try:
        for i in range(n):
            c = center(i)
            z[i] = round(c)
            y[i] = (z[i] - c) / lower[i][i]
            if i + 1 < n:
                cost += y[i] * y[i]
        best.append(IntegerCandidate(tuple(z), cost + y[-1] * y[-1]))
        z[-1] += 1 if c >= z[-1] else -1
        yi = (z[-1] - c) / lower[-1][-1]
        best.append(IntegerCandidate(tuple(z), cost + yi * yi))
        if not isfinite(best[1].squared_distance):
            return None
        return tuple(best) if visit(0, 0.0) else None
    except (OverflowError, ValueError):
        return None
