"""Conservative signatures with filename hints as fallback."""

import re
from pathlib import PurePath

from ..filename import strip_compression
from .exceptions import UnsupportedFormatError

_SUFFIXES = {
    "sp3": "sp3",
    "eph": "sp3",
    "clk": "clk",
    "erp": "erp",
    "atx": "antex",
    "atx2": "antex",
    "ionex": "ionex",
    "inx": "ionex",
    "snx": "sinex",
    "ssc": "sinex",
    "bia": "bia",
    "bsx": "bia",
    "tro": "sinex-tro",
    "tr0": "sinex-tro",
    "obx": "orbex",
    "rnx": "rinex",
    "crx": "rinex",
    "obs": "rinex",
    "nav": "rinex",
    "met": "rinex",
    "rtcm3": "rtcm3",
    "rtcm2": "rtcm2",
    "bnx": "binex",
    "binex": "binex",
    "nmea": "nmea",
    "sum": "sum",
    "json": "json",
    "yaml": "yaml",
    "yml": "yaml",
    "geodesyml": "geodesyml",
    "blq": "blq",
    "grd": "gpt",
}


def detect(prefix: bytes | str, filename="") -> str:
    """Choose the format from content signatures before consulting the filename."""
    if isinstance(prefix, bytes):
        if prefix.startswith((b"\xe2", b"\xc2")) and len(prefix) >= 4:
            return "binex"
        if prefix.startswith(b"\xd3") and len(prefix) >= 3 and not prefix[1] & 0xFC:
            return "rtcm3"
        prefix = prefix.decode("utf-8-sig", "replace")
    prefix = prefix.removeprefix("\ufeff")
    lines = prefix.splitlines()
    first = lines[0] if lines else ""
    if "RINEX VERSION / TYPE" in first:
        # Legacy and many current CLK files spell out the file type. Do not
        # confuse it with a RINEX 2 navigation type C.
        return "clk" if first[20:40].strip() in {"C", "CLOCK DATA"} else "rinex"
    if "CRINEX VERS   / TYPE" in first:
        return "rinex"
    for label, name in (("IONEX VERSION / TYPE", "ionex"), ("ANTEX VERSION / SYST", "antex")):
        if label in first:
            return name
    for pat, name in (
        ("%=SNX", "sinex"),
        ("%=BIA", "bia"),
        ("%=TRO", "sinex-tro"),
        ("%TRO", "sinex-tro"),
        ("%=ORBEX", "orbex"),
    ):
        if first.startswith(pat):
            return name
    if re.match(r"^#[abcd][PV]", first):
        return "sp3"
    if re.match(r"^\$[A-Z0-9]{5},", first):
        return "nmea"
    if (
        re.match(r"^\s*Version\s+[0-9]", first, re.IGNORECASE)
        and "MJD" in prefix
        and "UT1" in prefix
    ):
        return "erp"
    if prefix.lstrip().startswith(("{", "[")):
        return "json"
    if "GeodesyML" in prefix and prefix.lstrip().startswith("<"):
        return "geodesyml"
    if "Site Log" in first or "IGS Site Information Form" in prefix[:1000]:
        return "site-log"
    if ("VMF1" in prefix[:500] or "VMF3" in prefix[:500]) and first.startswith("!"):
        return "vmf"
    label, _ = strip_compression(PurePath(str(filename).replace("\\", "/")).name)
    if label.lower() == "leap-seconds.list":
        return "leap-seconds"
    upper = label.upper()
    if upper.startswith(("FINALS2000A", "FINALS.")):
        return "iers-finals"
    if upper.startswith(("EOP_20_C04", "EOP_14_C04")):
        return "iers-c04"
    if re.match(r"^VMF[13]", upper):
        return "vmf"
    suffix = label.rsplit(".", 1)[-1].lower()
    if re.fullmatch(r"\d{2}[odngmlpqh]", suffix):
        return "rinex"
    if re.fullmatch(r"\d{2}i", suffix):
        return "ionex"
    if re.fullmatch(r"\d{2}b", suffix):
        return "geo-sbas"
    try:
        return _SUFFIXES[suffix]
    except KeyError as exc:
        raise UnsupportedFormatError(
            "unrecognized GNSS data format; specify format explicitly"
        ) from exc
