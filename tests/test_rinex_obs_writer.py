"""Round-trip observation products through the public RINEX writer."""

import gzip
from dataclasses import replace
from decimal import Decimal
from io import StringIO

import pytest

from pygnss import gnssio
from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.rinex import compress_crinex, decompress_crinex


def _header(payload, label):
    return f"{payload:60}{label}\n"


def _source(version="3.05"):
    return (
        _header(f"{version:>9}{'':11}O{'':19}G", "RINEX VERSION / TYPE")
        + _header("G    3 C1C L1C S1C", "SYS / # / OBS TYPES")
        + _header("DBHZ", "SIGNAL STRENGTH UNIT")
        + _header("opaque", "FUTURE RECORD")
        + _header("", "END OF HEADER")
        + "> 2025 01 01 00 00  1.1234567  0  1       0.000000001234\n"
        + "G04         0.000         -25.50027                \n"
        + ">                              4  2\n"
        + _header("G    2 L1C S1C", "SYS / # / OBS TYPES")
        + _header("custom", "SIGNAL STRENGTH UNIT")
        + "> 2025 01 01 00 00  2.1234567  6  1\n"
        + "G04         1.00000        45.125  \n"
    )


def test_obs_writer_columns_and_events():
    data = gnssio.read(StringIO(_source()))
    out = StringIO()
    gnssio.write(data, out, format="rinex")
    rendered = out.getvalue()
    assert not out.closed
    body = rendered.split("END OF HEADER\n")[1].splitlines()
    assert body[0][18:29] == "  1.1234567"
    assert body[0][31:35] == "0  1"
    assert body[0][41:56] == " 0.000000001234"
    assert body[1] == "G04         0.000         -25.50027                "
    assert body[2][1:29].isspace()
    assert body[-1][17:19] == "00"
    assert any(
        row.startswith("Written by pygnss") and row[60:] == "COMMENT"
        for row in rendered.splitlines()
    )
    restored = gnssio.read(StringIO(rendered))
    assert restored.records == data.records
    assert restored.header.get("FUTURE RECORD") == data.header.get("FUTURE RECORD")
    assert restored.observations[-1].satellites[0].signals[-1].strength_unit == "custom"
    again = StringIO()
    gnssio.write(restored, again, format="rinex")
    assert again.getvalue() == rendered


@pytest.mark.parametrize("version", ["3.04", "4.02"])
def test_obs_writer_rejects_other_versions(version):
    data = gnssio.read(StringIO(_source(version)))
    out = StringIO()
    with pytest.raises(UnsupportedFormatError, match=r"3\.05"):
        gnssio.write(data, out, format="rinex")
    assert not out.getvalue()


@pytest.mark.parametrize(
    "edit",
    [
        {"value": 123.1234},
        {"value": float("nan")},
        {"value": 1e12},
        {"lli": 10},
        {"code": "L2W"},
    ],
)
def test_obs_writer_rejects_unrepresentable_edits(tmp_path, edit):
    data = gnssio.read(StringIO(_source()))
    first, event, slip = data.observations
    (sat,) = first.satellites
    bad = replace(sat.signals[1], **edit)
    changed = replace(sat, signals=(sat.signals[0], bad, sat.signals[2]))
    product = replace(data, records=(replace(first, satellites=(changed,)), event, slip))
    target = tmp_path / "existing.rnx.gz"
    target.write_bytes(b"keep")
    with pytest.raises(ParseError):
        gnssio.write(product, target)
    assert target.read_bytes() == b"keep"
    assert list(tmp_path.iterdir()) == [target]


def test_obs_writer_rejects_clock_below_picosecond_resolution():
    data = gnssio.read(StringIO(_source()))
    first, *rest = data.observations
    bad = replace(first, receiver_clock_offset_s=Decimal("0.0000000000001"))
    with pytest.raises(ParseError, match="clock offset"):
        gnssio.write(replace(data, records=(bad, *rest)), StringIO(), format="rinex")


@pytest.mark.parametrize("name", ["output.rnx.zip", "output.crx.gz", "output.25d.gz"])
def test_obs_writer_rejects_non_rinex_target(tmp_path, name):
    data = gnssio.read(StringIO(_source()))
    path = tmp_path / name
    with pytest.raises(UnsupportedFormatError, match="only produces plain or gzip RINEX"):
        gnssio.write(data, path, format="rinex")
    assert not path.exists()


def test_obs_writer_accepts_exact_edit(tmp_path):
    data = gnssio.read(StringIO(_source()))
    first, event, slip = data.observations
    (sat,) = first.satellites
    edited = replace(sat.signals[1], value=-24.001, lli=0, ssi=None)
    sat = replace(sat, signals=(sat.signals[0], edited, sat.signals[2]))
    data = replace(data, records=(replace(first, satellites=(sat,)), event, slip))
    path = tmp_path / "edited.obs"
    gnssio.write(data, path)
    assert gnssio.read(path).records == data.records


def test_obs_writer_full_wettzell_day(archived, tmp_path):
    source = archived("rinex/WTZR00DEU_R_20250010000_01D_30S_MO.crx.gz")
    data = gnssio.read(source)
    assert data.version == "3.05" and len(data.records) == 2880
    assert data.header.compact_version is not None
    destination = tmp_path / "wettzell.rnx.gz"
    gnssio.write(data, destination)
    assert destination.read_bytes().startswith(b"\x1f\x8b")
    result = gnssio.read(destination)
    assert result.records == data.records
    assert result.header.compact_version is None
    assert tuple(h for h in result.header.records if not h.raw.startswith("Written by pygnss")) == (
        data.header.records
    )
    # The independent RNXCMP codec must also accept the emitted fixed columns.
    plain = gzip.decompress(destination.read_bytes())
    recovered = decompress_crinex(compress_crinex(plain))
    assert gnssio.read(StringIO(recovered.decode("ascii"))).records == data.records
