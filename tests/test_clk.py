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


@pytest.mark.parametrize("version", ["3.00", "3.02", "3.04"])
def test_clk_write_round_trip(version, tmp_path):
    """Write fixed-column CLK records, preserving headers, zeros and absent sigmas."""
    from pygnss import gnssio

    identifier = "WTZR00DEU" if version == "3.04" else "WTZR"
    data = gnssio.read(StringIO(_clock(version, [
        f"AR {identifier} 2016 12 31 23 59 60.200000 6 -1.234567890123E-08 0",
        " 1E-12 0 -1E-22 2E-23",
        "AS G01 2016 12 31 23 59 60.200000 1 2.123456789012E-07",
    ], "UTC")))
    out = StringIO()
    gnssio.write(data, out, format="clk")
    lines = out.getvalue().splitlines()
    prefix = 5 if version == "3.04" else 0
    row = lines[-3]
    assert row[8 + prefix:12 + prefix] == "2016"
    assert row[24 + prefix:34 + prefix] == " 60.200000"
    assert row[40 + prefix:59 + prefix] == "-1.234567890123E-08"
    assert lines[-2][0].isspace()
    width = 65 if version == "3.04" else 60
    stamp = lines[len(data.header.raw_lines) - 1]
    assert stamp.startswith("Written by pygnss")
    assert stamp[width:] == "COMMENT"
    restored = gnssio.read(StringIO(out.getvalue()))
    assert restored.header.raw_lines[:-2] + restored.header.raw_lines[-1:] == data.header.raw_lines
    assert restored.records == data.records
    again = StringIO()
    gnssio.write(restored, again, format="clk")
    assert again.getvalue() == out.getvalue()
    path = tmp_path / "rewritten.clk.gz"
    gnssio.write(data, path)
    assert path.read_bytes()[:2] == b"\x1f\x8b"
    assert gnssio.read(path) == restored


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        ({"rate_s_per_s": Decimal("1e-12")}, "omit a value"),
        ({"bias_s": Decimal("1.2345678901234e-8")}, "exactly in E19.12"),
        ({"bias_s": Decimal("NaN")}, "finite Decimal"),
        ({"identifier": "LONGSTATION"}, "identifier"),
        ({"data_type": "CR"}, "source header"),
    ],
)
def test_clk_write_rejects_invalid_edits_without_replacing_path(tmp_path, edit, reason):
    """Reject changes that cannot be represented without losses or header edits."""
    from dataclasses import replace

    from pygnss import gnssio

    data = gnssio.read(StringIO(_clock("3.02", [
        "AS G01 2025 01 01 00 00 0.000000 1 1.0",
    ])))
    changed = replace(data, records=(data.records[0], replace(data.records[0], **edit)))
    path = tmp_path / "existing.clk"
    path.write_bytes(b"keep this file intact")
    with pytest.raises(ParseError, match=reason):
        gnssio.write(changed, path)
    assert path.read_bytes() == b"keep this file intact"
    assert list(tmp_path.iterdir()) == [path]


def test_clk_write_rejects_epoch_scale_and_submicrosecond_edits():
    """Never change a record's declared time scale or silently round its epoch."""
    from dataclasses import replace

    from pygnss import gnssio

    data = gnssio.read(StringIO(_clock("3.00", [
        "AS G01 2025 01 01 00 00 0.000000 1 1.0",
    ])))
    record, = data.records
    for epoch, reason in (
        (replace(record.epoch, system=TimeSystem.UTC), "time system"),
        (replace(record.epoch, second=Decimal("0.0000001")), "CLK epoch"),
    ):
        changed = replace(data, records=(replace(record, epoch=epoch),))
        with pytest.raises(ParseError, match=reason):
            gnssio.write(changed, StringIO(), format="clk")


def test_clk_200_round_trip():
    """Write legacy short station IDs in their source revision."""
    from pygnss import gnssio

    source = _clock("2.00", [
        "AR WTZR 2021 08 29 00 00 0.000000 2 1.57157520006D-04 0",
    ])
    data = gnssio.read(StringIO(source))
    assert data.version == "2.00"
    assert data.records[0].identifier == "WTZR"
    assert data.records[0].bias_s == Decimal("1.57157520006e-4")
    out = StringIO()
    gnssio.write(data, out, format="clk")
    result = gnssio.read(StringIO(out.getvalue()), format="clk")
    assert result.version == "2.00" and result.records == data.records
    assert result.header.entries[-1][0] == "COMMENT"
    assert out.getvalue().splitlines()[-1][:8] == "AR WTZR "


@pytest.mark.parametrize("version", ["3.00", "3.02", "3.04"])
def test_clk_full_width_negative_continuation(version):
    """Accept native and historical layouts; write the revision's fixed columns."""
    from pygnss import gnssio

    identifier = "AREQ00PER" if version == "3.04" else "AREQ"
    first = f"AR {identifier} 1994 07 14 20 59  0.000000  6   -0.125000000000E+00 0"
    continuation = (
        "-1.250000000000E-02 -1.250000000000E-03 -1.250000000000E-04 -1.250000000000E-05"
    )
    canonical = "   " + continuation.replace(" ", "  ") if version == "3.04" else continuation
    assert len(canonical) == (85 if version == "3.04" else 79)
    for row in (canonical, continuation, " " + continuation):
        data = gnssio.read(StringIO(_clock(version, [first, row], types="1 AR")))
        record, = data.records
        assert record.rate_s_per_s == Decimal("-0.0125")
        assert record.acceleration_sigma_per_s == Decimal("-0.0000125")
        out = StringIO()
        gnssio.write(data, out, format="clk")
        first_out, continuation_out = out.getvalue().splitlines()[-2:]
        assert continuation_out == canonical
        if version == "3.04":
            assert first_out[45:64] == "-1.250000000000E-01"
            assert first_out[64:66] == "  "
            assert first_out[66:85] == " 0.000000000000E+00"
