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
        Decimal("19.9"),
        None,
        Decimal("-2.5"),
    )
    assert ("PRN / BIAS / RMS", "   G01    -0.404     0.031") in result.header.records


def test_orbex_regenerates_wum_attitudes_without_source(archived, tmp_path):
    """A complete WUM day can be written from the model, including a field edit."""
    source = archived("wum/WUM0MGXRAP_20261230000_01D_30S_ATT.OBX.gz")
    data = gnssio.read(source)
    first, *rest = data.epochs
    initial, *other = first.records
    changed = replace(initial, values=(-initial.values[0], *initial.values[1:]))
    epochs = (replace(first, records=(changed, *other)), *rest)
    output = tmp_path / "attitude.obx.gz"
    gnssio.write(replace(data, epochs=epochs, source_lines=()), output)
    decoded = gnssio.read(output)
    assert decoded.header == data.header
    assert decoded.epochs == epochs


@pytest.mark.parametrize(
    ("fmt", "relative", "suffix"),
    [
        ("erp", "igs/IGS0OPSFIN_20243640000_07D_01D_ERP.ERP.gz", ".erp"),
        ("erp", "wum/WUM0MGXRAP_20261230000_01D_01D_ERP.ERP.gz", ".erp.gz"),
        ("ionex", "igs/COD0OPSFIN_20250010000_01D_01H_GIM.INX.gz", ".inx.gz"),
    ],
)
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
        assert written.header.biases == original.header.biases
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


@pytest.mark.parametrize(
    "source",
    [
        "igs/WTZR.2025.001.trop.gz",
        "code-tro/COD0OPSFIN_20250420000_01D_01H_TRO.TRO.gz",
    ],
)
def test_tro_serializes_edited_zenith_without_raw(source, archived, tmp_path):
    data = gnssio.read(archived(source), format="sinex-tro")
    first, *rest = data.records
    term, *other = first.fields
    edited = replace(first, fields=(replace(term, raw_value=Decimal("123")), *other), raw="")
    blocks = tuple(
        replace(b, lines=tuple(line for line in b.lines if line.startswith("*")))
        if b.name == "TROP/SOLUTION"
        else b
        for b in data.blocks
    )
    dest = tmp_path / "edited.tro.gz"
    gnssio.write(replace(data, records=(edited, *rest), blocks=blocks, source_lines=()), dest)
    restored = gnssio.read(dest)
    assert restored.records == (edited, *rest)
    assert restored.description == data.description


@pytest.mark.parametrize(
    ("fmt", "source"),
    [
        ("sinex", "igs/soln_IGS20.snx"),
        ("sinex", "igs/psd_IGS20.snx"),
        ("satellite-sinex", "igs/igs_satellite_metadata.snx"),
    ],
)
def test_sinex_rebuilds_modeled_blocks(fmt, source, archived, tmp_path):
    data = gnssio.read(archived(source), format=fmt)
    if data.estimates:
        estimates = (replace(data.estimates[0], value=Decimal("1.25")), *data.estimates[1:])
        data = replace(data, estimates=estimates)
    if data.satellites:
        from pygnss.gnssio.formats.sinex import SatelliteMetadata

        idx = next(i for i, row in enumerate(data.satellites) if row.kind == "MASS")
        rows = list(data.satellites)
        rows[idx] = replace(rows[idx], values=(Decimal("123.5"),))
        assert isinstance(rows[idx], SatelliteMetadata)
        data = replace(data, satellites=tuple(rows))
    typed = {
        "SITE/ID",
        "SOLUTION/ESTIMATE",
        "SOLUTION/APRIORI",
        "SOLUTION/EPOCHS",
        "SOLUTION/MATRIX_ESTIMATE",
        "SOLUTION/MATRIX_APRIORI",
        "SOLUTION/STATISTICS",
    }
    blocks = tuple(replace(b, lines=()) if b.name in typed else b for b in data.blocks)
    dest = tmp_path / "structured.snx"
    gnssio.write(replace(data, blocks=blocks, source_lines=()), dest, format=fmt)
    decoded = gnssio.read(dest, format=fmt)
    assert decoded.estimates == data.estimates
    assert decoded.matrices == data.matrices
    assert decoded.satellites == data.satellites


@pytest.mark.parametrize(
    "source",
    ["antenna/igs20.atx", "antenna/igs20_2447_rcv.atx2.gz", "antenna/igs20_2447_sat.atx2.gz"],
)
def test_antex_regenerates_real_calibration(source, archived, tmp_path):
    data = gnssio.read(archived(source), format="antex")
    first, *others = data.antennas
    cal, *calibrations = first.calibrations
    pattern, *patterns = cal.patterns
    original_row, *other_rows = pattern.rows
    changed = replace(original_row, values=(12.25, *original_row.values[1:]))
    pattern = replace(pattern, rows=(changed, *other_rows))
    cal = replace(cal, patterns=(pattern, *patterns))
    edited = replace(first, calibrations=(cal, *calibrations))
    dest = tmp_path / "calibration.atx.gz"
    gnssio.write(replace(data, antennas=(edited, *others), source_lines=()), dest)
    decoded = gnssio.read(dest, format="antex")

    def science(a):
        return (
            a.name,
            a.serial,
            a.prn,
            a.svn,
            a.cospar,
            a.origin,
            tuple(
                (
                    c.kind,
                    c.method,
                    c.agency,
                    c.sample_count,
                    c.date,
                    c.valid_from,
                    c.valid_until,
                    c.azimuth_step_deg,
                    c.zenith_grid_deg,
                    tuple((p.kind, p.bands, p.offset, p.rows) for p in c.patterns),
                )
                for c in a.calibrations
            ),
        )

    for expected, actual in zip((edited, *others), decoded.antennas, strict=True):
        assert science(actual) == science(expected)


def test_ionex_bias_cells_are_generated_from_model():
    from test_ionex import ionex

    data = gnssio.read(StringIO(ionex()), format="ionex")
    (bias,) = data.header.biases
    assert (bias.identifier, bias.bias_ns, bias.rms_ns) == (
        "G01",
        Decimal("-0.404"),
        Decimal("0.031"),
    )
    records = tuple(
        (label, "" if label == "PRN / BIAS / RMS" else value)
        for label, value in data.header.records
    )
    changed = replace(bias, bias_ns=Decimal("1.125"))
    header = replace(data.header, records=records, biases=(changed,))
    out = StringIO()
    gnssio.write(replace(data, header=header), out, format="ionex")
    assert gnssio.read(StringIO(out.getvalue()), format="ionex").header.biases == (changed,)
