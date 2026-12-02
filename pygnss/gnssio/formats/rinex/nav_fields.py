"""Named views of RINEX navigation cells; source units and blanks are retained."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .nav import NavigationRecord


@dataclass(frozen=True, slots=True)
class NavigationField:
    """One named broadcast field in source units; None means missing or unitless."""

    name: str
    value: float | str | None
    unit: str | None


# The tokens enumerate fixed columns, not a packed list of nonblank values.
# "-" is an unnamed or spare position. Units are from RINEX 4.02 Appendix A.
_CLOCK = "af0:s af1:s/s af2:s/s^2"

def _kepler(first: str, reference: str, root: str = "sqrt_a") -> tuple[str, ...]:
    return (
        f"{first} crs:m delta_n:rad/s m0:rad",
        f"cuc:rad eccentricity cus:rad {root}:m^0.5",
        f"{reference} cic:rad omega0:rad cis:rad",
        "i0:rad crc:m omega:rad omega_dot:rad/s",
    )


def _state(x: str, y: str, z: str) -> tuple[str, ...]:
    return tuple(
        f"position_{axis}:km velocity_{axis}:km/s acceleration_{axis}:km/s^2 {last}"
        for axis, last in zip("xyz", (x, y, z), strict=True)
    )


_GPS_LNAV = (*_kepler("iode", "toe:s"), "idot:rad/s codes_l2 gps_week l2p_data_flag",
             "sv_accuracy:m sv_health tgd:s iodc", "transmission_time:s fit_interval:h")
_QZS_LNAV = (*_GPS_LNAV[:4], "idot:rad/s ephemeris_status_flags gps_week l2p_data_flag",
             _GPS_LNAV[5], "transmission_time:s fit_interval_flag")
_GAL = (*_kepler("iodnav", "toe:s"), "idot:rad/s data_sources week_number",
        "sisa:m sv_health bgd_e5a_e1:s bgd_e5b_e1:s", "transmission_time:s")
_BDS_LEGACY = (*_kepler("aode", "toe:s"), "idot:rad/s - bdt_week -",
               "sv_accuracy:m sv_health tgd_b1_b3:s tgd_b2_b3:s",
               "transmission_time:s aodc")
_NAVIC_LNAV = (*_kepler("iodec", "toe:s"), "idot:rad/s - navic_week -",
               "ura:m sv_health tgd:s", "transmission_time:s")
_CNAV_COMMON = (
    *_kepler("a_dot:m/s", "top:s", "sqrt_a0"),
    "idot:rad/s delta_n_dot:rad/s^2 urai_ned0 urai_ned1",
    "urai_ed sv_health tgd:s urai_ned2",
    "isc_l1ca:s isc_l2c:s isc_l5i5:s isc_l5q5:s",
)
_CNAV_LAST = "transmission_time:s wn_op flags"
_CNAV = (*_CNAV_COMMON, _CNAV_LAST)
_CNV2 = (*_CNAV_COMMON, "isc_l1cd:s isc_l1cp:s", _CNAV_LAST)
_BDS_CNAV = (*_kepler("a_dot:m/s", "toe:s", "sqrt_a0"),
             "idot:rad/s delta_n_dot:rad/s^2 satellite_type top:s",
             "sisai_oe sisai_ocb sisai_oc1 sisai_oc2")
_BDS_CNAV12_END = ("sismai sv_health integrity_flags iodc", "transmission_time:s - - iode")
_FDMA = (*_state("sv_health", "frequency_channel", "age_of_operation:d"),
         "status_flags delta_tau:s urai health_flags")
_SBAS = _state("sv_health", "ura:m", "iodn")
_GLONASS_CDMA = (
    "satellite_type source_flags aode:d aodc:d",
    "attitude_flag tin:s tau1:s tau2:s",
    "yaw:rad sign_flag angular_rate:rad/s angular_acceleration:rad/s^2",
    "max_angular_rate:rad/s phase_center_x:m phase_center_y:m phase_center_z:m",
    "urai_orbit urai_clock - transmission_time:s",
)
_NAVIC_L1NV = (*_kepler("a_dot:m/s", "iodec"),
               "idot:rad/s delta_n_dot:rad/s^2 - reference_signal_flag",
               "urai sv_health tgd_l1p_l5:s tgd_s_l5:s",
               "isc_s_l1p:s isc_l1d_l1p:s isc_l1p_s:s isc_l1d_s:s", "transmission_time:s")

_EPH = {
    ("G", "LNAV"): (_CLOCK, *_GPS_LNAV),
    ("J", "LNAV"): (_CLOCK, *_QZS_LNAV),
    ("G", "CNAV"): (_CLOCK, *_CNAV),
    ("G", "CNV2"): (_CLOCK, *_CNV2),
    ("J", "CNAV"): (_CLOCK, *_CNAV),
    ("J", "CNV2"): (_CLOCK, *_CNV2),
    ("E", "INAV"): (_CLOCK, *_GAL),
    ("E", "FNAV"): (_CLOCK, *_GAL),
    ("R", "FDMA"): ("clock_bias:s relative_frequency_bias frame_time:s", *_FDMA),
    ("R", "L1OC"): (_CLOCK, *_state("signal_health", "data_validity", "tgd_l2ocp:s"),
                    *_GLONASS_CDMA),
    ("R", "L3OC"): (_CLOCK, *_state("signal_health", "data_validity", "isc_l3ocp:s"),
                    *_GLONASS_CDMA),
    ("C", "D1"): (_CLOCK, *_BDS_LEGACY),
    ("C", "D2"): (_CLOCK, *_BDS_LEGACY),
    ("C", "CNV1"): (_CLOCK, *_BDS_CNAV, "isc_b1cd:s - tgd_b1cp:s tgd_b2ap:s",
                    *_BDS_CNAV12_END),
    ("C", "CNV2"): (_CLOCK, *_BDS_CNAV, "- isc_b2ad:s tgd_b1cp:s tgd_b2ap:s",
                    *_BDS_CNAV12_END),
    ("C", "CNV3"): (_CLOCK, *_BDS_CNAV, "sismai sv_health integrity_flags tgd_b2bi:s",
                    "transmission_time:s"),
    ("I", "LNAV"): (_CLOCK, *_NAVIC_LNAV),
    ("I", "L1NV"): (_CLOCK, *_NAVIC_L1NV),
    ("S", "SBAS"): ("clock_bias:s relative_frequency_bias:s/s transmission_time:s", *_SBAS),
}
_LEGACY_PROFILES = {
    "G": (_CLOCK, *_GPS_LNAV),
    "E": (_CLOCK, *_GAL),
    "C": (_CLOCK, *_BDS_LEGACY),
    "J": (_CLOCK, *_GPS_LNAV[:-1], "transmission_time:s fit_interval_flag"),
    "I": (_CLOCK, *_NAVIC_LNAV),
    "S": _EPH[("S", "SBAS")],
    "R": _EPH[("R", "FDMA")][:-1],
}


def _legacy_layout(version: str | None, system: str) -> tuple[str, ...] | None:
    """Select published 2.x/3.x records without inventing message labels."""
    if version in {"2.00", "2.01", "2.10", "2.11", "2.12"}:
        # GPS added a fit interval in 2.10. Until then the cell was spare.
        if system == "G":
            return (
                (_CLOCK, *_GPS_LNAV[:-1], "transmission_time:s")
                if version < "2.10" else _LEGACY_PROFILES["G"]
            )
        if system == "R":
            return _LEGACY_PROFILES["R"]
        if system == "S" and version >= "2.10":
            # 2.10 uses GPS seconds of day and an accuracy code. 2.11
            # redefines time as seconds of week, URA in metres and adds IODN.
            if version == "2.10":
                return ("clock_bias:s relative_frequency_bias:s/s frame_time:s",
                        *_state("sv_health", "ura_code", "-"))
            return _LEGACY_PROFILES["S"]
        if version == "2.12" and system == "E":
            return _LEGACY_PROFILES["E"]
        if version == "2.12" and system == "J":
            return (
                _CLOCK, *_GPS_LNAV[:4], "idot:rad/s codes_l2 gps_week -",
                _GPS_LNAV[5], _GPS_LNAV[6],
            )
        return None
    if version not in {"3.00", "3.01", "3.02", "3.03", "3.04", "3.05"}:
        return None
    if system == "R" and version == "3.05":
        return _EPH[("R", "FDMA")]
    if system == "J" and version == "3.02":
        qzss = _LEGACY_PROFILES["J"]
        return (*qzss[:5], "idot:rad/s codes_l2 gps_week -", *qzss[6:])
    if (system in {"C", "J"} and version < "3.02") or (system == "I" and version < "3.03"):
        return None
    return _LEGACY_PROFILES.get(system)


_STO_MESSAGES = {"LNAV", "FDMA", "IFNV", "D1D2", "SBAS", "CNVX", "L1NV", "LXOC"}
_EOP_MESSAGES = {"LNAV", "CNVX", "L1NV", "LXOC"}
_EOP = (
    "xp:arcsec xp_rate:arcsec/d xp_acceleration:arcsec/d^2",
    "- yp:arcsec yp_rate:arcsec/d yp_acceleration:arcsec/d^2",
    "transmission_time:s delta_ut1:s delta_ut1_rate:s/d delta_ut1_acceleration:s/d^2",
)
_KLOBUCHAR = (
    "alpha0:s alpha1:s/semicircle alpha2:s/semicircle^2",
    "alpha3:s/semicircle^3 beta0:s beta1:s/semicircle beta2:s/semicircle^2",
    "beta3:s/semicircle^3",
)
_NEQUICK_G = ("ai0:sfu ai1:sfu/deg ai2:sfu/deg^2", "disturbance_flags")
_BDGIM = ("alpha1:TECU alpha2:TECU alpha3:TECU",
          "alpha4:TECU alpha5:TECU alpha6:TECU alpha7:TECU", "alpha8:TECU alpha9:TECU")
_ION = {
    ("G", "LNAV", None): _KLOBUCHAR,
    ("G", "CNVX", None): _KLOBUCHAR,
    ("C", "D1D2", None): _KLOBUCHAR,
    ("C", "CNVX", None): _BDGIM,
    ("I", "LNAV", None): _KLOBUCHAR,
    ("E", "IFNV", None): _NEQUICK_G,
    ("R", "LXOC", None): ("c_a c_f107 c_ap",),
    **{("J", message, area): _KLOBUCHAR
       for message in ("LNAV", "CNVX") for area in (None, "WIDE", "JAPN")},
    ("I", "L1NV", "KLOB"): (
        "iodk", "alpha0:s alpha1:s/semicircle alpha2:s/semicircle^2 alpha3:s/semicircle^3",
        _KLOBUCHAR[1].split(" ", 1)[1] + " " + _KLOBUCHAR[2],
        "longitude_min:deg longitude_max:deg latitude_min:deg latitude_max:deg",
    ),
    ("I", "L1NV", "NEQN"): (
        "iodn", *(row for i in range(1, 4) for row in (
            f"a0_{i}:sfu a1_{i}:sfu/deg a2_{i}:sfu/deg^2 idf_{i}",
            f"longitude_min_{i}:deg longitude_max_{i}:deg modip_min_{i}:deg modip_max_{i}:deg",
        )),
    ),
}


def _bind(layout, rows) -> tuple[NavigationField, ...]:
    """Name only recognized physical slots; leave spare data in the raw grid."""
    fields = []
    for spec, row in zip(layout, rows, strict=True):
        for token, value in zip(spec.split(), row):
            if token != "-":
                name, _, unit = token.partition(":")
                fields.append(NavigationField(name, value, unit or None))
    return tuple(fields)


def describe_navigation(record: "NavigationRecord") -> tuple[NavigationField, ...]:
    """Describe a known layout, without inferring names for unknown messages."""
    source, message = record.source[:1], record.message_type
    kind, subtype = record.record_type, record.subtype
    rows = (record.clock_fields, *record.orbit_lines)
    layout = None
    if kind == "EPH" and subtype is None:
        layout = (
            _legacy_layout(record.rinex_version, source) if message is None
            else _EPH.get((source, message))
        )
    elif kind == "ION":
        layout = _ION.get((source, message, subtype))
    elif kind == "EOP" and source in {"G", "R", "C", "J", "I"} and message in _EOP_MESSAGES and subtype is None:
        layout = _EOP
    elif kind == "STO" and message in _STO_MESSAGES and subtype is None and len(rows) == 2:
        header = record.raw_lines[1]
        # 23 characters of epoch, then three 1X,A18 text slots (Table A33).
        text = tuple(header[start:start + 18].strip() or None for start in (24, 43, 62))
        return _bind(("time_offset_code sbas_id utc_id",
                      "transmission_time:s a0:s a1:s/s a2:s/s^2"), (text, rows[1]))
    return _bind(layout, rows) if layout and len(layout) == len(rows) else ()
