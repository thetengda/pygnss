"""Validate Bias-SINEX writing via the public format API."""

import gzip
from dataclasses import replace
from decimal import Decimal
from io import StringIO

import pytest

from pygnss import gnssio
from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError

SAMPLES = [
    ("wum/WUM0MGXRAP_20261230000_01D_01D_OSB.BIA.gz", None),
    ("igs/CAS0OPSRAP_20243640000_01D_01D_DCB.BIA.gz", 5929),
    ("igs/COD0OPSFIN_20250010000_01D_01D_OSB.BIA.gz", 13244),
    ("igs/COD0OPSFIN_20262420000_01D_01D_OSB.BIA.gz", 14609),
]


@pytest.mark.parametrize(("name", "count"), SAMPLES)
def test_bias_write_real_archive(archived, tmp_path, name, count):
    source = archived(name)
    original = gnssio.read(source)
    assert original.records and (count is None or len(original.records) == count)
    dest = tmp_path / "output.bsx.gz"
    gnssio.write(original, dest)
    restored = gnssio.read(dest)
    assert restored.header == original.header
    assert restored.description == original.description
    assert restored.records == original.records
    lines = gzip.decompress(dest.read_bytes()).splitlines()
    prefix = b"* Written by pygnss"
    assert sum(row.startswith(prefix) for row in lines) == 1
    assert [row for row in lines if not row.startswith(prefix)] == (
        gzip.decompress(source.read_bytes()).splitlines()
    )


def _sample():
    row = (
        " OSB  G080 G01           L1C       2025:365:00000 2025:365:86400 "
        "cyc                      0                  4D-12"
    )
    # Explicit columns allow blank sigma and nonblank slope in the input.
    row = row[:70] + "0".rjust(21) + " " * 13 + "4D-12".rjust(21) + " " * 12 + " TAIL"
    return StringIO(
        "%=BIA 1.00 COD 2025:365:25965 IGS 2025:365:00000 2025:365:86400 A 1\n"
        "* top-level source comment\n"
        "+BIAS/DESCRIPTION\n"
        " TIME_SYSTEM                             G\n"
        " BIAS_MODE                               ABSOLUTE\n"
        "-BIAS/DESCRIPTION\n"
        "+EXTENSION/OTHER\n"
        " raw ancillary information\n"
        "-EXTENSION/OTHER\n"
        "+BIAS/SOLUTION\n"
        "* column headings\n" + row + "\n-BIAS/SOLUTION\n%ENDBIA\n"
    )


def test_bias_write_exact_numeric_edits_and_preserves_other_fields():
    original = gnssio.read(_sample())
    (row,) = original.records
    assert row.standard_deviation is None and row.slope == Decimal("4e-12")
    edited = replace(
        row,
        value=Decimal("-0.123456789012345"),
        standard_deviation=Decimal("0.00123456"),
        slope=None,
        slope_standard_deviation=Decimal(0),
    )
    dst = StringIO()
    gnssio.write(replace(original, biases=(edited,)), dst, format="bia")
    assert not dst.closed
    raw = next(line for line in dst.getvalue().splitlines() if line.startswith(" OSB "))
    assert raw[50:64] == "2025:365:86400"
    assert raw[70:91] == "-.123456789012345E+00"
    assert raw[92:103] == ".123456E-02"
    assert raw[104:125].isspace()
    assert raw[126:137] == ".000000E+00"
    assert raw[137:] == row.raw[137:]
    reread = gnssio.read(StringIO(dst.getvalue()))
    assert reread.records == (replace(edited, raw=raw),)
    assert reread.description == original.description
    again = StringIO()
    gnssio.write(reread, again, format="bia")
    assert again.getvalue() == dst.getvalue()


@pytest.mark.parametrize(
    "edit",
    [
        {"value": Decimal("1.2345678901234567")},
        {"value": Decimal("NaN")},
        {"unit": "ns"},
        {"prn": "G02"},
        {"end": None},
    ],
)
def test_bias_write_refuses_imprecise_or_reference_edit(tmp_path, edit):
    data = gnssio.read(_sample())
    dst = tmp_path / "existing.bia"
    dst.write_bytes(b"keep")
    with pytest.raises(ParseError):
        gnssio.write(replace(data, biases=(replace(data.records[0], **edit),)), dst)
    assert dst.read_bytes() == b"keep"
    assert list(tmp_path.iterdir()) == [dst]


def test_bias_writer_rejects_zip(tmp_path):
    dst = tmp_path / "output.bia.zip"
    with pytest.raises(UnsupportedFormatError, match="plain text or gzip"):
        gnssio.write(gnssio.read(_sample()), dst, format="bia")
    assert not dst.exists()
