"""Small dense Kalman measurement update retaining full observation covariance."""

from math import sqrt


def _transpose(matrix):
    """Return A^T, where (A^T)[i,j] = A[j,i]."""
    return tuple(zip(*matrix, strict=True))


def _product(a, b):
    """Return matrix product C[i,j] = sum_k A[i,k] B[k,j]."""
    cols = _transpose(b)
    return [[sum(x * y for x, y in zip(row, col, strict=True)) for col in cols] for row in a]


def _cholesky(matrix):
    """Factor SPD S = L L^T using the lower-triangular Cholesky recurrence.

    For j <= i, s = S[i,j] - sum_{k<j} L[i,k]*L[j,k].
    Then L[i,i] = sqrt(s) and L[i,j] = s / L[j,j] if j < i.
    """
    lower = [[0.0] * len(matrix) for _ in matrix]
    for i, row in enumerate(matrix):
        for j in range(i + 1):
            v = row[j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            lower[i][j] = sqrt(v) if i == j else v / lower[j][j]
    return lower


def _solve_spd(lower, rhs):
    """Solve L L^T x = b via forward L y = b and backward L^T x = y.

    y_i = (b_i - sum_{j<i} L_ij*y_j)/L_ii;
    x_i = (y_i - sum_{j>i} L_ji*x_j)/L_ii.
    """
    m = len(rhs)
    y = [0.0] * m
    x = [0.0] * m
    for i in range(m):
        y[i] = (rhs[i] - sum(lower[i][j] * y[j] for j in range(i))) / lower[i][i]
    for i in reversed(range(m)):
        x[i] = (y[i] - sum(lower[j][i] * x[j] for j in range(i + 1, m))) / lower[i][i]
    return x


def _innovation_factor(h, hp, r):
    """Factor S=(HP)H^T+R=L L^T in squared observation units."""
    s = _product(hp, _transpose(h))
    s = [[sij + rij for sij, rij in zip(si, ri, strict=True)] for si, ri in zip(s, r, strict=True)]
    return _cholesky(s)


def score_innovation(p, h, v, r, signatures):
    """Return v^T S^-1 v and signed normalized fault scores.

    Factor S=HPH^T+R via Cholesky and solve without forming S^-1.
    z(a)=(a^T S^-1 v)/sqrt(a^T S^-1 a) for nonzero dimensionless
    observation signatures a. The innovation v is in meters, S in m^2,
    and NIS and scores are dimensionless. The sign follows a and v=y-h(x).
    """
    lower = _innovation_factor(h, _product(h, p), r)
    iv = _solve_spd(lower, v)
    nis = sum(x * y for x, y in zip(v, iv, strict=True))
    z = []
    for a in signatures:
        ia = _solve_spd(lower, a)
        z.append(
            sum(x * y for x, y in zip(a, iv, strict=True))
            / sqrt(sum(x * y for x, y in zip(a, ia, strict=True)))
        )
    return nis, tuple(z)


def update(x, p, h, v, r):
    """Update state and covariance using a linearized innovation (observed minus modeled).

    P is the prior covariance, H is the model Jacobian, R the SPD observation
    covariance. Shapes are n, n*n, m*n, m, and m*m. Innovations v are
    in meters and R is in m^2. State covariance P_ij has the product of
    the units of x_i and x_j (meters or m/s), and H_ij has units of
    meters per unit of state j.

        S = H P H^T + R; K = P H^T S^(-1)
        x_new = x + K v
        P_new = (I-KH) P (I-KH)^T + K R K^T

    Compute the gain with triangular solves, not an explicit inverse; use
    the Joseph form and symmetrize to limit rounding during arc changes.
    """
    hp = _product(h, p)
    lower = _innovation_factor(h, hp, r)
    k = [_solve_spd(lower, row) for row in _transpose(hp)]
    x_new = [
        xi + sum(ki * vi for ki, vi in zip(row, v, strict=True))
        for xi, row in zip(x, k, strict=True)
    ]
    kh = _product(k, h)
    a = [[float(i == j) - hij for j, hij in enumerate(row)] for i, row in enumerate(kh)]
    ap = _product(_product(a, p), _transpose(a))
    kr = _product(_product(k, r), _transpose(k))
    p_new = [
        [(ap[i][j] + kr[i][j] + ap[j][i] + kr[j][i]) * 0.5 for j in range(len(x))]
        for i in range(len(x))
    ]
    return x_new, p_new
