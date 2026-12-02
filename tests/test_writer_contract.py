"""Regressions for format and metadata checks at the public writer boundary."""

from dataclasses import replace
from decimal import Decimal
from io import StringIO

import pytest
from test_antex import antex20
from test_bia_writer import _sample
from test_erp import HEADER, ROW
from test_ionex import ionex
from test_rinex_nav_met_writer import _header

from pygnss import gnssio
from pygnss.gnssio.core.exceptions import ParseError
from pygnss.gnssio.models.time import TimeSystem


@pytest.mark.parametrize("separator", ["\n", "\r", "\0"])
def test_ionex_refuses_multiline_body_metadata_atomically(tmp_path, separator):
    model = gnssio.read(StringIO(ionex()), format="ionex")
    changed = replace(model, extra_records=(("COMMENT", f"first{separator}second"),))
    path = tmp_path / "existing.inx.gz"
    path.write_bytes(b"keep")
    with pytest.raises(ParseError):
        gnssio.write(changed, path)
    assert path.read_bytes() == b"keep"


def test_bia_source_free_rejects_conflicting_time_scale(tmp_path):
    data = gnssio.read(_sample())
    row = data.biases[0]
    metadata = tuple((k, "U" if k == "TIME_SYSTEM" else v) for k, v in data.description)
    changed = replace(
        data,
        source_lines=(),
        description=metadata,
        biases=(
            replace(
                row,
                start=replace(row.start, system=TimeSystem.UTC),
                end=replace(row.end, system=TimeSystem.UTC),
            ),
        ),
    )
    path = tmp_path / "existing.bia"
    path.write_bytes(b"keep")
    with pytest.raises(ParseError, match="description"):
        gnssio.write(changed, path)
    assert path.read_bytes() == b"keep"


@pytest.mark.parametrize("change", [{"name": "X" * 21}, {"serial": "not representable"}])
def test_antex_rejects_unrepresentable_satellite_identity(change):
    data = gnssio.read(StringIO(antex20()), format="antex")
    changed = replace(data, antennas=(replace(data.antennas[0], **change),))
    with pytest.raises(ParseError):
        gnssio.write(changed, StringIO(), format="antex")


def test_antex_validity_is_written_before_the_grid_without_raw_metadata():
    data = gnssio.read(StringIO(antex20()), format="antex")
    antenna = data.antennas[0]
    cal, *rest = antenna.calibrations
    from pygnss.gnssio.models.time import Epoch

    cal = replace(cal, records=(), valid_from=Epoch(2020, 1, 1, system=TimeSystem.GPS))
    changed = replace(
        data, source_lines=(), antennas=(replace(antenna, calibrations=(cal, *rest)),)
    )
    out = StringIO()
    gnssio.write(changed, out, format="antex")
    labels = [line[60:].strip() for line in out.getvalue().splitlines()]
    assert labels.index("TYPE / # OF FREQS") < labels.index("VALID FROM") < labels.index("DAZI")
    assert (
        gnssio.read(StringIO(out.getvalue()), format="antex").antennas[0].calibrations[0].valid_from
        == cal.valid_from
    )


def test_rinex4_sto_fixed_columns_without_prn():
    src = _header("4.02", "N") + "> STO R   FDMA\n"
    src += "    2025 01 02 03 04 05" + "".join(f" {s:<18}" for s in ("GLUT", "", "UTC(SU)")) + "\n"
    src += "    " + "".join(f"{v:19.12E}" for v in (10, 0, 0, 0)) + "\n"
    data = gnssio.read(StringIO(src), format="rinex")
    out = StringIO()
    gnssio.write(data, out, format="rinex")
    lines = out.getvalue().splitlines()
    i = next(i for i, line in enumerate(lines) if line.startswith("> STO"))
    assert lines[i][6:9] == "R  "
    assert lines[i][10:14] == "FDMA"
    assert lines[i + 1][23:28] == " GLUT"
    assert lines[i + 1][61:69] == " UTC(SU)"


def test_orbex_checks_declared_cadence_after_removing_epoch():
    source = (
        "%=ORBEX  0.09\n%%\n+FILE/DESCRIPTION\n TIME_SYSTEM GPS\n EPOCH_INTERVAL 30.000\n"
        "-FILE/DESCRIPTION\n+SATELLITE/ID_AND_DESCRIPTION\n G07 GPS\n"
        "-SATELLITE/ID_AND_DESCRIPTION\n+EPHEMERIS/DATA\n"
    )
    for mm, ss in ((59, 30), (0, 0), (0, 30)):
        hour = 23 if mm == 59 else 0
        day = 1 if mm == 59 else 2
        source += f"## 2024 01 {day:02d} {hour:02d} {mm:02d} {ss:02d}.000000000000 1\n"
        source += " ATT G07" + " " * 14 + "4 1 0 0 0\n"
    data = gnssio.read(StringIO(source + "-EPHEMERIS/DATA\n%END_ORBEX\n"), format="orbex")
    gnssio.write(data, StringIO(), format="orbex")
    changed = replace(data, epochs=(data.epochs[0], data.epochs[2]))
    with pytest.raises(ParseError, match="EPOCH_INTERVAL"):
        gnssio.write(changed, StringIO(), format="orbex")
    irregular = replace(
        changed.header, description={**changed.header.description, "EPOCH_INTERVAL": "IRREGULAR"}
    )
    out = StringIO()
    gnssio.write(replace(changed, header=irregular, source_lines=()), out, format="orbex")
    assert gnssio.read(StringIO(out.getvalue()), format="orbex").epochs == changed.epochs


@pytest.mark.parametrize(
    ("column", "value"), [("MJD", "60673.501"), ("Nr", "1.5"), ("Nf", "-1"), ("Nt", "2.5")]
)
def test_erp_rejects_nonrepresentable_values(tmp_path, column, value):
    data = gnssio.read(StringIO(HEADER + ROW), format="erp")
    row = data.records[0]
    values = list(row.values)
    values[row.columns.index(column)] = Decimal(value)
    changed = replace(data, records=(replace(row, values=tuple(values), mjd=values[0]),))
    path = tmp_path / "existing.erp"
    path.write_bytes(b"keep")
    with pytest.raises(ParseError, match=column):
        gnssio.write(changed, path)
    assert path.read_bytes() == b"keep"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"standard_deviation": None}, "standard_deviation is required"),
        (
            {"standard_deviation": Decimal("0.01"), "slope_standard_deviation": Decimal("0.01")},
            "requires a slope",
        ),
    ],
)
def test_bia_source_free_enforces_numeric_consistency(tmp_path, fields, message):
    """Do not grant legacy compatibility to rows with no source to compare."""
    data = gnssio.read(_sample())
    edited = replace(data.biases[0], slope=None, **fields)
    path = tmp_path / "existing.bia"
    path.write_bytes(b"keep")
    with pytest.raises(ParseError, match=message):
        gnssio.write(replace(data, source_lines=(), biases=(edited,)), path)
    assert path.read_bytes() == b"keep"


@pytest.mark.parametrize("location", ["body", "map"])
@pytest.mark.parametrize("label", [" END OF FILE", " EXPONENT ", "\tSTART OF TEC MAP"])
def test_ionex_rejects_padded_structural_labels(tmp_path, location, label):
    """Apply the same label boundaries as the reader before allowing extra records."""
    data = gnssio.read(StringIO(ionex()), format="ionex")
    records = ((label, "1"), ("COMMENT", "keep as metadata"))
    if location == "body":
        edited = replace(data, extra_records=records)
    else:
        first, *rest = data.maps
        edited = replace(data, maps=(replace(first, extra_records=records), *rest))
    path = tmp_path / "existing.inx.gz"
    path.write_bytes(b"keep")
    with pytest.raises(ParseError, match="unexpected IONEX extra record"):
        gnssio.write(edited, path)
    assert path.read_bytes() == b"keep"
