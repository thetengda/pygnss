"""Format registry. Import implementations only when selected."""

import importlib
from dataclasses import dataclass

from .exceptions import UnsupportedFormatError


@dataclass(frozen=True, slots=True)
class Format:
    """Qualified reader and optional writer definitions for a format family."""

    module: str
    reader: str
    binary: bool = False
    writer: str | None = None

    def resolve(self):
        """Import and return the registered reader."""
        return getattr(importlib.import_module(f"pygnss.gnssio.formats.{self.module}"), self.reader)

    def resolve_writer(self):
        """Import the registered writer or reject a read-only format."""
        if not self.writer:
            raise UnsupportedFormatError(f"no writer implemented for {self.module}")
        return getattr(importlib.import_module(f"pygnss.gnssio.formats.{self.module}"), self.writer)


_BUILTIN = {
    "rinex": Format("rinex", "RinexReader", writer="RinexWriter"),
    "sp3": Format("sp3", "Sp3Reader", writer="Sp3Writer"),
    "clk": Format("clk", "ClockReader", writer="ClockWriter"),
    "erp": Format("erp", "ErpReader", writer="ErpWriter"),
    "antex": Format("antex", "AntexReader", writer="AntexWriter"),
    "ionex": Format("ionex", "IonexReader", writer="IonexWriter"),
    "sinex": Format("sinex", "SinexReader", writer="SinexWriter"),
    "bia": Format("bia", "BiasSinexReader", writer="BiasSinexWriter"),
    "sinex-tro": Format("sinex_tro", "SinexTroReader", writer="SinexTroWriter"),
    "satellite-sinex": Format("sinex", "SatelliteSinexReader", writer="SatelliteSinexWriter"),
    "orbex": Format("orbex", "OrbexReader", writer="OrbexWriter"),
    "geo-sbas": Format("sbas", "GeoSbasReader"),
    "site-log": Format("metadata", "SiteLogReader"),
    "geodesyml": Format("metadata", "GeodesyMLReader"),
    "sum": Format("metadata", "SumReader"),
    "json": Format("metadata", "JsonMetadataReader"),
    "yaml": Format("metadata", "YamlMetadataReader"),
    "rtcm3": Format("rtcm", "RtcmReader", True),
    "rtcm2": Format("rtcm", "Rtcm2Reader", True),
    "igs-ssr": Format("ssr", "IgsSsrReader", True),
    "binex": Format("binex", "BinexReader", True),
    "nmea": Format("nmea", "NmeaReader"),
    "leap-seconds": Format("leap_seconds", "LeapSecondsReader"),
    "blq": Format("auxiliary", "BlqReader"),
    "vmf": Format("auxiliary", "VmfReader"),
    "gpt": Format("auxiliary", "GptReader"),
    "iers-c04": Format("auxiliary", "IersC04Reader"),
    "iers-finals": Format("auxiliary", "IersFinalsReader"),
}
_ALIASES = {
    "obs": "rinex",
    "nav": "rinex",
    "met": "rinex",
    "crinex": "rinex",
    "rtcm": "rtcm3",
    "clock": "clk",
    "obx": "orbex",
    "atx": "antex",
    "tro": "sinex-tro",
    "bias-sinex": "bia",
    "bsx": "bia",
}
_READER_NAMES = {entry.reader: code for code, entry in _BUILTIN.items()}


def supported_formats() -> tuple[str, ...]:
    """Return registered format identifiers, not a guarantee of full spec coverage."""
    return tuple(sorted(_BUILTIN))


def lookup(code: str) -> tuple[str, Format]:
    """Return the canonical identifier and reader definition for a code or alias."""
    code = code.lower().replace("_", "-")
    code = _ALIASES.get(code, code)
    if code not in _BUILTIN:
        raise UnsupportedFormatError(f"no reader implemented for {code}")
    return code, _BUILTIN[code]


def exported_reader(name: str):
    """Resolve a public reader name without loading all parser modules."""
    if name not in _READER_NAMES:
        raise AttributeError(name)
    return lookup(_READER_NAMES[name])[1].resolve()
