"""Public-reader behavior and numeric spot checks for metadata and auxiliary products."""

import os
import re
from decimal import Decimal
from html import unescape
from io import StringIO
from pathlib import Path

import pytest

from pygnss.gnssio.core.exceptions import ParseError
from pygnss.gnssio.formats.auxiliary import (
    BlqReader,
    GptReader,
    IersC04Reader,
    IersFinalsReader,
    VmfReader,
)
from pygnss.gnssio.formats.metadata import (
    GeodesyMLReader,
    JsonMetadataReader,
    SiteLogReader,
    SumReader,
    YamlMetadataReader,
)

FINALS = "73 1 2 41684.00 I  0.120733 0.009786  0.136966 0.015902  I 0.8084178 0.0002710  0.0000 0.1916  P    -0.766    0.199    -0.720    0.300   .143000   .137000   .8075000   -18.637    -3.667"


def test_site_log_fields_and_multiline():
    report = SiteLogReader.parse(
        StringIO("""ABPO00MDG Site Information Form (site log)
https://files.igs.org/pub/station/general/sitelog_instr_v2.0.txt
1. Site Identification
    Site Name : ABPO
              : Madagascar
3. GNSS Receivers
3.1 Receiver Type : TEST GNSS
    Firmware Version : 3.14
""")
    )
    assert report.version == "2.0"
    assert report.sections[0].get("Site Name") == "ABPO\nMadagascar"
    assert report.receivers[0].get("Receiver Type") == "TEST GNSS"


def test_geodesyml_closes_dtd_and_extracts_records():
    doc = '<GeodesyML xmlns="urn:geodesyml/0.5"><siteLog><gnssReceiver/></siteLog></GeodesyML>'
    parsed = GeodesyMLReader.parse(StringIO(doc))
    assert parsed.version == "0.5"
    assert len(parsed.receivers) == len(parsed.site_logs) == 1
    with pytest.raises(ParseError, match="DTD"):
        GeodesyMLReader.parse(StringIO('<!DOCTYPE root SYSTEM "file:///abc">' + doc))


def test_structured_metadata_json_yaml():
    assert JsonMetadataReader.parse(StringIO('{"accuracy": 0.123}')).data["accuracy"] == Decimal(
        "0.123"
    )
    with pytest.raises(ParseError, match="duplicate"):
        JsonMetadataReader.parse(StringIO('{"a": 1, "a": 2}'))
    pytest.importorskip("yaml")
    assert YamlMetadataReader.parse(StringIO("station: [ABPO, ALBH]")).data["station"] == [
        "ABPO",
        "ALBH",
    ]
    with pytest.raises(ParseError, match="duplicate"):
        YamlMetadataReader.parse(StringIO("a: 1\na: 2"))


def test_summary_preserves_rows():
    result = SumReader.parse(
        StringIO("IGS ORBIT COMBINATION SUMMARY\nSTATION METRICS:\nABPO +0.123\n")
    )
    assert result.sections[-1].heading == "STATION METRICS"
    assert result.sections[-1].source_lines == ("ABPO +0.123",)


def test_blq_amplitudes_and_phases():
    result = BlqReader.parse(
        StringIO("$$ HEADER\nOnsala\n" + (".001 " * 11 + "\n") * 3 + ("-0.9 " * 11 + "\n") * 3)
    )
    assert result.stations[0].amplitude_m[0][0] == Decimal("0.001")
    assert result.stations[0].phase_lag_deg[2][10] == Decimal("-0.9")
    with pytest.raises(ParseError, match="truncated"):
        BlqReader.parse(StringIO("Onsala\n" + (".001 " * 11 + "\n") * 5))


def test_gpt_version_and_groups():
    line = " ".join(str(i) for i in range(64))
    node = GptReader.parse(StringIO(line)).nodes[0]
    assert node.undulation_m == 22
    assert node.harmonics["north_hydrostatic"] == (44, 45, 46, 47, 48)
    assert node.unscale("a_h")[0] == Decimal("0.024")


def test_vmf_grid_and_station_without_header():
    text = """! Version: 1.0
! Data_types: VMF1 (lat lon ah aw zhd zwd)
! Epoch: 2024 01 01 00 00 0.0
90.0 0.0 0.00116218 0.00058075 2.3118 0.0115
"""
    product = VmfReader.parse(StringIO(text))
    assert product.version == "1.0"
    assert product.epoch.year == 2024
    assert product.records[0].parameters["zwd"] == Decimal("0.0115")
    station = VmfReader.parse(StringIO("ABPO 60310 0.001 0.0006 2.2 0.1 998 10.2 8.5"))
    assert station.layout == "station" and station.variant == "VMF3"


def test_finals_fixed_columns():
    result = IersFinalsReader.parse(StringIO(FINALS + "\n"))
    rec = result.records[0]
    assert rec.mjd_utc == Decimal(41684)
    assert rec.date_utc.year == 1973
    assert rec.ut1_utc_s == Decimal("0.8084178")
    assert rec.bulletin_b_dx_mas == Decimal("-18.637")


def test_c04_fixture_and_date_consistency():
    text = "# EOP 20u24 C04\n# dX dY\n2024 1 1 12 60310.5 " + " ".join(["0.01"] * 16)
    result = IersC04Reader.parse(StringIO(text))
    assert result.celestial_pole_columns == ("dX", "dY")
    assert result.records[0].hour_utc == 12
    with pytest.raises(ParseError, match="inconsistent"):
        IersC04Reader.parse(StringIO(text.replace("60310.5", "60310.0")))


@pytest.mark.skipif(
    not os.getenv("PYGNSS_AUX_DATA"), reason="official-file fixture directory not configured"
)
def test_real_auxiliary_products():
    root = Path(os.environ["PYGNSS_AUX_DATA"])
    audit = Path(os.environ["PYGNSS_AUDIT_INPUT"])
    for site in audit.glob("*.log"):
        if re.fullmatch(r"[a-z0-9]{9}_\d{8}", site.stem):
            with site.open(encoding="utf-8", errors="replace") as io:
                assert SiteLogReader.parse(io).station_id == site.stem.split("_")[0].upper()
    with (audit / "finals2000A.all").open() as io:
        assert len(IersFinalsReader.parse(io).records) > 10000
    with (root / "VMFG_20240101.H00").open() as io:
        assert len(VmfReader.parse(io).records) == 13104
    with (root / "gpt2_1w.grd").open() as io:
        assert len(GptReader.parse(io).nodes) == 64800
    html = (audit / "example_blq.html").read_text(encoding="latin1")
    blq = unescape(html.split("<code>")[1].split("</code>")[0].replace("<br>", ""))
    assert BlqReader.parse(StringIO(blq)).stations[0].amplitude_m[0][0] == Decimal("0.00366")
    with (root / "iers-c04.txt").open() as io:
        result = IersC04Reader.parse(io)
        assert len(result.records) > 20000
        assert result.records[0].ut1_utc_s == Decimal("0.0326338")
    html = (root / "official-report.html").read_text(encoding="utf-8")
    summary = unescape(re.sub(r"<[^>]+>", "", html.split("<PRE>")[1].split("</PRE>")[0]))
    report = SumReader.parse(StringIO(summary))
    assert report.version == "2.0" and report.gps_week == 2437
    day_0 = next(table for table in report.tables if table.identifier == "3.2437.0")
    assert day_0.gps_day == 0 and day_0.mjd == 61303
    with (root / "gpt3_5.grd").open() as io:
        gpt3 = GptReader.parse(io)
        assert len(gpt3.nodes) == 2592
        assert gpt3.version == "GPT3"
