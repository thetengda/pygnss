"""Independent fixed-column examples and optional archive cross-checks."""

import gzip
import os
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.rinex import RinexReader, compress_crinex, decompress_crinex
from pygnss.gnssio.models.time import TimeSystem


def h(payload, label):
    return f"{payload:60}{label:20}\n"


def hdr(version, kind, system=""):
    return h(f"{version:>9}{'':11}{kind}{'':19}{system}", "RINEX VERSION / TYPE")


def codes3(system, codes):
    return h(
        f"{system}  {len(codes):3d} " + "".join(f"{c:>3} " for c in codes), "SYS / # / OBS TYPES"
    )


def codes2(codes):
    return h(f"{len(codes):6d}" + "".join(f"{c:>6}" for c in codes), "# / TYPES OF OBSERV")


def epoch3(flag, n, tail="", offset=""):
    return f"> 2025 01 01 00 00  1.1234567  {flag}{n:3d}{'':6}{offset:>15}{tail}\n"


def obs_field(value=None, lli="", ssi=""):
    return (f"{value:14.3f}" if value is not None else " " * 14) + f"{lli}{ssi}".ljust(2)


def test_modern_quality_clock_missing_and_unknown_header():
    s = hdr("3.05", "O", "M") + codes3("G", ["C1C", "L1C", "S1C"])
    s += h("DBHZ", "SIGNAL STRENGTH UNIT")
    s += h("future extension", "FUTURE RECORD") + h("", "END OF HEADER")
    s += epoch3(0, 1, offset="+0.000000001")
    s += "G04" + obs_field(0.0) + obs_field(-25.5, "2", "7") + obs_field() + "\n"
    data = RinexReader.parse(StringIO(s))
    assert data.version == "3.05"
    assert data.header.get("FUTURE RECORD")[0].strip() == "future extension"
    (epoch,) = data.observations
    assert epoch.epoch.second == Decimal("1.1234567")
    assert epoch.receiver_clock_offset_s == Decimal("0.000000001")
    (satellite,) = epoch.satellites
    assert satellite.satellite == "G04"
    a, b, c = satellite.signals
    assert (a.code, a.value, a.unit, a.lli) == ("C1C", 0, "m", None)
    assert (b.code, b.value, b.unit, b.lli, b.ssi) == ("L1C", -25.5, "cycle", 2, 7)
    assert a.is_missing and c.value is None and c.is_missing
    assert not b.is_missing and c.unit == "dB-Hz"


def test_rinex402_pico_seconds_and_event_type_update():
    s = hdr("4.02", "O", "G") + codes3("G", ["C1C"]) + h("", "END OF HEADER")
    s += epoch3(4, 1) + codes3("G", ["L1C", "S1C"])
    s += epoch3(0, 1, tail=" 89123") + "G01" + obs_field(1.25, "1", "9") + "\n"
    event, epoch = list(RinexReader.iter_records(StringIO(s)))
    assert event.flag == 4 and event.event_records[0].label == "SYS / # / OBS TYPES"
    assert epoch.epoch.second == Decimal("1.123456789123")
    assert [x.code for x in epoch.satellites[0].signals] == ["L1C", "S1C"]


def test_rinex2_wrapped_satellites_and_observables():
    codes = ["C1", "L1", "D1", "S1", "P2", "L2"]
    s = hdr("2.11", "O", "G") + codes2(codes) + h("", "END OF HEADER")
    s += (
        " 99 12 31 23 59 59.0000000  0 13"
        + "".join(f"G{i:02d}" for i in range(1, 13))
        + "\n"
        + " " * 32
        + "G13\n"
    )
    s += (5 * obs_field(10.5) + "\n" + obs_field(42, "1", "8") + "\n") * 13
    (epoch,) = RinexReader.parse(StringIO(s)).observations
    assert epoch.epoch.year == 1999
    assert len(epoch.satellites) == 13
    assert epoch.satellites[-1].satellite == "G13"
    assert epoch.satellites[-1].signals[-1].lli == 1


def test_rinex_nav_v3_glonass_extra_line_305():
    field = lambda x: f"{x:19.12E}".replace("E", "D")
    first = "R01 2025 01 01 00 00 00" + "".join(map(field, (-1e-5, 2e-12, 0)))
    orbit = "    " + "".join(map(field, (-1.0, 2.0, 0.0, -7.0))) + "\n"
    source = hdr("3.05", "N", "M") + h("", "END OF HEADER") + first + "\n" + orbit * 4
    (a,) = RinexReader.parse(StringIO(source)).navigation
    assert a.source == "R01" and a.epoch.system is TimeSystem.GLO
    assert a.clock_fields == (-1e-5, 2e-12, 0.0)
    assert a.orbit_lines[-1] == (-1.0, 2.0, 0.0, -7.0)
    assert {field.name for field in a.named_fields} >= {"delta_tau", "status_flags"}
    with pytest.raises(ParseError, match="continuation"):
        RinexReader.parse(StringIO(source[: -len(orbit)]))


def test_nav4_sto_and_unknown_preserved():
    def f(x):
        return f"{x:19.12E}"

    d = hdr("4.02", "N", "M") + h("", "END OF HEADER")
    d += "> STO G01 CNVX\n" + "    2025 01 01 00 00 00 GPUT\n"
    d += "    " + "".join(f(x) for x in (6, 7, 1e-9, 0)) + "\n"
    d += "> FOO G01 TEST\nraw payload\n"
    a, b = list(RinexReader.iter_records(StringIO(d)))
    assert (a.record_type, a.source, a.message_type) == ("STO", "G01", "CNVX")
    assert a.epoch.year == 2025 and a.orbit_lines[0] == (6, 7, 1e-9, 0)
    assert b.raw_lines[-1] == "raw payload"
    assert b.named_fields == ()


@pytest.mark.parametrize(
    "version,date",
    [
        ("2.11", " 99 12 31 23 59 30"),
        ("3.00", " 99 12 31 23 59 30"),
        ("3.01", " 99 12 31 23 59 30"),
        ("3.02", " 1999 12 31 23 59 30"),
        ("3.05", " 1999 12 31 23 59 30"),
        ("4.02", " 1999 12 31 23 59 30"),
    ],
)
def test_met_versions_and_nullable_values(version, date):
    s = hdr(version, "M") + codes2(["PR", "TD", "HR"])
    s += h("", "END OF HEADER") + date + " 1013.2        100.0\n"
    (m,) = RinexReader.parse(StringIO(s)).meteorology
    assert m.epoch.year == 1999
    assert [x.value for x in m.samples] == [1013.2, None, 100.0]
    assert [x.unit for x in m.samples] == ["hPa", "degC", "%"]


def test_malformed_rejected_and_header_inspection_does_not_read_body():
    start = hdr("3.04", "O", "G") + codes3("G", ["C1C"])
    with pytest.raises(ParseError, match="END OF HEADER"):
        RinexReader.parse(StringIO(start))
    with pytest.raises(ParseError, match="EOF"):
        RinexReader.parse(StringIO(start + h("", "END OF HEADER") + epoch3(0, 1)))
    with pytest.raises(UnsupportedFormatError, match="4.99"):
        RinexReader.parse_header(StringIO(hdr("4.99", "O", "G")))
    stream = StringIO(start + h("", "END OF HEADER") + "unparsed sentinel\n")
    assert RinexReader.parse_header(stream).version == "3.04"
    assert stream.readline() == "unparsed sentinel\n"


@pytest.fixture
def archive():
    value = os.getenv("PYGNSS_RINEX_ARCHIVE")
    if value is None:
        pytest.skip("set PYGNSS_RINEX_ARCHIVE to directory with the BKG archive members")
    return Path(value)


def test_bkg_observation_full_day_against_original_fields(archive):
    pytest.importorskip("hatanaka")
    path = archive / "WTZR00DEU_R_20250010000_01D_30S_MO.crx.gz"
    with gzip.open(path, "rt", encoding="ascii") as fh:
        actual = RinexReader.parse(fh)
    assert actual.header.compact_version == "3.0"
    assert len(actual.observations) == 2880
    expected_lli = 0
    original = decompress_crinex(gzip.decompress(path.read_bytes())).decode("ascii")
    raw = iter(original.splitlines())
    for line in raw:
        if line[60:].strip() == "END OF HEADER":
            break
    actual_count = 0
    for epoch in actual.observations:
        row = next(raw)
        assert row.startswith(">") and int(row[32:35]) == len(epoch.satellites)
        for satellite in epoch.satellites:
            row = next(raw)
            actual_count += 1
            assert row[:3] == satellite.satellite
            for i, obs in enumerate(satellite.signals):
                k = 3 + 16 * i
                raw_value = row[k : k + 14].strip()
                lli = row[k + 14 : k + 15].strip()
                ssi = row[k + 15 : k + 16].strip()
                expected_lli += int(bool(lli))
                assert obs.value == (float(raw_value) if raw_value else None)
                assert obs.lli == (int(lli) if lli else None)
                assert obs.ssi == (int(ssi) if ssi else None)
    assert actual_count == 137322 and expected_lli == 467656


@pytest.mark.parametrize(
    "name,version,count",
    [
        ("BRDC00IGS_R_20250010000_01D_MN.rnx.gz", "3.04", 24531),
        ("brd400_full.rnx.gz", "4.02", 20355),
    ],
)
def test_bkg_navigation_records(archive, name, version, count):
    path = archive / name
    with gzip.open(path, "rt", encoding="ascii") as fh:
        data = RinexReader.parse(fh)
    assert data.version == version
    assert len(data.navigation) == count
    assert {x.source[0] for x in data.navigation} == set("GRECJIS")
    if version == "4.02":
        assert {x.record_type for x in data.navigation} == {"EPH", "STO", "EOP", "ION"}
    else:
        assert data.navigation[0].source == "G01"
        assert data.navigation[0].clock_fields == (8.64546746016e-6, 3.64934749086e-11, 0.0)
        assert data.navigation[0].orbit_lines[1][3] == 5153.75524902


def test_hatanaka_round_trip_when_installed():
    pytest.importorskip("hatanaka")
    # A small standard-conforming RINEX 3 payload exercises the inverse
    # codec without keeping a proprietary executable or large archive here.
    payload = hdr("3.04", "O", "G") + codes3("G", ["C1C", "L1C"])
    payload += h("", "END OF HEADER") + epoch3(0, 1)
    payload += "G01" + obs_field(22995559.185) + obs_field(117335866.71, "0", "6") + "\n"
    compact = compress_crinex(payload.encode("ascii"))
    baseline = RinexReader.parse(StringIO(payload))
    restored = RinexReader.parse(StringIO(compact.decode("ascii")))
    assert restored.header.compact_version == "3.0"
    assert restored.observations == baseline.observations


@pytest.mark.parametrize(
    "name,version,count,is_obs",
    (
        ("07590920.05o", "2.10", 123, True),
        ("30400920.05o", "2.10", 121, True),
        ("07590920.05n", "2.10", 162, False),
        ("30400920.05n", "2.10", 164, False),
        ("brdc0910.09g", "2.01", 912, False),
        ("brdc1820.10n", "2.00", 421, False),
        ("brdc1830.10n", "2.00", 422, False),
    ),
)
def test_legacy_archive_and_compact_rinex_1(name, version, count, is_obs):
    base = os.getenv("PYGNSS_RINEX_LEGACY")
    if not base:
        pytest.skip("set PYGNSS_RINEX_LEGACY to the RTKLIB fixture directory")
    path = Path(base) / name
    original = RinexReader.read(path)
    assert original.version == version
    assert len(original.records) == count
    if is_obs:
        pytest.importorskip("hatanaka")
        encoded = compress_crinex(path.read_bytes())
        restored = RinexReader.parse(StringIO(encoded.decode("ascii")))
        assert restored.header.compact_version == "1.0"
        assert restored.records == original.records


def test_rinex4_navigation_named_fields_on_real_archive(archived):
    """Check fixed-column values and native units in a mixed RINEX 4.02 file."""
    from pygnss import gnssio

    source = archived("rinex/brd400_full.rnx.gz")
    nav = gnssio.read(source).navigation
    assert all(row.named_fields for row in nav)

    def fields(kind, system, message):
        row = next(n for n in nav if (n.record_type, n.source[0], n.message_type) == (
            kind, system, message,
        ))
        return {f.name: (f.value, f.unit) for f in row.named_fields}

    assert fields("EPH", "G", "LNAV")["sqrt_a"] == (5153.755249023, "m^0.5")
    assert fields("EPH", "R", "FDMA")["position_x"] == (-19191.14794922, "km")
    assert fields("EPH", "E", "INAV")["bgd_e5a_e1"] == (-5.122274160385e-9, "s")
    assert fields("EPH", "C", "CNV1")["isc_b1cd"] == (-8.731149137020e-10, "s")
    assert fields("EPH", "C", "CNV1")["tgd_b1cp"] == (9.487848728895e-9, "s")
    assert fields("EPH", "S", "SBAS")["iodn"] == (105, None)
    assert fields("STO", "G", "LNAV")["time_offset_code"] == ("GPUT", None)
    assert fields("STO", "G", "LNAV")["utc_id"] == ("UTC(USNO)", None)
    assert fields("EOP", "G", "CNVX")["delta_ut1"] == (4.588067531586e-2, "s")
    assert fields("ION", "E", "IFNV")["ai0"] == (162.25, "sfu")


@pytest.mark.parametrize(
    ("source", "message", "rows", "name", "value", "unit"),
    [
        ("G04", "CNV2", 9, "isc_l1cp", 82, "s"),
        ("R26", "L1OC", 8, "tgd_l2ocp", 34, "s"),
        ("R26", "L3OC", 8, "isc_l3ocp", 34, "s"),
        ("I10", "L1NV", 8, "reference_signal_flag", 54, None),
    ],
)
def test_rinex4_navigation_layouts_not_in_archive(source, message, rows, name, value, unit):
    """Use distinct slot values to detect layout shifts in newly named ephemerides."""
    nav = hdr("4.02", "N", "M") + h("", "END OF HEADER")
    nav += f"> EPH {source} {message}\n{source} 2025 01 01 00 00 00"
    nav += "".join(f"{x:19.12E}" for x in (1, 2, 3)) + "\n"
    nav += "".join(
        "    " + "".join(f"{(10 * row + column):19.12E}" for column in range(1, 5)) + "\n"
        for row in range(1, rows + 1)
    )
    record, = RinexReader.parse(StringIO(nav)).navigation
    field = next(field for field in record.named_fields if field.name == name)
    assert (field.value, field.unit) == (value, unit)


def test_rinex402_glonass_cdma_ionosphere_has_one_payload_row():
    """Table A40 puts all three LXOC coefficients on the epoch line."""
    from pygnss import gnssio

    payload = "    2025 01 01 00 00 00 1.250000000000E+00-2.500000000000E+00 3.750000000000E+00"
    source = (
        hdr("4.02", "N", "M") + h("", "END OF HEADER")
        + "> ION R26 LXOC\n" + payload + "\n> NEW G01 TEST\nopaque payload\n"
    )
    ion, other = gnssio.read(StringIO(source)).navigation
    assert ion.raw_lines == ("> ION R26 LXOC", payload)
    assert ion.orbit_lines == ()
    assert {f.name: (f.value, f.unit) for f in ion.named_fields} == {
        "c_a": (1.25, None), "c_f107": (-2.5, None), "c_ap": (3.75, None),
    }
    assert other.raw_lines[-1] == "opaque payload"
    assert tuple(gnssio.iter_records(StringIO(source))) == (ion, other)
