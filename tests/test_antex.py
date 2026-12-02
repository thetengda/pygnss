from decimal import Decimal
from io import StringIO
import gzip
import os
from pathlib import Path

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.antex import AntexReader
from pygnss.gnssio.models.time import TimeSystem


def rec(label, value=""):
    return f"{value:60}{label}\n"


def angle(a, b, c):
    return "  " + "".join(f"{x:6.1f}" for x in (a, b, c))


def antex14():
    return "".join([
        rec("ANTEX VERSION / SYST", "     1.4            G"),
        rec("PCV TYPE / REFANT", "A"), rec("END OF HEADER"),
        rec("START OF ANTENNA"),
        rec("TYPE / SERIAL NO", f"{'BLOCK IIA':20}{'G01':20}{'G032':10}{'1992-079A':10}"),
        rec("DAZI", "     0.0"), rec("ZEN1 / ZEN2 / DZEN", angle(0, 2, 1)),
        rec("# OF FREQUENCIES", "     1"),
        rec("VALID UNTIL", "2008 10 16 23 59 59.9999999"),
        rec("START OF FREQUENCY", "   G01"),
        rec("NORTH / EAST / UP", f"{279:10.2f}{0:10.2f}{2253.47:10.2f}"),
        f"   NOAZI{-0.8:8.2f}{-0.9:8.2f}{-0.9:8.2f}\n",
        rec("END OF FREQUENCY", "   G01"), rec("END OF ANTENNA"),
    ])


def v2_calibration(kind):
    label = "OFFSET" if kind == "GAIN" else "X / Y / Z"
    data = f"{1:10.2f}" if kind == "GAIN" else "".join(f"{x:10.2f}" for x in (1, 2, 3))
    bands = "   G01   E01" if kind == "CODE" else "   G01"
    return "".join([
        rec("START OF CALIB"), rec("TYPE / # OF FREQS", f"{kind:10}{1:6}"),
        rec("DAZI", "   360.0"), rec("ZEN1 / ZEN2 / DZEN", angle(0, 2, 1)),
        rec(f"START OF {kind}", bands), rec(label, data), rec("COMMENT", "native units"),
        f"{0:8.1f}{3:8.2f}{'':8}{5:8.2f}\n",
        f"{360:8.1f}{3:8.2f}{'':8}{5:8.2f}\n",
        rec(f"END OF {kind}", bands), rec("END OF CALIB"),
    ])


def antex20():
    return "".join([
        rec("ANTEX VERSION", "     2.0"), rec("START OF HEADER"), rec("END OF HEADER"),
        rec("START OF ANTENNA"), rec("TYPE / SVN", f"{'BLOCK IIA':40}G032"),
        rec("ORIGIN", "COM"), *(v2_calibration(k) for k in ("PHASE", "CODE", "GAIN")),
        rec("END OF ANTENNA"),
    ])


def test_antex_14_phase_center_and_identity():
    d = AntexReader.parse(StringIO(antex14()))
    assert d.version == "1.4"
    assert (d.header.system, d.header.pcv_type) == ("G", "A")
    a, = d.antennas
    assert (a.prn, a.svn, a.cospar) == ("G01", "G032", "1992-079A")
    cal, = a.calibrations
    assert cal.valid_until.system == TimeSystem.GPS
    assert cal.valid_until.second == Decimal("59.9999999")
    p, = cal.patterns
    assert (p.offset, p.offset_label, p.unit) == ((279, 0, 2253.47), "NORTH / EAST / UP", "mm")
    assert p.rows[0].azimuth_deg is None
    assert p.rows[0].values == (-0.8, -0.9, -0.9)


def test_antex_20_native_xyz_group_delay_and_gain():
    a, = AntexReader.iter_records(StringIO(antex20()))
    assert (a.origin, a.prn, a.svn) == ("COM", None, "G032")
    phase, code, gain = [cal.patterns[0] for cal in a.calibrations]
    assert [x.kind for x in (phase, code, gain)] == ["PHASE", "CODE", "GAIN"]
    assert phase.offset == (1, 2, 3)
    assert code.bands == ("G01", "E01")
    assert gain.offset == (1,)
    assert gain.unit == "dB"
    assert gain.records == (("COMMENT", "native units"),)
    assert phase.rows[1].azimuth_deg == 360
    assert phase.rows[0].values == (3, None, 5)


def test_antex_14_optional_rms_pattern_without_offset():
    rms = "".join([
        rec("START OF FREQ RMS", "   G01"),
        f"   NOAZI{0.1:8.2f}{0.2:8.2f}{0.3:8.2f}\n",
        rec("END OF FREQ RMS", "   G01"),
    ])
    text = antex14().replace(rec("END OF ANTENNA"), rms + rec("END OF ANTENNA"))
    d = AntexReader.parse(StringIO(text))
    _, model = d.antennas[0].calibrations[0].patterns
    assert model.kind == "PHASE_RMS"
    assert model.offset is None
    assert model.rows[0].values == (0.1, 0.2, 0.3)


@pytest.mark.parametrize("text", [
    antex14().replace("END OF FREQUENCY", "END OF WRONG"),
    antex20().replace(f"{360:8.1f}", f"{0:8.1f}"),
    antex20().replace("START OF HEADER", "COMMENT"),
])
def test_antex_invalid(text):
    with pytest.raises(ParseError):
        AntexReader.parse(StringIO(text))


def test_antex_unsupported_version():
    with pytest.raises(UnsupportedFormatError):
        AntexReader.parse(StringIO(antex14().replace("1.4", "1.3", 1)))


@pytest.mark.parametrize("name, version", [("igs20.atx", "1.4"), ("igs20_2447_sat.atx2.gz", "2.0")])
def test_antex_igs_product(name, version):
    path = Path(os.environ.get("PYGNSS_ANTEX_FIXTURES", ".")) / name
    if not path.is_file():
        pytest.skip(f"optional IGS sample {name} not staged")
    d = AntexReader.read(path)
    assert d.version == version
    g032 = next(a for a in d.antennas if a.svn == "G032")
    g01 = next(p for p in g032.calibrations[0].patterns if ("G01",) == p.bands)
    assert g01.offset == (279, 0, 2253.47)
    assert g01.rows[0].values[:3] == (-0.8, -0.9, -0.9)


def test_antex_igs_receiver_product():
    path = Path(os.environ.get("PYGNSS_ANTEX_FIXTURES", ".")) / "igs20_2447_rcv.atx2.gz"
    if not path.is_file():
        pytest.skip("optional IGS receiver sample not staged")
    with gzip.open(path, "rt", encoding="ascii") as f:
        antennas = tuple(AntexReader.iter_records(f))
    assert len(antennas) == 512
    assert all(not a.is_satellite and a.calibrations for a in antennas)
