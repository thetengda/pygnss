"""Native SP3 field and scientific round-trip coverage."""
from dataclasses import replace
from decimal import Decimal
from io import StringIO

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.sp3 import Sp3Reader, Sp3Writer
from pygnss.gnssio.models.time import TimeSystem


def sp3_fixture(version: str, *, velocity: bool = False, tail: str = "") -> str:
    mode = "V" if velocity else "P"
    first = f"#{version}{mode}2025  1  1  0  0  0.00000000      1 ORBIT IGS20 FIT  IGS"
    sat = "  1" if version == "a" else "G01"
    header = [
        first,
        "## 2347 259200.00000000   900.00000000 60676 0.0000000000000",
        "+    1   " + sat,
        "++       " + "  7",
    ]
    if version != "a":
        header.extend(["%c G  cc GPS", "%f  1.2500000  1.025000000", "/* original frame test"])
    data = [
        "*  2025  1  1  0  0  0.00000000",
        "P" + sat + "".join(f"{x:14.6f}" for x in (12345.25, -5432.0625, 0.0, 999999.0)) + tail,
    ]
    if velocity:
        if version != "a":
            data.append("EP  " + "  55" + " " + "  55" + " " + "  55" + " " + "    222" + " " + " 1234567")
        data.append("V" + sat + "".join(f"{x:14.6f}" for x in (15.625, -27.375, 2.0, -1.0)))
    return "\n".join([*header, *data, "EOF", ""])


@pytest.mark.parametrize("version", ["a", "c", "d"])
def test_sp3_native_units_sentinels_and_roundtrip(version, tmp_path):
    result = Sp3Reader.parse(StringIO(sp3_fixture(version, velocity=True)))
    assert result.version == version
    assert result.header.interval_s == 900
    assert result.header.start.system is TimeSystem.GPS
    assert result.header.orbit_accuracy_exponents == (7,)
    pos, vel = result.records
    assert pos.satellite == "G01"
    assert pos.xyz == (Decimal("12345.25"), Decimal("-5432.0625"), None)
    assert pos.xyz_si == (Decimal("12345250"), Decimal("-5432062.5"), None)
    assert pos.clock is None
    assert vel.xyz_si == (Decimal("1.5625"), Decimal("-2.7375"), Decimal("0.2"))
    assert vel.clock_si == Decimal("-1e-10")
    if version != "a":
        assert pos.correlation_stddev == (55, 55, 55, 222)
        assert pos.correlation_scaled == (1234567, None, None, None, None, None)
    path = tmp_path / "copy.sp3.gz"
    Sp3Writer.write(result, path)
    reread = Sp3Reader.read(path)
    assert reread.header == result.header
    for before, after in zip(result.records, reread.records, strict=True):
        assert (before.xyz, before.clock, before.raw_correlation) == (after.xyz, after.clock, after.raw_correlation)


def test_sp3_flags_unknown_records_and_numeric_edit():
    flags = list(" " * 21)
    for i, c in ((14, "E"), (15, "P"), (18, "M"), (19, "P"), (20, "X")):
        flags[i] = c
    source = sp3_fixture("d", tail="".join(flags)).replace("EOF", "ZZ experimental\nEOF")
    data = Sp3Reader.parse(StringIO(source))
    p = next(data.records)
    assert p.clock_event and p.clock_predicted and p.orbit_maneuver and p.orbit_predicted
    assert p.raw_tail.endswith("X")
    assert data.epochs[0].unknown_lines == ("ZZ experimental",)
    updated = replace(data, epochs=(replace(data.epochs[0], records=(replace(p, clock=Decimal("1.5")),)),))
    output = StringIO()
    Sp3Writer.write(updated, output)
    parsed = Sp3Reader.parse(StringIO(output.getvalue()))
    assert next(parsed.records).clock_si == Decimal("1.5e-6")
    assert list(Sp3Reader.iter_epochs(StringIO(source))) == list(data.epochs)


@pytest.mark.parametrize(
    ("replace_text", "new_text", "message"),
    [
        ("EOF", "", "missing EOF"),
        ("     1 ORBIT", "     2 ORBIT", "declares 2"),
        ("2025  1  1  0  0  0.00000000\nP", "2025  1  2  0  0  0.00000000\nP", "disagrees"),
        ("PG01", "PG02", "absent"),
        ("PG01", "EPXX", "orphan"),
    ],
)
def test_sp3_rejects_inconsistent_records(replace_text, new_text, message):
    with pytest.raises(ParseError, match=message):
        Sp3Reader.parse(StringIO(sp3_fixture("d").replace(replace_text, new_text)))


def test_sp3_rejects_unimplemented_version():
    with pytest.raises(UnsupportedFormatError):
        Sp3Reader.parse(StringIO(sp3_fixture("b")))
