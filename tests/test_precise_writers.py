"""Public write/read integration for precise-product formats."""

from dataclasses import replace
from decimal import Decimal
from io import StringIO

import pytest
from test_erp import HEADER, ROW

from pygnss import gnssio
from pygnss.gnssio.core.exceptions import ParseError


def test_erp_numeric_edit():
    """Persist a native-unit value and distinguish a zero from a trailing blank."""
    data = gnssio.read(StringIO(HEADER + " ".join(ROW.split()[:12])), format="erp")
    record = data.records[0]
    values = record.values[:1] + (Decimal(123456),) + record.values[2:]
    output = StringIO()
    gnssio.write(replace(data, records=(replace(record, values=values),)), output, format="erp")
    assert not output.closed and output.getvalue().startswith("version 2\n")
    assert "Written by pygnss" in output.getvalue()
    result = gnssio.read(StringIO(output.getvalue()), format="erp")
    assert result.records[0].x_pole_arcsec == Decimal("0.123456")
    assert result.records[0].raw("UTsig") == 0
    assert result.records[0].raw("Yrt") is None


def test_erp_atomic_failure(tmp_path):
    """An ambiguous internal blank must not overwrite the destination."""
    data = gnssio.read(StringIO(HEADER + ROW), format="erp")
    record = data.records[0]
    values = record.values[:12] + (None,) + record.values[13:]
    path = tmp_path / "product.erp.gz"
    path.write_bytes(b"previous product")
    with pytest.raises(ParseError):
        gnssio.write(replace(data, records=(replace(record, values=values),)), path)
    assert path.read_bytes() == b"previous product"

def test_ionex_native_map_edit():
    """Retain auxiliary metadata, native grids and missing codes after editing TEC."""
    from test_ionex import ionex

    original = gnssio.read(StringIO(ionex(3)), format="ionex")
    tec = original.maps[0]
    values = (199, 9999, -25)
    edited = replace(tec, rows=(replace(tec.rows[0], raw_values=values), *tec.rows[1:]))
    out = StringIO()
    gnssio.write(replace(original, maps=(edited, *original.maps[1:])), out, format="ionex")
    result = gnssio.read(StringIO(out.getvalue()), format="ionex")
    assert result.maps == (edited, *original.maps[1:])
    assert result.maps[0].scaled_values(result.maps[0].rows[0]) == (
        Decimal("19.9"), None, Decimal("-2.5")
    )
    assert ("PRN / BIAS / RMS", "   G01    -0.404     0.031") in result.header.records

# The source-preserving formats retain unmodeled blocks and spacing, not just parsed values.
@pytest.mark.parametrize(("fmt", "relative", "ext"), [
    ("antex", "antenna/igs20.atx", "atx"),
    ("antex", "antenna/igs20_2447_rcv.atx2.gz", "atx2"),
    ("antex", "antenna/igs20_2447_sat.atx2.gz", "atx2"),
    ("sinex", "igs/soln_IGS20.snx", "snx"),
    ("sinex", "igs/psd_IGS20.snx", "snx"),
    ("satellite-sinex", "igs/igs_satellite_metadata.snx", "snx"),
    ("sinex-tro", "igs/WTZR.2025.001.trop.gz", "tro"),
    ("sinex-tro", "code-tro/COD0OPSFIN_20250420000_01D_01H_TRO.TRO.gz", "tro"),
    ("orbex", "wum/WUM0MGXRAP_20261230000_01D_30S_ATT.OBX.gz", "obx"),
])
def test_preserved_archive_writer(fmt, relative, ext, archived, tmp_path):
    """Verify every source line survives, except the added provenance and newline normalization."""
    import gzip

    from pygnss.gnssio.core.compression import open_binary

    source = archived(relative)
    data = gnssio.read(source, format=fmt)
    output = tmp_path / f"product.{ext}.gz"
    gnssio.write(data, output, format=fmt)
    with open_binary(source) as stream:
        original = stream.read().decode("utf-8-sig").splitlines()
    with gzip.open(output, "rt", encoding="utf-8") as stream:
        written = stream.read().splitlines()
    stamps = [line for line in written if "Written by pygnss" in line]
    assert len(stamps) == 1
    written.remove(stamps[0])
    assert written == original
    assert gnssio.validate(output, format=fmt).is_valid


def test_orbex_rejects_unimplemented_edit(archived):
    """Never silently emit source that disagrees with the caller's typed model."""
    source = archived("wum/WUM0MGXRAP_20261230000_01D_30S_ATT.OBX.gz")
    data = gnssio.read(source)
    edited = replace(data, epochs=data.epochs[:1])
    output = StringIO()
    with pytest.raises(ParseError, match="unmodified"):
        gnssio.write(edited, output, format="orbex")
    assert output.getvalue() == ""


@pytest.mark.parametrize(("fmt", "relative", "suffix"), [
    ("erp", "igs/IGS0OPSFIN_20243640000_07D_01D_ERP.ERP.gz", ".erp"),
    ("erp", "wum/WUM0MGXRAP_20261230000_01D_01D_ERP.ERP.gz", ".erp.gz"),
    ("ionex", "igs/COD0OPSFIN_20250010000_01D_01H_GIM.INX.gz", ".inx.gz"),
])
def test_editable_archive_writer(fmt, relative, suffix, archived, tmp_path):
    """Verify every actual grid cell or numeric ERP field across read/write/read."""
    source = archived(relative)
    original = gnssio.read(source, format=fmt)
    dest = tmp_path / ("product" + suffix)
    second = tmp_path / ("second" + suffix)
    gnssio.write(original, dest)
    written = gnssio.read(dest, format=fmt)
    if fmt == "erp":
        assert written.records == original.records
        assert written.header.ut1_reference == original.header.ut1_reference
        lines = tuple(line for line in written.header.raw_lines if "Written by pygnss" not in line)
        assert lines == original.header.raw_lines
    else:
        assert written.maps == original.maps
        assert written.extra_records == original.extra_records
        assert written.header.records[:-1] == original.header.records
    gnssio.write(written, second)
    assert dest.read_bytes() == second.read_bytes()


def test_ionex_rejects_cell_overflow_atomically(tmp_path):
    """Reject an integer that would overlap the next fixed-width grid value."""
    from test_ionex import ionex

    original = gnssio.read(StringIO(ionex()), format="ionex")
    tec = original.maps[0]
    row = replace(tec.rows[0], raw_values=(123456, 9999, -25))
    changed = replace(original, maps=(replace(tec, rows=(row, *tec.rows[1:])), *original.maps[1:]))
    dest = tmp_path / "product.inx"
    with pytest.raises(ParseError, match="I5"):
        gnssio.write(changed, dest)
    assert not dest.exists()
