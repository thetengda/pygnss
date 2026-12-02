"""Test same-version NAV and MET writing through gnssio's public API."""

from dataclasses import replace
from decimal import Decimal
from io import StringIO

import pytest

from pygnss import gnssio
from pygnss.gnssio.core.exceptions import ParseError


def _header(version, kind, additional=""):
    return (
        f"{f'{version:>9}{"":11}{kind}':60}RINEX VERSION / TYPE\n"
        + additional
        + f"{'':60}END OF HEADER\n"
    )


def _met_source(version, short=True):
    codes = ["PR", "TD", "HR", "ZW", "ZD", "ZT", "WD", "WS", "RI", "HI"]
    first = f"{f'{len(codes):6d}' + ''.join(f'{c:>6}' for c in codes[:9]):60}"
    more = f"{codes[9]:>12}"
    history = f"{first}# / TYPES OF OBSERV\n{more:60}# / TYPES OF OBSERV\n"
    return _header(version, "M", history) + (
        (" 25" if short else " 2025")
        + "  1  2  3  4  5"
        + "".join(
            value.rjust(7) for value in ("993.3", "-23.1", "", "0.0", "12.3", "56.7", "89.0", "1.0")
        )
        + "\n"
        + "        2.0    0.0\n"
    )


def test_met_writer_402_exact_columns_and_blanks():
    source = _met_source("4.02", short=False)
    product = gnssio.read(StringIO(source))
    out = StringIO()
    gnssio.write(product, out, format="rinex")
    assert out.getvalue().split("END OF HEADER\n")[1] == source.split("END OF HEADER\n")[1]
    assert gnssio.read(StringIO(out.getvalue())).records == product.records


def _nav_source():
    raw = ["R01 2025 01 02 03 04 05" + "".join(f"{x:19.12E}" for x in (-1e-4, 2e-12, 0))]
    raw += ["    " + "".join(f"{x:19.12E}" for x in (j, 2.0, 0.0, -7.0)) for j in range(1, 5)]
    return _header("3.05", "N") + "\n".join(raw) + "\n"


def test_nav_writer_305_preserves_glonass_fourth_row_and_source_version():
    source = _nav_source()
    product = gnssio.read(StringIO(source))
    out = StringIO()
    gnssio.write(product, out, format="rinex")
    assert out.getvalue().split("END OF HEADER\n")[1] == source.split("END OF HEADER\n")[1]
    actual = gnssio.read(StringIO(out.getvalue()))
    assert actual.version == "3.05"
    assert actual.records == product.records
    assert {f.name: f.value for f in actual.navigation[0].named_fields}["status_flags"] == 4


def test_nav_writer_edits_exact_ephemeris_values_in_place():
    product = gnssio.read(StringIO(_nav_source()))
    (record,) = product.navigation
    patched = (*record.orbit_lines[:-1], (5.0, -2.125e-9, None, -7.0))
    edit = replace(record, orbit_lines=patched)
    out = StringIO()
    gnssio.write(replace(product, records=(edit,)), out, format="rinex")
    (roundtrip,) = gnssio.read(StringIO(out.getvalue())).navigation
    assert roundtrip.orbit_lines == patched
    assert roundtrip.raw_lines[:-1] == record.raw_lines[:-1]
    assert roundtrip.raw_lines[-1] == (
        "     5.000000000000E+00-2.125000000000E-09                   -7.000000000000E+00"
    )


@pytest.mark.parametrize("value", [1.12345678901234, float("nan")])
def test_nav_writer_rejects_unrepresentable_edits_atomically(tmp_path, value):
    product = gnssio.read(StringIO(_nav_source()))
    (record,) = product.navigation
    changed = replace(record, clock_fields=(value, *record.clock_fields[1:]))
    dest = tmp_path / "existing.nav.gz"
    dest.write_bytes(b"keep")
    with pytest.raises(ParseError, match="E19.12"):
        gnssio.write(replace(product, records=(changed,)), dest)
    assert dest.read_bytes() == b"keep"


def test_nav_writer_regenerates_identity_and_fields_without_raw():
    product = gnssio.read(StringIO(_nav_source()))
    (record,) = product.navigation
    edited = replace(record, source="R02", clock_fields=(1.25e-4, *record.clock_fields[1:]),
                     raw_lines=())
    out = StringIO()
    gnssio.write(replace(product, records=(edited,)), out, format="rinex")
    assert gnssio.read(StringIO(out.getvalue())).navigation == (edited,)


@pytest.mark.parametrize(
    ("version", "short"),
    [
        ("2.00", True),
        ("2.01", True),
        ("2.10", True),
        ("2.11", True),
        ("2.12", True),
        ("3.00", True),
        ("3.01", True),
        ("3.02", False),
        ("3.03", False),
        ("3.04", False),
        ("3.05", False),
        ("4.00", False),
        ("4.01", False),
        ("4.02", False),
    ],
)
def test_met_writer_versions_and_exact_edits(version, short):
    product = gnssio.read(StringIO(_met_source(version, short)))
    (record,) = product.meteorology
    samples = (replace(record.samples[0], value=999.9), *record.samples[1:])
    out = StringIO()
    gnssio.write(replace(product, records=(replace(record, samples=samples),)), out, format="rinex")
    output = gnssio.read(StringIO(out.getvalue()))
    assert output.version == version
    assert output.meteorology[0].samples == samples
    assert output.meteorology[0].epoch == record.epoch


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"value": 1.23}, "F7.1"),
        ({"value": float("inf")}, "F7.1"),
        ({"code": "TD"}, "sample order"),
        ({"second": Decimal("5.1")}, "whole seconds"),
    ],
)
def test_met_writer_rejects_bad_edits(changes, message):
    product = gnssio.read(StringIO(_met_source("3.05", short=False)))
    (record,) = product.meteorology
    if "second" in changes:
        record = replace(record, epoch=replace(record.epoch, **changes))
    else:
        record = replace(
            record, samples=(replace(record.samples[0], **changes), *record.samples[1:])
        )
    with pytest.raises(ParseError, match=message):
        gnssio.write(replace(product, records=(record,)), StringIO(), format="rinex")


def test_nav_writer_edits_402_ephemeris_without_moving_message_marker():
    source = _nav_source().replace("3.05", "4.02").replace("\nR01 ", "\n> EPH R01 FDMA\nR01 ")
    data = gnssio.read(StringIO(source))
    (record,) = data.navigation
    out = StringIO()
    edited = replace(record, clock_fields=(-1.25e-4, *record.clock_fields[1:]))
    gnssio.write(replace(data, records=(edited,)), out, format="rinex")
    (actual,) = gnssio.read(StringIO(out.getvalue())).navigation
    assert actual.clock_fields == edited.clock_fields
    assert actual.raw_lines[0] == "> EPH R01 FDMA"
    assert actual.raw_lines[2:] == record.raw_lines[2:]


def test_nav_writer_keeps_future_rinex_4_payload_opaque():
    source = _header("4.02", "N") + "> FUT G01 NEW\n opaque text payload\n"
    data = gnssio.read(StringIO(source))
    out = StringIO()
    gnssio.write(data, out, format="rinex")
    assert out.getvalue().endswith("> FUT G01 NEW\n opaque text payload\n")
    assert gnssio.read(StringIO(out.getvalue())).records == data.records


@pytest.mark.parametrize(
    ("src", "target", "expected"),
    [
        ("legacy/07590920.05n", "legacy.05n", 162),
        ("legacy/brdc0910.09g", "legacy.09g", 912),
        ("rinex/BRDC00IGS_R_20250010000_01D_MN.rnx.gz", "mixed.nav.gz", 24531),
        ("rinex/brd400_full.rnx.gz", "mixed4.nav", 20355),
        ("rinex/wtzr1830.10m.Z", "wettzell.10m", 96),
        ("rinex/ACRG00GHA_R_20250010000_01D_05M_MM.rnx.gz", "accra.met.gz", 288),
        ("revisions/BIK000KGZ_R_20221420000_01D_05M_MM.rnx.gz", "bik0.met", 288),
    ],
)
def test_nav_met_archive_writes(src, target, expected, archived, tmp_path):
    data = gnssio.read(archived(src))
    assert len(data.records) == expected
    destination = tmp_path / target
    gnssio.write(data, destination)
    reread = gnssio.read(destination)
    assert reread.version == data.version
    assert reread.records == data.records
    assert tuple(h for h in reread.header.records if not h.raw.startswith("Written by pygnss")) == (
        data.header.records
    )


@pytest.mark.parametrize("kind", ["STO", "EOP", "ION"])
def test_nav_writer_generates_corrections_from_typed_records(kind, archived):
    data = gnssio.read(archived("rinex/brd400_full.rnx.gz"), format="rinex")
    record = next(r for r in data.navigation if r.record_type == kind)
    updated = (1.25, *record.orbit_lines[0][1:])
    edited = replace(record, raw_lines=(), orbit_lines=(updated, *record.orbit_lines[1:]))
    output = StringIO()
    gnssio.write(replace(data, records=(edited,)), output, format="rinex")
    assert gnssio.read(StringIO(output.getvalue())).navigation == (edited,)
