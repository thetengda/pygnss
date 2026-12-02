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
    assert any("pygnss" in row for row in reread.header.comments)
    assert tuple(row for row in reread.header.raw_lines if not row.startswith("/*")) == tuple(
        row for row in result.header.raw_lines if not row.startswith("/*")
    )
    assert all(comment in reread.header.comments for comment in result.header.comments)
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


@pytest.mark.parametrize("version", ["a", "c", "d"])
def test_sp3_writer_stamp_respects_comment_limits(version):
    """Keep legacy slots and preserve the original comments while marking the writer."""
    source = sp3_fixture(version)
    rows = ["/* " + "A" * 57, "/* source agency", "/* " + "C" * 57, "/* " + "D" * 57]
    source = "\n".join(line for line in source.splitlines() if not line.startswith("/*")) + "\n"
    source = source.replace("*  2025", "\n".join(rows) + "\n*  2025")
    data = Sp3Reader.parse(StringIO(source))
    out = StringIO()
    Sp3Writer.write(data, out)
    text = out.getvalue()
    comments = [line for line in text.splitlines() if line.startswith("/*")]
    assert len(comments) == (5 if version == "d" else 4)
    assert all(len(line) <= (80 if version == "d" else 60) for line in comments)
    assert all(any(line.startswith(old) for line in comments) for old in rows)
    assert sum("pygnss" in line for line in comments) == 1
    reread = Sp3Reader.parse(StringIO(text))
    repeat = StringIO()
    Sp3Writer.write(reread, repeat)
    assert repeat.getvalue() == text


def test_sp3_c_full_header_keeps_every_original_comment():
    """Leave an already-full legacy header untouched rather than drop provenance."""
    rows = ["/* " + char * 57 for char in "ABCD"]
    source = sp3_fixture("c").replace("/* original frame test", "\n".join(rows))
    before = Sp3Reader.parse(StringIO(source))
    out = StringIO()
    Sp3Writer.write(before, out)
    assert Sp3Reader.parse(StringIO(out.getvalue())) == before


@pytest.mark.parametrize("suffix", [".sp3", ".sp3.gz"])
def test_sp3_failed_write_preserves_destination(tmp_path, suffix):
    """A late validation error must not replace an existing path."""
    from pygnss import gnssio

    data = gnssio.read(StringIO(sp3_fixture("c")))
    epoch, = data.epochs
    record, = epoch.records
    bad = replace(data, epochs=(replace(epoch, records=(replace(record, satellite="G99"),)),))
    path = tmp_path / ("existing" + suffix)
    path.write_bytes(b"original data")
    with pytest.raises(ParseError, match="disagrees"):
        gnssio.write(bad, path)
    assert path.read_bytes() == b"original data"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("compression", [".zip", ".Z", ".bz2", ".xz"])
def test_sp3_rejects_unsupported_output_compression(tmp_path, compression):
    """Do not publish plain bytes under an unsupported archive extension."""
    from pygnss import gnssio

    data = gnssio.read(StringIO(sp3_fixture("c")))
    path = tmp_path / ("output.sp3" + compression)
    with pytest.raises(UnsupportedFormatError, match="only plain text or gzip"):
        gnssio.write(data, path, format="sp3")
    assert not path.exists()


def test_sp3_correlation_serializes_structured_edits_without_raw():
    data = Sp3Reader.parse(StringIO(sp3_fixture("d", velocity=True)))
    block = data.epochs[0]
    p, v = block.records
    p = replace(p, correlation_stddev=(777, 55, 55, 222),
                correlation_scaled=(7654321, None, None, None, None, None),
                raw_correlation=None)
    v = replace(v, correlation_stddev=(3, 4, 5, 6),
                correlation_scaled=(None, -1234567, None, None, None, None))
    out = StringIO()
    Sp3Writer.write(replace(data, epochs=(replace(block, records=(p, v)),)), out)
    restored = tuple(Sp3Reader.parse(StringIO(out.getvalue())).records)
    for actual, edited in zip(restored, (p, v), strict=True):
        assert actual.correlation_stddev == edited.correlation_stddev
        assert actual.correlation_scaled == edited.correlation_scaled


def test_sp3_rejects_value_that_would_round():
    data = Sp3Reader.parse(StringIO(sp3_fixture("d")))
    block = data.epochs[0]
    p = block.records[0]
    p = replace(p, xyz=(Decimal("12345.1234567"), *p.xyz[1:]))
    with pytest.raises(ParseError, match="exact"):
        Sp3Writer.write(replace(data, epochs=(replace(block, records=(p,)),)), StringIO())


@pytest.mark.parametrize("change", [
    {"xyz": (Decimal(0), Decimal(1), Decimal(2))},
    {"clock": Decimal("999999.999999")},
])
def test_sp3_rejects_explicit_values_that_collide_with_missing(change):
    data = Sp3Reader.parse(StringIO(sp3_fixture("d")))
    block = data.epochs[0]
    changed = replace(block.records[0], **change)
    with pytest.raises(ParseError, match="sentinel"):
        Sp3Writer.write(replace(data, epochs=(replace(block, records=(changed,)),)), StringIO())
