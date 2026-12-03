"""Covariance-weighted least squares without optional solver dependencies."""

from dataclasses import dataclass
from math import isfinite, sqrt


@dataclass(frozen=True, slots=True)
class WlsResult:
    """Linearized state correction and its formal covariance."""

    correction: tuple[float, ...]
    covariance: tuple[tuple[float, ...], ...]


class WeakGeometryError(ValueError):
    """The whitened design has insufficient rank or poor conditioning."""


def _forward(matrix, rhs):
    """Solve L x = b for lower-triangular L by forward substitution.

    x[i] = (b[i] - sum(L[i,j]*x[j] for j < i)) / L[i,i].
    """
    result = []
    for i, value in enumerate(rhs):
        result.append((value - sum(matrix[i][j] * result[j] for j in range(i))) / matrix[i][i])
    return result


def _back(matrix, rhs):
    """Solve U x = b for upper-triangular U by backward substitution.

    x[i] = (b[i] - sum(U[i,j]*x[j] for j > i)) / U[i,i].
    """
    n = len(rhs)
    result = [0.0] * n
    for i in reversed(range(n)):
        result[i] = (rhs[i] - sum(matrix[i][j] * result[j] for j in range(i + 1, n))) / matrix[i][i]
    return result


def _factor_covariance(covariance):
    """Use Cholesky L_ij=(C_ij-sum_k L_ik L_jk)/L_jj, sqrt on diagonal."""
    m = len(covariance)
    lower = [[0.0] * m for _ in range(m)]
    for i in range(m):
        for j in range(i + 1):
            if covariance[i][j] != covariance[j][i]:
                raise ValueError("covariance must be symmetric")
            d = covariance[i][j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            if i == j:
                if d <= 0.0:
                    raise ValueError("covariance is not positive definite")
                lower[i][i] = sqrt(d)
            else:
                lower[i][j] = d / lower[j][j]
    return lower


def _factor_design(design, covariance, max_condition):
    """Factor C=L L^T and L^-1 H=Q R, with orthonormal columns of Q.

    H is the observation Jacobian (m/m for ECEF), C is in m^2 and L
    in m. Use two Gram-Schmidt passes. Reject if a pivot is below the
    relative rank tolerance or ||L^-1 H||_F ||R^-1||_F exceeds the limit.
    Return the same factors and inverse triangular R for every RHS.
    """
    m = len(design)
    n = len(design[0]) if len(design) else 0
    if (
        not n
        or len(covariance) != m
        or any(len(row) != n for row in design)
        or any(len(row) != m for row in covariance)
    ):
        raise ValueError("inconsistent WLS shapes")
    if not all(isfinite(v) for row in design for v in row) or not all(
        isfinite(v) for row in covariance for v in row
    ):
        raise ValueError("nonfinite WLS input")
    if m < n:
        raise WeakGeometryError("fewer equations than unknowns")
    lower = _factor_covariance(covariance)
    a = [_forward(lower, col) for col in zip(*design, strict=True)]
    r = [[0.0] * n for _ in range(n)]
    q = []
    scale = sqrt(sum(x * x for col in a for x in col))
    for i, col in enumerate(a):
        v = col.copy()
        for _ in range(2):
            for j, basis in enumerate(q):
                component = sum(x * b for x, b in zip(v, basis, strict=True))
                r[j][i] += component
                v = [x - component * b for x, b in zip(v, basis, strict=True)]
        r[i][i] = sqrt(sum(x * x for x in v))
        if r[i][i] <= scale * 1e-12:
            raise WeakGeometryError("rank-deficient whitened design")
        q.append([x / r[i][i] for x in v])
    rinv = list(zip(*(_back(r, [float(i == j) for i in range(n)]) for j in range(n)), strict=True))
    if scale * sqrt(sum(x * x for row in rinv for x in row)) > max_condition:
        raise WeakGeometryError("poorly conditioned whitened design")
    return lower, q, r, rinv


def weighted_least_squares(design, residual, covariance, *, max_condition=1e4) -> WlsResult:
    """Solve covariance-weighted least squares with reorthogonalized QR.

    Let H be the model Jacobian, v the observed-minus-modeled residual
    and C its symmetric positive definite covariance. Solve for dx:

        min_dx (v - H dx)^T C^(-1) (v - H dx)
        C = L L^T; A = L^(-1) H; y = L^(-1) v
        A = Q R; R dx = Q^T y
        Cov(dx) = R^(-1) R^(-T) = (H^T C^(-1) H)^(-1)

    In the implementation, whitening uses triangular solves, and QR uses
    two Gram-Schmidt passes. Reject R[i,i] <= 1e-12 * ||A||_F or
    ||A||_F * ||R^(-1)||_F > max_condition. The formal covariance is not
    rescaled by the postfit residual. GNSS callers use meters for v,
    square meters for C, and meters for the XYZ correction.
    """
    if len(residual) != len(design):
        raise ValueError("inconsistent WLS shapes")
    if not all(isfinite(v) for v in residual):
        raise ValueError("nonfinite WLS input")
    lower, q, r, rinv = _factor_design(design, covariance, max_condition)
    y = _forward(lower, residual)
    rhs = [sum(v * b for v, b in zip(y, basis, strict=True)) for basis in q]
    p = tuple(tuple(sum(x * z for x, z in zip(i, j, strict=True)) for j in rinv) for i in rinv)
    return WlsResult(tuple(_back(r, rhs)), p)


def score_postfit_faults(design, residual, covariance, signatures):
    """Return WLS residual energy, fault scores and projected sensitivities.

    With C=L L^T (m^2), whiten the design A=L^-1 H and residual
    y=L^-1 v, where v is observed minus modeled in meters. Project using
    M=I-Q Q^T, where A=Q R. Factor once, whiten each RHS and apply
    the orthogonal projection without forming M. For dimensionless DD
    signature a, b=M L^-1 a (1/m), e=M y, J=e^T e and
    z=b^T e/||b|| are dimensionless. Sensitivity ||b|| (1/m) is
    the linear change in expected z per meter of a single SD fault.
    Report zero sensitivity and None score for signatures at the
    numerical floor ||b|| <= 1e-10 ||L^-1 a||.
    """
    lower, q, _, _ = _factor_design(design, covariance, 1e4)

    def project(rhs):
        """Return e = (I-Q Q^T) L^-1 rhs and the preprojection norm."""
        if len(rhs) != len(design):
            raise ValueError("inconsistent WLS shapes")
        if not all(isfinite(v) for v in rhs):
            raise ValueError("nonfinite WLS input")
        y = _forward(lower, rhs)
        e = y.copy()
        for basis in q:
            component = sum(v * b for v, b in zip(y, basis, strict=True))
            e = [v - component * b for v, b in zip(e, basis, strict=True)]
        return e, sqrt(sum(v * v for v in y))

    e, _ = project(residual)
    scores = []
    sensitivities = []
    for a in signatures:
        b, whitened_norm = project(a)
        norm = sqrt(sum(v * v for v in b))
        tolerance = 1e-10 * whitened_norm
        detectable = norm > tolerance
        scores.append(sum(x * y for x, y in zip(b, e, strict=True)) / norm if detectable else None)
        sensitivities.append(norm if detectable else 0.0)
    return sum(v * v for v in e), tuple(scores), tuple(sensitivities)
