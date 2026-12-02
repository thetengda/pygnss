"""Round-trip observation products through the public RINEX writer."""

import gzip
from dataclasses import replace
from decimal import Decimal, localcontext
from io import StringIO

import pytest

from pygnss import gnssio
from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.rinex import RinexObsWriter, compress_crinex, decompress_crinex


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


@pytest.mark.parametrize(
    "version", ["3.00", "3.01", "3.02", "3.03", "3.04", "3.05", "4.00", "4.01", "4.02"]
)
def test_obs_writer_preserves_modern_source_version(version):
    data = gnssio.read(StringIO(_source(version)))
    out = StringIO()
    gnssio.write(data, out, format="rinex")
    assert out.getvalue().splitlines()[0][:9].strip() == version
    assert (
        out.getvalue().split("END OF HEADER\n")[1] == _source(version).split("END OF HEADER\n")[1]
    )
    assert gnssio.read(StringIO(out.getvalue())).records == data.records


def test_obs_writer_rejects_nav_not_obs():
    src = _header(f"{'3.04':>9}{'':11}N{'':19}G", "RINEX VERSION / TYPE")
    data = gnssio.read(StringIO(src + _header("", "END OF HEADER")))
    out = StringIO()
    with pytest.raises(UnsupportedFormatError, match="OBS"):
        RinexObsWriter.write(data, out)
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


@pytest.mark.parametrize("offset", [" " * 15, "-0.000000000001"])
def test_obs_writer_402_preserves_picoseconds_and_clock_in_separate_columns(offset):
    source = _source("4.02").replace(
        "> 2025 01 01 00 00  1.1234567  0  1       0.000000001234",
        "> 2025 01 01 00 00 59.9999999  0  1      " + offset + " 00009",
    )
    with localcontext() as ctx:
        ctx.prec = 8
        data = gnssio.read(StringIO(source))
        assert data.observations[0].epoch.second == Decimal("59.999999900009")
        out = StringIO()
        gnssio.write(data, out, format="rinex")
        row = out.getvalue().split("END OF HEADER\n")[1].splitlines()[0]
        assert row[18:29] == " 59.9999999"
        assert row[41:56] == offset
        assert row[56:] == " 00009"
        assert gnssio.read(StringIO(out.getvalue())).records == data.records


@pytest.mark.parametrize("tail", [" 000098", " 0099", "100009"])
def test_obs_402_rejects_malformed_picosecond_columns(tail):
    source = _source("4.02").replace("0.000000001234\n", "0.000000001234" + tail + "\n")
    with pytest.raises(ParseError, match="picosecond"):
        gnssio.read(StringIO(source))


@pytest.mark.parametrize(
    ("version", "second"),
    [
        ("3.04", "1.12345671"),
        ("4.01", "1.12345671"),
        ("4.02", "1.1234567891234"),
    ],
)
def test_obs_writer_rejects_subresolution_epoch_edits(version, second):
    data = gnssio.read(StringIO(_source(version)))
    first, *rest = data.observations
    first = replace(first, epoch=replace(first.epoch, second=Decimal(second)))
    with pytest.raises(ParseError, match="epoch seconds"):
        gnssio.write(replace(data, records=(first, *rest)), StringIO(), format="rinex")


def _source_v2(version, clock=" 0.000123456"):
    return (
        _header(f"{version:>9}{'':11}O{'':19}M", "RINEX VERSION / TYPE")
        + _header("     6    C1    L1    D1    S1    P2    L2", "# / TYPES OF OBSERV")
        + _header("", "END OF HEADER")
        + " 99 12 31 23 59 59.0000000  0 13"
        + "G01G02G03G04G05G06G07G08G09G10G11G12"
        + clock
        + "\n"
        + "                                R01\n"
        + ("        10.500  " * 5 + "\n" + "        42.00018\n") * 13
        + "                            4  1\n"
        + _header("     1    L1", "# / TYPES OF OBSERV")
        + " 00  1  1  0  0  0.0000000  6  1R01\n"
        + "         1.00000\n"
    )


@pytest.mark.parametrize("version", ["2.00", "2.01", "2.10", "2.11", "2.12"])
def test_obs_writer_legacy_wrapped_satellites_and_signals(version):
    source = _source_v2(version)
    data = gnssio.read(StringIO(source))
    out = StringIO()
    gnssio.write(data, out, format="rinex")
    rendered = out.getvalue()
    assert rendered.split("END OF HEADER\n")[1] == source.split("END OF HEADER\n")[1]
    restored = gnssio.read(StringIO(rendered))
    assert restored.records == data.records
    assert restored.version == version
    assert restored.observations[0].receiver_clock_offset_s == Decimal("0.000123456")
    assert restored.observations[0].satellites[-1].satellite == "R01"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"clock": Decimal("-0.0000000001")}, "clock offset"),
        ({"year": 2080}, "year"),
    ],
)
def test_obs_writer_legacy_rejects_nonrepresentable_time(changes, message):
    data = gnssio.read(StringIO(_source_v2("2.11")))
    first, *rest = data.observations
    first = (
        replace(first, receiver_clock_offset_s=changes["clock"])
        if "clock" in changes
        else replace(first, epoch=replace(first.epoch, year=changes["year"]))
    )
    with pytest.raises(ParseError, match=message):
        gnssio.write(replace(data, records=(first, *rest)), StringIO(), format="rinex")


def test_obs_writer_legacy_clock_with_fewer_than_12_satellites():
    source = _source_v2("2.11").replace(
        " 00  1  1  0  0  0.0000000  6  1R01\n",
        " 00  1  1  0  0  0.0000000  6  1R01" + " " * 33 + "-0.123456789\n",
    )
    data = gnssio.read(StringIO(source))
    out = StringIO()
    gnssio.write(data, out, format="rinex")
    assert out.getvalue().splitlines()[-2][68:80] == "-0.123456789"
    assert gnssio.read(StringIO(out.getvalue())).records == data.records


@pytest.mark.parametrize(
    ("source", "version", "epochs", "output"),
    [
        ("legacy/07590920.05o", "2.10", 123, "legacy.05o"),
        ("revisions/BIK000KGZ_R_20221420000_01D_30S_MO.crx.gz", "4.00", 2880, "modern.rnx.gz"),
    ],
)
def test_obs_writer_archived_non_305(source, version, epochs, output, archived, tmp_path):
    data = gnssio.read(archived(source))
    assert (data.version, len(data.observations)) == (version, epochs)
    target = tmp_path / output
    gnssio.write(data, target)
    restored = gnssio.read(target)
    assert restored.version == version
    assert restored.records == data.records
    assert restored.header.compact_version is None
    assert tuple(
        h for h in restored.header.records if not h.raw.startswith("Written by pygnss")
    ) == (data.header.records)
