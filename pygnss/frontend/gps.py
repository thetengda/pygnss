"""GPS LNAV broadcast orbit and L1 C/A clock, following IS-GPS-200."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import atan2, cos, isfinite, sin, sqrt

from pygnss.gnssio import Epoch, TimeSystem
from pygnss.gnssio.formats.rinex import NavigationRecord

C = 299792458.0
GPS_L1_WAVELENGTH_M = C / 1575420000.0
OMEGA_E = 7.2921151467e-5
_MU = 3.986005e14
_RELATIVITY = -4.442807633e-10
_WEEK = 604800
_REQUIRED = (
    "af0",
    "af1",
    "af2",
    "crs",
    "delta_n",
    "m0",
    "cuc",
    "eccentricity",
    "cus",
    "sqrt_a",
    "toe",
    "cic",
    "omega0",
    "cis",
    "i0",
    "crc",
    "omega",
    "omega_dot",
    "idot",
    "gps_week",
    "sv_health",
    "tgd",
)


def gps_seconds(epoch: Epoch) -> Decimal:
    """Return GPST seconds from the GPS epoch, preserving fractional precision.

    Given the continuous GPS week W and time of week TOW in seconds,
    t = 604800 * W + TOW. Time scales other than GPST are rejected.
    """
    if epoch.system != TimeSystem.GPS:
        raise ValueError(f"GPS time required, got {epoch.system}")
    week, tow = epoch.to_week_tow()
    return week * _WEEK + tow


@dataclass(frozen=True, slots=True)
class GpsSatelliteState:
    """Satellite antenna position in transmit-time ECEF and L1 code clock bias."""

    ecef_m: tuple[float, float, float]
    clock_s: float


@dataclass(frozen=True, slots=True)
class GpsLnav:
    """A GPS broadcast ephemeris on a full-week GPS time axis."""

    satellite: str
    toe_s: Decimal
    toc_s: Decimal
    fit_half_s: float
    _values: tuple[float, ...]
    sv_health: int = 0

    @classmethod
    def from_rinex(cls, record: NavigationRecord) -> GpsLnav:
        """Convert a GPS LNAV record to the continuous GPST time axis.

        Keep the broadcast health so the caller can reject the selected record
        without falling back to an older healthy record.

        Toe_abs = 604800 * W + Toe, where W is the broadcast full GPS week
        and Toe is seconds of week. Toc_abs is the calendar clock epoch
        converted to GPS seconds. Reject |Toe_abs - Toc_abs| > 302400 s.
        For a usable fit duration F in hours, the half window is 1800 * F s;
        otherwise the half window defaults to 7200 s.
        """
        if (
            record.record_type != "EPH"
            or not record.source.startswith("G")
            or record.subtype not in (None, "LNAV")
            or record.epoch is None
        ):
            raise ValueError("not a GPS LNAV ephemeris")
        fields = {item.name: item.value for item in record.named_fields}
        if any(
            not isinstance(fields.get(key), (float, int)) or not isfinite(fields[key])
            for key in _REQUIRED
        ):
            raise ValueError("missing or nonfinite GPS LNAV fields")
        health = fields["sv_health"]
        if int(health) != health or not 0 <= health <= 63:
            raise ValueError("invalid GPS LNAV health field")
        toc = gps_seconds(record.epoch)
        toe = fields["toe"]
        week = fields["gps_week"]
        if (
            not week.is_integer()
            or week < 0
            or not 0 <= toe < _WEEK
            or fields["sqrt_a"] <= 0
            or not 0 <= fields["eccentricity"] < 1
        ):
            raise ValueError("invalid GPS LNAV orbital parameters")
        toe_s = Decimal(int(week) * _WEEK) + Decimal(str(toe))
        if abs(toe_s - toc) > _WEEK / 2:
            raise ValueError("GPS week is inconsistent with the clock epoch")
        fit = fields.get("fit_interval")
        half = 1800.0 * fit if isinstance(fit, (float, int)) and 1.0 < fit <= 72.0 else 7200.0
        return cls(
            record.source, toe_s, toc, half, tuple(float(fields[k]) for k in _REQUIRED), int(health)
        )

    def evaluate(self, transmit_gps_s: Decimal) -> GpsSatelliteState:
        """Propagate an LNAV orbit and evaluate the L1 C/A satellite clock.

        IS-GPS-200 LNAV user equations, with t, Toe_abs, and Toc_abs in GPST
        seconds. Toe is seconds of week, angles are radians, and XYZ is meters.
        A = sqrt_A**2, tk = t - Toe_abs, and dt = t - Toc_abs.

            M = M0 + (sqrt(mu / A**3) + delta_n) * tk
            E - e*sin(E) = M
            E_next = E + (M - E + e*sin(E)) / (1 - e*cos(E))
            v = atan2(sqrt(1 - e**2)*sin(E), cos(E) - e)
            phi = v + omega; cc = cos(2*phi); ss = sin(2*phi)
            u = phi + Cuc*cc + Cus*ss
            r = A*(1 - e*cos(E)) + Crc*cc + Crs*ss
            i = i0 + IDOT*tk + Cic*cc + Cis*ss
            O = Omega0 + (Omega_dot - omega_E)*tk - omega_E*Toe
            xp = r*cos(u); yp = r*sin(u)
            X = xp*cos(O) - yp*cos(i)*sin(O)
            Y = xp*sin(O) + yp*cos(i)*cos(O)
            Z = yp*sin(i)
            clock_s = af0 + af1*dt + af2*dt**2 + F*e*sqrt_A*sin(E) - TGD

        mu and omega_E are the broadcast GPS gravitational and rotation
        constants. F = -4.442807633e-10 s/sqrt(m) is the relativity coefficient;
        TGD and clock_s are in seconds. XYZ is in transmit-time ECEF, not the
        receiver-time frame. The L1 code correction is +c*clock_s in meters.
        Newton iteration stops at |E_next - E| < 1e-13 rad, or raises
        ValueError if not converged after 20 iterations.
        """
        (
            af0,
            af1,
            af2,
            crs,
            dn,
            m0,
            cuc,
            ecc,
            cus,
            sqrt_a,
            toe,
            cic,
            node0,
            cis,
            i0,
            crc,
            omega,
            ndot,
            idot,
            _,
            _,
            tgd,
        ) = self._values
        tk = float(transmit_gps_s - self.toe_s)
        dt = float(transmit_gps_s - self.toc_s)
        a = sqrt_a**2
        mean = m0 + (sqrt(_MU / a**3) + dn) * tk
        eccentric = mean
        for _ in range(20):
            step = (mean - eccentric + ecc * sin(eccentric)) / (1.0 - ecc * cos(eccentric))
            eccentric += step
            if abs(step) < 1e-13:
                break
        else:
            raise ValueError("GPS LNAV Kepler equation did not converge")
        v = atan2(sqrt(1.0 - ecc * ecc) * sin(eccentric), cos(eccentric) - ecc)
        phi = v + omega
        cc, ss = cos(2.0 * phi), sin(2.0 * phi)
        u = phi + cuc * cc + cus * ss
        radius = a * (1.0 - ecc * cos(eccentric)) + crc * cc + crs * ss
        inc = i0 + idot * tk + cic * cc + cis * ss
        node = node0 + (ndot - OMEGA_E) * tk - OMEGA_E * toe
        x, y = radius * cos(u), radius * sin(u)
        xyz = (
            x * cos(node) - y * cos(inc) * sin(node),
            x * sin(node) + y * cos(inc) * cos(node),
            y * sin(inc),
        )
        clock = af0 + dt * (af1 + dt * af2) + _RELATIVITY * ecc * sqrt_a * sin(eccentric) - tgd
        return GpsSatelliteState(xyz, clock)

    def at_code_transmit(self, receive_gps_s: Decimal, code_m: float) -> GpsSatelliteState:
        """Estimate GPST transmit time from the receive time tag and GPS L1 code.

        Given raw code P in meters and light speed c in m/s, start with
        t0 = t_rx - P/c. Evaluate the L1 satellite clock bias dt_sv(t0), then
        apply two fixed-point corrections t_(k+1) = t0 - dt_sv(t_k). Return the
        satellite state at the final transmit time, not at the receive epoch.
        """
        nominal = receive_gps_s - Decimal.from_float(code_m / C)
        state = self.evaluate(nominal)
        for _ in range(2):
            state = self.evaluate(nominal - Decimal.from_float(state.clock_s))
        return state
