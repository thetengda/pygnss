"""Single-epoch GPS L1 code double differences on a short baseline."""

from dataclasses import dataclass
from math import asin, degrees, hypot, isfinite

from pygnss.backend.wls import WeakGeometryError, weighted_least_squares
from pygnss.frontend.gps import OMEGA_E, C
from pygnss.gnssio import Epoch

Ecef = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class CodeLink:
    """One common signal: transmit-time ECEF, clock-corrected codes and SD variance."""

    satellite: str
    rover_sat_ecef_m: Ecef
    base_sat_ecef_m: Ecef
    rover_code_m: float
    base_code_m: float
    sd_variance_m2: float


@dataclass(frozen=True, slots=True)
class CodeResidual:
    """Observed and predicted double difference (target minus reference), in meters."""

    satellite: str
    observed_m: float
    modeled_m: float
    residual_m: float


@dataclass(frozen=True, slots=True)
class CodeSolution:
    """Code-only epoch result with the final DD Jacobian in residual order.

    The Jacobian is d(modeled DD range)/d(ECEF XYZ), in m/m. Failed
    solutions have no coordinates, position covariance or Jacobian.
    """

    epoch: Epoch
    status: str
    ecef_m: Ecef | None = None
    reference_satellite: str | None = None
    satellites: tuple[str, ...] = ()
    residuals: tuple[CodeResidual, ...] = ()
    dd_covariance_m2: tuple[tuple[float, ...], ...] = ()
    position_covariance_m2: tuple[tuple[float, ...], ...] = ()
    position_jacobian: tuple[tuple[float, ...], ...] = ()


def _geometric(position, sat):
    """Return Sagnac-corrected range and its receiver-position derivative.

    Let p be receiver ECEF and s be satellite transmit-time ECEF, both
    in meters. With k = omega_E / c (1/m), the first-order model is:

        rho0 = ||p - s||
        rho = rho0 + k * (s_x*p_y - s_y*p_x)
        d(rho)/d(p) = (p - s)/rho0 + k * (-s_y, s_x, 0)
    """
    dx, dy, dz = (p - s for p, s in zip(position, sat, strict=True))
    rho = hypot(dx, dy, dz)
    w = OMEGA_E / C
    return (
        rho + w * (sat[0] * position[1] - sat[1] * position[0]),
        (dx / rho - w * sat[1], dy / rho + w * sat[0], dz / rho),
    )


def elevation_deg(position: Ecef, sat: Ecef) -> float:
    """Return elevation in degrees relative to the WGS84 ellipsoid normal.

    For receiver ECEF (x, y, z), h = hypot(x, y), longitude l = atan2(y, x).
    Start at f = atan2(z, h*(1-e2)) and iterate six times:

        N = a / sqrt(1 - e2*sin(f)**2)
        f = atan2(z + e2*N*sin(f), h)

    a = 6378137 m and e2 is the squared ellipsoid eccentricity.
    With u = (cos(f)*cos(l), cos(f)*sin(l), sin(f)) and d = sat - position,
    elevation = degrees(asin(clip((u dot d) / ||d||, -1, 1))).
    """
    from math import atan2, cos, sin

    x, y, z = position
    h = hypot(x, y)
    if hypot(h, z) < 6e6:
        raise ValueError("observer must be near the Earth's surface")
    longitude = atan2(y, x)
    e2 = 6.69437999014e-3
    latitude = atan2(z, h * (1.0 - e2))
    for _ in range(6):
        n = 6378137.0 / (1.0 - e2 * sin(latitude) ** 2) ** 0.5
        latitude = atan2(z + e2 * n * sin(latitude), h)
    up = (cos(latitude) * cos(longitude), cos(latitude) * sin(longitude), sin(latitude))
    los = [s - p for s, p in zip(sat, position, strict=True)]
    return degrees(
        asin(max(-1.0, min(1.0, sum(a * b for a, b in zip(up, los, strict=True)) / hypot(*los))))
    )


def solve_code_epoch(epoch: Epoch, links, *, base_ecef: Ecef, initial_ecef: Ecef) -> CodeSolution:
    """Estimate the rover ECEF position from one GPS L1 code-only epoch.

    Let r and b denote rover and base, i a target satellite, q the
    reference (the smallest single-difference variance), and P corrected
    code. The sign is rover minus base, then target minus reference:

        y_i = (P_r^i - P_b^i) - (P_r^q - P_b^q)
        h_i(x) = (rho_r^i(x) - rho_b^i) - (rho_r^q(x) - rho_b^q)
        C_ij = var_sd(q) + (var_sd(i) if i == j else 0)
        v_i = y_i - h_i(x); H_i = grad(rho_r^i) - grad(rho_r^q)
        x_next = x + WLS(H, v, C).correction

    Code, range, residual and ECEF are in meters; C is in square meters
    and assumes independent single differences before reference subtraction.
    Iterate at most ten times, stopping at ||dx|| < 1e-4 m. Re-evaluate
    residuals and covariance at the final position. Weak geometry and
    nonconvergence return a status without coordinates.
    """
    observations = sorted(links, key=lambda obs: obs.satellite)
    satellites = tuple(obs.satellite for obs in observations)
    if len(set(satellites)) != len(satellites):
        raise ValueError("duplicate satellite links")
    if len(satellites) < 4:
        return CodeSolution(epoch, "insufficient_satellites", satellites=satellites)
    if any(not isfinite(o.sd_variance_m2) or o.sd_variance_m2 <= 0.0 for o in observations):
        raise ValueError("SD variance must be positive and finite")
    if any(
        len(coord) != 3 or not all(isfinite(x) for x in coord)
        for coord in (base_ecef, initial_ecef)
    ):
        raise ValueError("base and initial ECEF must be finite XYZ in meters")
    ref = min(observations, key=lambda obs: obs.sd_variance_m2)
    others = [o for o in observations if o is not ref]
    observed = [
        o.rover_code_m - o.base_code_m - (ref.rover_code_m - ref.base_code_m) for o in others
    ]
    base_diff = [
        _geometric(base_ecef, o.base_sat_ecef_m)[0] - _geometric(base_ecef, ref.base_sat_ecef_m)[0]
        for o in others
    ]
    covariance = tuple(
        tuple(
            ref.sd_variance_m2 + (o.sd_variance_m2 if i == j else 0.0) for j in range(len(others))
        )
        for i, o in enumerate(others)
    )

    def linearize(position):
        """Return h(x), H = dh/dx and v = y - h(x) for a fixed DD basis."""
        ref_range, ref_jac = _geometric(position, ref.rover_sat_ecef_m)
        modeled, design = [], []
        for o, diff in zip(others, base_diff, strict=True):
            distance, jac = _geometric(position, o.rover_sat_ecef_m)
            modeled.append(distance - ref_range - diff)
            design.append(tuple(a - b for a, b in zip(jac, ref_jac, strict=True)))
        residuals = [y - h for y, h in zip(observed, modeled, strict=True)]
        return modeled, design, residuals

    status_data = {
        "reference_satellite": ref.satellite,
        "satellites": satellites,
        "dd_covariance_m2": covariance,
    }
    position = initial_ecef
    try:
        for _ in range(10):
            _, design, residuals = linearize(position)
            fit = weighted_least_squares(design, residuals, covariance)
            position = tuple(x + dx for x, dx in zip(position, fit.correction, strict=True))
            if hypot(*fit.correction) < 1e-4:
                modeled, design, residuals = linearize(position)
                fit = weighted_least_squares(design, residuals, covariance)
                return CodeSolution(
                    epoch,
                    "code_dd",
                    position,
                    residuals=tuple(
                        CodeResidual(o.satellite, y, h, v)
                        for o, y, h, v in zip(others, observed, modeled, residuals, strict=True)
                    ),
                    position_covariance_m2=fit.covariance,
                    position_jacobian=tuple(design),
                    **status_data,
                )
    except WeakGeometryError:
        return CodeSolution(epoch, "weak_geometry", **status_data)
    return CodeSolution(epoch, "no_convergence", **status_data)
