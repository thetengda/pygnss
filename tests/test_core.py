"""Exercise the public gnssio seam without optional sample downloads."""

from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
import bz2
import gzip
import zipfile

import pytest

from pygnss import gnssio as g
from pygnss.gnssio.utils import convert_units


def test_detection_overrides_extension(tmp_path):
    name = tmp_path / "file.sp3"
    name.write_bytes(gzip.compress(b'{"zero": 0, "missing": null}'))
    assert g.inspect(name).format == "json"
    assert g.inspect(name).compression == ("gzip",)
    assert g.validate(name).is_valid
    assert not g.validate(name, format="sp3").is_valid
    assert g.read(name) == g.read(StringIO('{"zero": 0, "missing": null}'), format="json")


def test_binary_and_text_streams_remain_open():
    for stream in (StringIO('{"key": 3}'), BytesIO(bz2.compress(b'{"key": 3}'))):
        data = g.read(stream)
        assert not stream.closed
        assert data == g.read(StringIO('{"key": 3}'))


def test_zip_select_and_nested():
    source = BytesIO()
    with zipfile.ZipFile(source, "w") as z:
        z.writestr("one.json.gz", gzip.compress(b'{"value": 2}'))
        z.writestr("another.json", '{"value": 1}')
    source.seek(0)
    assert not g.validate(source).is_valid
    source.seek(0)
    assert g.inspect(source, member="one.json.gz").compression == ("zip", "gzip")
    source.seek(0)
    assert g.read(source, member="one.json.gz") == g.read(StringIO('{"value": 2}'))


def test_unsupported_writer_and_truncated_compression(tmp_path):
    with pytest.raises(g.UnsupportedFormatError):
        g.write({}, tmp_path / "unused.nmea")
    report = g.validate(BytesIO(b"\x1f\x8b"), format="json")
    assert not report.is_valid and report.errors[0].category == "compression"


def test_filename_product_and_legacy():
    name = g.parse_product_filename("COD0OPSFIN_20243660000_01D_05M_ORB.SP3.gz")
    assert (name.agency, name.start.day, name.start.month, name.interval_seconds) == (
        "COD",
        31,
        12,
        300,
    )
    assert (
        g.parse_product_filename("IGS0OPSFIN_20250010000_01D_00U_WTZR00DEU_TRO.TRO.gz").station
        == "WTZR00DEU"
    )
    assert g.parse_product_filename("igs22381.sp3.Z").gps_week == 2238
    with pytest.raises(g.ParseError):
        g.parse_product_filename("COD0OPSFIN_20253660000_01D_05M_ORB.SP3.gz")


def test_day_of_year_and_week():
    assert g.Epoch.from_year_doy(2024, 60).day == 29
    with pytest.raises(ValueError):
        g.Epoch.from_year_doy(2024, 0)
    epoch = g.Epoch.from_week_tow(0, "0.123456789012")
    assert epoch.to_week_tow() == (0, Decimal("0.123456789012"))
    assert g.Epoch(2000, 1, 1, 12).to_jd() == Decimal("2451545.0")
    assert g.Epoch.from_mjd("51544.5") == g.Epoch(2000, 1, 1, 12)


def test_leap_seconds_and_units():
    table = g.LeapSecondTable(((date(2015, 7, 1), 36), (date(2017, 1, 1), 37)))
    utc = g.Epoch(2016, 12, 31, 23, 59, "60.25", g.TimeSystem.UTC)
    gps = g.Epoch(2017, 1, 1, 0, 0, "17.25", g.TimeSystem.GPS)
    assert table.convert(utc, g.TimeSystem.GPS) == gps
    assert table.convert(gps, g.TimeSystem.UTC) == utc
    assert table.convert(gps, g.TimeSystem.BDT).second == Decimal("3.25")
    assert g.LeapSecondTable.read(StringIO("3644697600 36\n3692217600 37\n")).entries[-1] == (
        date(2017, 1, 1),
        37,
    )
    assert convert_units("1.125", "km", "m") == Decimal("1125")
    assert convert_units(None, "ns", "s") is None


def _nmea(body):
    mark = 0
    for b in body.encode("ascii"):
        mark ^= b
    return f"${body}*{mark:02X}\n"


def test_nmea_read_validate_and_stream():
    line = _nmea("GNGGA,123519.25,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,")
    sentence = next(g.iter_records(StringIO(line)))
    assert sentence.values["latitude_deg"] == Decimal("48.1173")
    assert sentence.values["altitude_msl_m"] == Decimal("545.4")
    report = g.validate(StringIO(line.replace("48", "49", 1)), format="nmea")
    assert not report.is_valid and "checksum mismatch" in report.errors[0].message


def test_registry_not_shadowed_by_package_import():
    from pygnss.gnssio import RinexReader, Sp3Reader

    assert RinexReader.__name__ == "RinexReader"
    assert Sp3Reader.__name__ == "Sp3Reader"
    assert {"rinex", "sp3", "rtcm3"} <= set(g.supported_formats())
