"""Clock values, record types and version-specific metadata."""
from decimal import Decimal
from io import StringIO

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.clk import ClockReader
from pygnss.gnssio.models.time import TimeSystem


def _clock(version, body, time_system="GPS", types="3 AS AR MS"):
    width = 65 if version == "3.04" else 60
    def hdr(record, label):
        return f"{record:{width}s}{label}"
    return "\n".join([
        hdr(f"{version:<4}{'':17}C{'':20}G" if version == "3.04" else f"{version:>9}{'C':>12}", "RINEX VERSION / TYPE"),
        *([hdr(f"   {time_system}", "TIME SYSTEM ID")] if time_system else []),
        hdr(types, "# / TYPES OF DATA"),
        hdr("preserve", "EXTRA FIELD"),
        hdr("", "END OF HEADER"), *body,
    ]) + "\n"


@pytest.mark.parametrize("version", ["3.00", "3.02", "3.04"])
def test_clk_supported_versions(version):
    receiver = "WTZR00DEU" if version == "3.04" else "WTZR"
    payload = _clock(version, [
        f"AR {receiver} 2025 02 24 23 45 12.249999 6 -0.345678901234D-03 0.0",
        "     1.234567890123E-12 2.312345678901E-13 4.0E-21 9.0E-22",
        "AS G01 2025 02 24 23 45 12.249999 1 0.0",
        f"MS {receiver} 2025 02 24 23 45 12.249999 1 0.0",
    ])
    data = ClockReader.parse(StringIO(payload))
    assert data.version == version
    assert data.header.satellite_system == ("G" if version == "3.04" else None)
    assert ("EXTRA FIELD", "preserve") in data.header.entries
    ar, sat, ms = data.records
    assert ar.identifier == receiver
    assert ar.epoch.second == Decimal("12.249999")
    assert ar.epoch.system is TimeSystem.GPS
    assert ar.bias_s == Decimal("-0.345678901234e-3")
    assert ar.bias_sigma_s == 0
    assert ar.rate_s_per_s == Decimal("1.234567890123e-12")
    assert ar.acceleration_sigma_per_s == Decimal("9e-22")
    assert sat.identifier == "G01"
    assert sat.bias_s == 0 and sat.bias_sigma_s is None
    assert ms.data_type == "MS"
    assert tuple(ClockReader.iter_records(StringIO(payload))) == data.records


def test_clk_receiver_only_utc_leap_label():
    body = ["AR ABCD 2016 12 31 23 59 60.2 1 1e-3"]
    clk = ClockReader.parse(StringIO(_clock("3.02", body, "UTC", "1 AR")))
    assert clk.records[0].epoch.system is TimeSystem.UTC
    assert clk.records[0].epoch.second == Decimal("60.2")


@pytest.mark.parametrize("body", [
    ["AS G01 2025 01 01 00 00 0.1 3 1.0 0.0"],
    ["AS G01 2025 02 30 00 00 0.0 1 1.0"],
    ["AS G01 2025 01 01 00 00 0.1 1 NaN"],
    ["AS G01 2025 01 01 00 00 0.1 7 1.0 0.0"],
])
def test_clk_reports_bad_rows(body):
    with pytest.raises(ParseError, match="CLK line"):
        ClockReader.parse(StringIO(_clock("3.02", body)))


def test_clk_versions_and_truncation():
    with pytest.raises(UnsupportedFormatError):
        ClockReader.parse(StringIO(_clock("3.01", [])))
    with pytest.raises(ParseError, match="missing END OF HEADER"):
        ClockReader.parse(StringIO(_clock("3.04", []).replace("END OF HEADER", "")))


def test_clk_304_requires_time_system_only_in_strict_mode():
    raw = _clock("3.04", ["AS G01 2025 01 01 00 00 0.1 1 1.0"], time_system=None)
    with pytest.raises(ParseError, match="requires TIME SYSTEM ID"):
        ClockReader.parse(StringIO(raw))
    assert ClockReader.parse(StringIO(raw), strict=False).records[0].epoch.system is TimeSystem.UNKNOWN
