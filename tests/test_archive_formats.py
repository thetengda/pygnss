"""Additional regression cases against published observations and receiver captures."""

from collections import Counter
from decimal import Decimal
from io import StringIO

import pytest

from pygnss import gnssio
from pygnss.gnssio.models import Epoch, TimeSystem


def test_bkg_wettzell_meteorology(archived):
    """Verify a real daily weather series and native pressure/temperature/humidity."""
    source = archived("rinex/wtzr1830.10m.Z")
    product = gnssio.read(source)
    assert product.version == "2.00"
    assert len(product.records) == 96
    first = product.records[0]
    assert first.epoch == Epoch(2010, 7, 2, system=TimeSystem.GPS)
    assert [(x.code, x.value, x.unit) for x in first.samples] == [
        ("PR", 947.8, "hPa"), ("TD", 19.9, "degC"), ("HR", 59.1, "%"),
    ]
    assert tuple(gnssio.iter_records(source)) == product.records


@pytest.mark.parametrize(
    ("name", "epochs", "start_second", "end_minute", "end_second"),
    [
        ("ACRG00GHA_R_20250010000_01D_05M_MM.rnx.gz", 288, 0, 55, 0),
        ("BAUT00DEU_R_20250010000_01D_10S_MM.rnx.gz", 8640, 2, 59, 51),
    ],
)
def test_bkg_rinex_305_meteorology(archived, name, epochs, start_second, end_minute, end_second):
    """Verify the full daily samples and exact RINEX 3.05 time fields."""
    product = gnssio.read(archived(f"rinex/{name}"))
    assert product.version == "3.05"
    assert len(product.records) == epochs
    assert product.records[0].epoch == Epoch(2025, 1, 1, second=start_second, system=TimeSystem.GPS)
    assert product.records[-1].epoch == Epoch(
        2025, 1, 1, 23, end_minute, end_second, TimeSystem.GPS
    )


@pytest.mark.parametrize(
    ("name", "fmt", "count", "message_ids"),
    [
        ("testglo.rtcm2", "rtcm2", 1706, {1, 3, 18}),
        ("testglo.rtcm3", "rtcm3", 429, {1004, 1005, 1012}),
        ("GMSD7_20121014.rtcm3", "rtcm3", 1143, {1077, 1087, 1117, 1127}),
        ("igsrts_ssr.rtcm3", "rtcm3", 1829, {1059, 1060, 1065, 1243}),
    ],
)
def test_real_rtcm_observations_and_corrections(archived, name, fmt, count, message_ids):
    """Exercise RTCM 2 recovery, RTCM 3 MSM7 and conventional RTCM SSR codes."""
    path = archived(f"realtime/{name}")
    product = gnssio.read(path, format=fmt, strict=False)
    assert len(product.records) == count
    assert message_ids <= {message.message_type for message in product.records}
    if fmt == "rtcm3":
        assert all(m.decoded is not None for m in product.records if m.message_type in message_ids)
    if name == "testglo.rtcm3":
        station = next(m.decoded for m in product.records if m.message_type == 1005)
        assert station.xyz_m == pytest.approx(
            (-3869297.5138, 3436571.3345, 3717369.3757), abs=1e-8, rel=0
        )


def test_real_nmea_positions(archived):
    """Decode actual RMC/GGA positions, sentence counts and time tags."""
    product = gnssio.read(archived("realtime/ref_L6_bnx.nmea"))
    assert len(product.records) == 7160
    first = product.records[0]
    assert first.kind == "RMC" and first.checksum is not None
    assert {x.kind for x in product.records} == {"RMC", "GGA"}
    assert first.values["longitude_deg"] == Decimal("140.08631934")
    assert first.values["epoch"] == Epoch(2019, 8, 27, 16, 0, Decimal(2), TimeSystem.UTC)


def test_real_geodesyml_station_log(archived):
    """Read a publisher's station metadata example without loading network schemas."""
    product = gnssio.read(archived("aux/MOBS.xml"))
    assert product.version == "0.5" and not product.schema_validated
    assert (len(product.site_logs), len(product.receivers), len(product.antennas)) == (1, 19, 3)


def test_real_gsi_binex_capture(archived):
    """Verify supported BINEX framing across real metadata, navigation and observations."""
    path = archived("realtime/0627022Q.bnx")
    product = gnssio.read(path, format="binex", strict=False)
    assert Counter(row.record_id for row in product.records) == {
        0x00: 83, 0x01: 244, 0x7E: 2, 0x7F: 3600,
    }
    assert product.records[0].epoch == Epoch(2025, 1, 22, 16, system=TimeSystem.GPS)


def test_real_igs20_solution(archived):
    """Check reference frame estimates and retain separately published discontinuities."""
    assert len(gnssio.read(archived("igs/IGS20.ssc")).estimates) == 8406
    discontinuities = gnssio.read(archived("igs/soln_IGS20.snx"))
    block = next(x for x in discontinuities.blocks if x.name == "SOLUTION/DISCONTINUITY")
    assert sum(1 for _ in block.records()) == 2046


def test_real_igs_station_metadata_json(archived):
    """Read the official network's station map and check known site metadata."""
    product = gnssio.read(archived("igs/IGSNetwork.json"))
    assert product.format == "json"
    assert len(product.data) > 300
    assert product.data["WTZR00DEU"]["CountryOrRegion"] == "DEU"
    assert product.data["ABMF00GLP"]["Latitude"] == "16.262"


def test_real_iana_leap_seconds(archived):
    """Check the published UTC-to-GPS offset against the 2017 transition."""
    path = archived("aux/leap-seconds.list")
    table = gnssio.read(path, format="leap-seconds")
    utc = Epoch(2017, 1, 1, system=TimeSystem.UTC)
    assert table.convert(utc, TimeSystem.GPS) == Epoch(
        2017, 1, 1, 0, 0, Decimal(18), TimeSystem.GPS
    )


def test_real_vmf3_global_grid(archived):
    """Verify the dimensions and first node of TU Wien's operational VMF3 grid."""
    product = gnssio.read(archived("aux/VMF3_20240101.H00"), format="vmf")
    assert (product.variant, product.layout, len(product.records)) == ("VMF3", "grid", 64800)
    first = product.records[0]
    assert (first.latitude_deg, first.longitude_deg) == (Decimal("89.5"), Decimal("0.5"))
    assert first.parameters["zhd"] == Decimal("2.3171")


def test_igs_geo_sbas_published_example(archived):
    """Verify the CNES/IGS format example, not a claim of full archive coverage."""
    source = archived("realtime/geo_sbas.txt").read_text(encoding="latin-1")
    first = source.index("     2.10           B SBAS DATA")
    example = source[first:].split("\n\nReferences", maxsplit=1)[0]
    product = gnssio.read(StringIO(example), format="geo-sbas")
    assert product.version == "2.10" and len(product.records) == 6
    row = product.records[0]
    assert (row.identifier, row.frame_type, row.receiver_index, len(row.data)) == (120, 2, 0, 32)
