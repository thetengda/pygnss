"""Exercise GSDC formats through their public entry points."""

from io import StringIO

import pytest

from pygnss import gsdcio


@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        (
            (
                "MessageType,utcTimeMillis,Svid,SignalType,ArrivalTimeNanosSinceGpsEpoch,"
                "FullBiasNanos,RawPseudorangeMeters,CodeType,FutureColumn\n"
                "Raw,1654000000000,5,GPS_L1_CA,1338044818000000001,-1338044818000000001,"
                "24123456.02,C,0007\n"
            ),
            "device_gnss",
            {
                "ArrivalTimeNanosSinceGpsEpoch": 1338044818000000001,
                "FullBiasNanos": -1338044818000000001,
                "RawPseudorangeMeters": 24123456.02,
                "CodeType": "C",
                "FutureColumn": "0007",
            },
        ),
        (
            (
                "collectionName,phoneName,millisSinceGpsEpoch,constellationType,svid,signalType,rawPrM\n"
                "drive,Pixel4,1277080470000,1,7,GPS_L1,24123456.02\n"
            ),
            "derived",
            {"millisSinceGpsEpoch": 1277080470000, "svid": 7, "rawPrM": 24123456.02},
        ),
        (
            (
                "MessageType,utcTimeMillis,elapsedRealtimeNanos,MeasurementX,MeasurementY,"
                "MeasurementZ,BiasX,BiasY,BiasZ\nUncalGyro,1654000000000,54321,0,0.2,-0.3,,NaN,0\n"
            ),
            "device_imu",
            {
                "elapsedRealtimeNanos": 54321,
                "MeasurementX": 0.0,
                "BiasX": None,
                "BiasY": None,
                "BiasZ": 0.0,
            },
        ),
        (
            (
                "collectionName,phoneName,millisSinceGpsEpoch,latDeg,lngDeg,heightAboveWgs84EllipsoidM\n"
                "drive,Pixel4,1277080470000,37.2,-122.1,12\n"
            ),
            "ground_truth",
            {"latDeg": 37.2, "lngDeg": -122.1, "heightAboveWgs84EllipsoidM": 12.0},
        ),
        (
            (
                "MessageType,Provider,LatitudeDegrees,LongitudeDegrees,AltitudeMeters,UnixTimeMillis\n"
                "Fix,GT,37.2,-122.1,,1654000000000\n"
            ),
            "ground_truth",
            {"Provider": "GT", "UnixTimeMillis": 1654000000000, "AltitudeMeters": None},
        ),
        (
            "tripId,UnixTimeMillis,LatitudeDegrees,LongitudeDegrees\ndrive/phone,1000,37,-122\n",
            "submission",
            {"tripId": "drive/phone", "UnixTimeMillis": 1000},
        ),
        (
            "phone,millisSinceGpsEpoch,latDeg,lngDeg\ndrive_phone,1000,37,-122\n",
            "submission",
            {"phone": "drive_phone", "millisSinceGpsEpoch": 1000},
        ),
    ],
)
def test_csv_formats_preserve_native_fields(text, kind, expected):
    source = StringIO(text)
    (record,) = gsdcio.read(source)
    assert record.kind == kind
    assert {name: record.values[name] for name in expected} == expected
    assert not source.closed


def test_legacy_baseline_gzip(tmp_path):
    import gzip

    path = tmp_path / "baseline_locations_test.csv.gz"
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        stream.write("collectionName,phoneName,millisSinceGpsEpoch,latDeg,lngDeg,phone\n")
        stream.write("drive,Pixel4,1000,37.2,-122.1,drive_Pixel4\n")
    (row,) = gsdcio.read(path)
    assert row.kind == "baseline"
    assert row.values["phone"] == "drive_Pixel4"


def test_android_log_keeps_sections_and_source_units():
    text = (
        "# Version: example\n# Raw,utcTimeMillis,TimeNanos,Svid,Cn0DbHz\n"
        "# UncalAccel,utcTimeMillis,elapsedRealtimeNanos,UncalAccelXMps2\n"
        "# Status,UnixTimeMillis,Svid,UsedInFix\n"
        "# Future,Field\n"
        "Raw,100,1300000000000000001,7,39.5\n"
        "UncalAccel,100,135,0.25\nStatus,100,7,true\nFuture,0007\n"
    )
    rows = gsdcio.read(StringIO(text), kind="android_log")
    assert [row.message_type for row in rows] == ["Raw", "UncalAccel", "Status", "Future"]
    assert rows[0].values["TimeNanos"] == 1300000000000000001
    assert rows[1].values["UncalAccelXMps2"] == 0.25
    assert rows[2].values["UsedInFix"] is True
    assert rows[3].values["Field"] == "0007"
    assert rows[0].line == 6


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("tripId,UnixTimeMillis,LatitudeDegrees,LongitudeDegrees\na,1,2\n", "line 2"),
        ("tripId,UnixTimeMillis,LatitudeDegrees,LongitudeDegrees\na,1.5,2,3\n", "UnixTimeMillis"),
        ("tripId,UnixTimeMillis,LatitudeDegrees,LongitudeDegrees,tripId\n", "duplicate"),
        ("feature,target\n1,2\n", "unrecognized"),
    ],
)
def test_invalid_csv_fails_with_context(text, match):
    with pytest.raises(gsdcio.GsdcParseError, match=match):
        gsdcio.read(StringIO(text))


def test_discover_legacy_and_modern_trips_without_ground_truth_in_test(tmp_path):
    old = tmp_path / "train" / "drive1" / "Pixel4"
    new = tmp_path / "test" / "drive2" / "pixel5"
    for directory, names in (
        (
            old,
            (
                "Pixel4_derived.csv",
                "Pixel4_GnssLog.txt",
                "ground_truth.csv",
                "supplemental/Pixel4_GnssLog.20o",
                "supplemental/span.nmea",
            ),
        ),
        (new, ("device_gnss.csv", "device_imu.csv", "supplemental/gnss_log.txt")),
    ):
        for name in names:
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
    train = gsdcio.discover_trips(tmp_path, split="train")
    test = gsdcio.discover_trips(tmp_path, split="test")
    (a,), (b,) = train, test
    assert (a.drive, a.phone, a.split) == ("drive1", "Pixel4", "train")
    assert a.files["derived"] == old / "Pixel4_derived.csv"
    assert a.files["android_log"] == old / "Pixel4_GnssLog.txt"
    assert len(a.supplemental) == 2
    assert b.files["android_log"] == new / "supplemental/gnss_log.txt"
    assert "ground_truth" not in b.files


def test_2022_scientific_gps_nanoseconds_are_exact():
    text = (
        "MessageType,utcTimeMillis,Svid,SignalType,ArrivalTimeNanosSinceGpsEpoch,"
        "ReceivedSvTimeNanosSinceGpsEpoch\n"
        "Raw,1654000000000,5,GPS_L1,1.3169013794399647e+18,1.3036860509160827e+18\n"
    )
    (row,) = gsdcio.read(StringIO(text))
    assert row.values["ArrivalTimeNanosSinceGpsEpoch"] == 1316901379439964700
    assert row.values["ReceivedSvTimeNanosSinceGpsEpoch"] == 1303686050916082700
