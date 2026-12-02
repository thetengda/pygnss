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


def test_gfz_rinex_400_compact_observations(archived):
    """Decode GFZ's parallel RINEX 4.00 archive, including native signal flags."""
    source = archived("revisions/BIK000KGZ_R_20221420000_01D_30S_MO.crx.gz")
    info = gnssio.inspect(source)
    assert (info.version, info.compression) == ("4.00", ("gzip", "hatanaka"))
    product = gnssio.read(source)
    assert len(product.records) == 2880
    first, last = product.records[0], product.records[-1]
    assert first.epoch == Epoch(2022, 5, 22, system=TimeSystem.GPS)
    assert last.epoch == Epoch(2022, 5, 22, 23, 59, Decimal(30), TimeSystem.GPS)
    c01 = next(satellite for satellite in first.satellites if satellite.satellite == "C01")
    signals = {signal.code: signal for signal in c01.signals}
    assert signals["C1P"].value is None
    assert signals["C2I"].value == 41028848.470
    assert (signals["L2I"].value, signals["L2I"].lli, signals["L2I"].ssi) == (
        213647959.837, 0, 5,
    )


def test_gfz_rinex_400_meteorology(archived):
    """Retain the complete archived GFZ series and channel order."""
    source = archived("revisions/BIK000KGZ_R_20221420000_01D_05M_MM.rnx.gz")
    product = gnssio.read(source)
    assert (product.version, len(product.records)) == ("4.00", 288)
    first, last = product.records[0], product.records[-1]
    assert first.epoch == Epoch(2022, 5, 22, system=TimeSystem.GPS)
    assert last.epoch == Epoch(2022, 5, 22, 23, 55, system=TimeSystem.GPS)
    assert [(sample.code, sample.value) for sample in first.samples] == [
        ("HR", 53.9), ("PR", 923.0), ("TD", 17.6),
    ]


def test_qzss_final_clk_302(archived):
    """Check satellite/station clock records, precise values and the QZS time tag."""
    product = gnssio.read(archived("revisions/qzf24170.clk"))
    assert product.version == "3.02"
    assert Counter(row.data_type for row in product.records) == {"AS": 9504, "AR": 40252}
    first, last = product.records[0], product.records[-1]
    assert (first.data_type, first.identifier, first.epoch) == (
        "AS", "G01", Epoch(2026, 5, 3, system=TimeSystem.QZS),
    )
    assert first.bias_s == Decimal("0.0002841588991777")
    assert first.bias_sigma_s == Decimal("2.526395216272E-11")
    assert (last.data_type, last.identifier, last.epoch) == (
        "AR", "QBRP", Epoch(2026, 5, 3, 23, 55, system=TimeSystem.QZS),
    )
    assert last.bias_s == Decimal("-3.606202096025E-8")


def test_noaa_cors_catalog_yaml(archived):
    """Check nested data catalogue metadata from a real GNSS network."""
    product = gnssio.read(archived("revisions/noaa-ncn.yaml"))
    assert product.format == "yaml"
    assert product.data["Name"] == "NOAA Continuously Operating Reference Stations (CORS) Network (NCN)"
    resource, = product.data["Resources"]
    assert resource["ARN"] == "arn:aws:s3:::noaa-cors-pds"
    assert resource["Region"] == "us-east-1"


@pytest.mark.parametrize(
    ("name", "satellites", "stations", "end_second", "first_bias", "last_bias"),
    [
        ("COD21730_v3.CLK.Z", 149760, 84891, 30, "0.157157520006E-03", "0.564962405097E-04"),
        ("COD21730_v3.CLK_05S.Z", 898560, 99291, 55, "0.157157519394E-03", "0.564962642999E-04"),
    ],
)
def test_code_final_clk_304(archived, name, satellites, stations, end_second, first_bias, last_bias):
    """Read archived 3.04 clocks with extended station IDs and optional sigmas."""
    source = archived(f"code-clk/{name}")
    assert gnssio.inspect(source, format="clk").version == "3.04"
    rows = iter(gnssio.iter_records(source, format="clk"))
    first = last = next(rows)
    counts = Counter([first.data_type])
    for last in rows:
        counts[last.data_type] += 1
    assert counts == {"AS": satellites, "AR": stations}
    assert (first.data_type, first.identifier, first.epoch) == (
        "AR", "BREW00USA", Epoch(2021, 8, 29, system=TimeSystem.GPS),
    )
    assert first.bias_s == Decimal(first_bias)
    assert first.bias_sigma_s == Decimal("0.178797413977E-10")
    assert (last.data_type, last.identifier, last.epoch) == (
        "AS", "R24", Epoch(2021, 8, 29, 23, 59, Decimal(end_second), TimeSystem.GPS),
    )
    assert last.bias_s == Decimal(last_bias)
    assert last.bias_sigma_s is None


def test_code_final_sinex_tro_200(archived):
    """Read CODE nine-character sites and scaled zenith/gradient values."""
    source = archived("code-tro/COD0OPSFIN_20250420000_01D_01H_TRO.TRO.gz")
    result = gnssio.read(source)
    assert (result.version, len(result.records)) == ("2.00", 7623)
    assert len({row.station for row in result.records}) == 307
    first, last = result.records[0], result.records[-1]
    assert (first.station, first.epoch) == (
        "ABMF00GLP", Epoch(2025, 2, 11, system=TimeSystem.GPS),
    )
    assert (last.station, last.epoch) == (
        "ZIMM00CHE", Epoch(2025, 2, 12, system=TimeSystem.GPS),
    )
    assert [(field.name, field.base_value) for field in first.fields] == [
        ("TROTOT", Decimal("2.4385")),
        ("STDDEV", Decimal("0.002")),
        ("TGNTOT", Decimal("-0.000014")),
        ("STDDEV", Decimal("0.000080")),
        ("TGETOT", Decimal("-0.000058")),
        ("STDDEV", Decimal("0.000084")),
    ]


def test_code_rapid_tro_snx_is_sinex(archived):
    """Use the header to route a TRO.SNX file to the geodetic SINEX reader."""
    source = archived("code-tro/COD0OPSRAP_20263290000_01D_02H_TRO.SNX")
    assert gnssio.inspect(source).format == "sinex"
    result = gnssio.read(source)
    assert (result.version, len(result.estimates)) == ("2.02", 683)
    counts = Counter(row.parameter for row in result.estimates)
    assert (counts["TROTOT"], counts["TGNTOT"], counts["TGETOT"]) == (176, 22, 22)
    assert "SOLUTION/NORMAL_EQUATION_MATRIX" in {block.name for block in result.blocks}


def test_live_igs_ssr_4076_capture(archived):
    """Decode the observed version-3 CNES messages without altering wire bytes."""
    source = archived("realtime/pygpsdata-NTRIP-4076.log")
    messages = gnssio.read(source, format="igs-ssr").messages
    assert [row.header.subtype for row in messages] == [23, 43, 63, 103, 201, 65, 25, 45, 65, 25, 45]
    assert {row.header.version_indicator for row in messages} == {3}
    assert [row.header.constellation for row in messages[:4]] == [
        "GPS", "GLONASS", "Galileo", "BeiDou",
    ]
    first_satellite = messages[0].satellites[0]
    assert (first_satellite.satellite_id, first_satellite.ephemeris_iod) == (2, 68)
    assert first_satellite.orbit_rac_m[0] == pytest.approx(-0.4242)
    assert first_satellite.clock_m_mps_mps2[0] == pytest.approx(-0.1775)
    first_bias_satellite = messages[6].satellites[0]
    assert first_bias_satellite.satellite_id == 2
    assert first_bias_satellite.biases[0].signal_tracking_id == 0
    assert first_bias_satellite.biases[0].value_m == pytest.approx(-3.32)
    layer, = messages[4].layers
    assert (layer.height_km, layer.degree, layer.order) == (450, 12, 12)
    assert layer.cosine[0] == pytest.approx((0, 0, 35.36))
    framed = gnssio.read(source, format="rtcm3", use_pyrtcm=False).records
    assert [row.message_type for row in framed] == [4076] * 11
    assert tuple(row.decoded for row in framed) == messages
