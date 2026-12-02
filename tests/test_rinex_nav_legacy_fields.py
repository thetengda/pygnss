"""Verify named columns in legacy RINEX navigation through the public reader."""

from io import StringIO

import pytest

from pygnss import gnssio


def _navigation(version, constellation, rows):
    extension = version == "2.12" and constellation in {"E", "J"}
    short = version.startswith("2.") and not extension
    kind = {"G": "N", "R": "G", "S": "H", "E": "L"}[constellation] if short else "N"
    system = constellation if extension else ("" if short else "M")
    payload = f"{version:>9}{'':11}{kind}{'':19}{system}"
    first = "01 25  1  1  0  0  0.0" if short else f"{constellation}01 2025 01 01 00 00 00"
    if extension and constellation == "J":
        first = "J 1 25  1  1  0  0  0.0"
    indent = " " * (3 if short else 4)
    return StringIO(
        f"{payload:60}RINEX VERSION / TYPE\n"
        f"{'':60}END OF HEADER\n"
        + first
        + "".join(f"{x:19.12E}" for x in (1, 2, 3))
        + "\n"
        + "".join(
            indent + "".join(f"{x:19.12E}" for x in range(i * 10 + 1, i * 10 + 5)) + "\n"
            for i in range(1, rows + 1)
        )
    )


@pytest.mark.parametrize(
    ("version", "constellation", "rows", "expected", "absent"),
    [
        ("2.00", "G", 7, {"transmission_time": (71, "s")}, {"fit_interval"}),
        ("2.01", "G", 7, {"iode": (11, None)}, {"fit_interval"}),
        ("2.10", "G", 7, {"fit_interval": (72, "h")}, set()),
        ("2.12", "G", 7, {"fit_interval": (72, "h")}, set()),
        ("2.12", "E", 7, {"iodnav": (11, None), "bgd_e5a_e1": (63, "s")}, set()),
        ("2.12", "J", 7, {"fit_interval": (72, "h")}, {"fit_interval_flag", "l2p_data_flag"}),
        ("2.01", "R", 3, {"frame_time": (3, "s"), "age_of_operation": (34, "d")}, {"status_flags"}),
        ("2.10", "S", 3, {"frame_time": (3, "s"), "ura_code": (24, None)}, {"iodn"}),
        (
            "2.11",
            "S",
            3,
            {"transmission_time": (3, "s"), "ura": (24, "m"), "iodn": (34, None)},
            set(),
        ),
        ("3.00", "G", 7, {"fit_interval": (72, "h"), "gps_week": (53, None)}, set()),
        ("3.01", "E", 7, {"data_sources": (52, None), "bgd_e5b_e1": (64, "s")}, set()),
        ("3.02", "C", 7, {"aode": (11, None), "bdt_week": (53, None), "aodc": (72, None)}, set()),
        ("3.02", "J", 7, {"fit_interval_flag": (72, None)}, {"fit_interval", "l2p_data_flag"}),
        ("3.03", "J", 7, {"l2p_data_flag": (54, None)}, {"fit_interval"}),
        ("3.03", "I", 7, {"iodec": (11, None), "ura": (61, "m")}, set()),
        ("3.04", "R", 3, {"frequency_channel": (24, None)}, {"delta_tau", "status_flags"}),
        (
            "3.05",
            "R",
            4,
            {
                "status_flags": (41, None),
                "delta_tau": (42, "s"),
                "urai": (43, None),
                "health_flags": (44, None),
            },
            set(),
        ),
    ],
)
def test_legacy_nav_distinguishes_columns(version, constellation, rows, expected, absent):
    (record,) = gnssio.iter_records(_navigation(version, constellation, rows))
    assert record.rinex_version == version
    assert record.message_type is None and record.subtype is None
    assert record.clock_fields == (1, 2, 3)
    assert record.source == f"{constellation}01" and record.epoch.year == 2025
    assert record.orbit_lines[-1] == tuple(range(rows * 10 + 1, rows * 10 + 5))
    fields = {field.name: (field.value, field.unit) for field in record.named_fields}
    assert expected.items() <= fields.items()
    assert not fields.keys() & absent
    assert len(fields) == len(record.named_fields)


def test_undocumented_rinex2_extension_does_not_guess_names():
    (record,) = gnssio.read(_navigation("2.11", "E", 7)).navigation
    assert not record.named_fields
    assert record.orbit_lines[0] == (11, 12, 13, 14)


@pytest.mark.parametrize(
    ("path", "field", "unit", "row", "slot"),
    [
        ("legacy/07590920.05n", "sqrt_a", "m^0.5", 2, 3),
        ("legacy/brdc0910.09g", "position_x", "km", 1, 0),
        ("legacy/brdc1820.10n", "toe", "s", 3, 0),
        ("legacy/brdc1830.10n", "gps_week", None, 5, 2),
    ],
)
def test_legacy_archive_columns(archived, path, field, unit, row, slot):
    nav = gnssio.read(archived(path)).navigation
    assert nav
    for record in nav:
        start = 3 + 19 * slot
        raw = record.raw_lines[row][start : start + 19]
        expected = float(raw.replace("D", "E"))
        named = {f.name: (f.value, f.unit) for f in record.named_fields}
        assert named[field] == (expected, unit)


def test_mixed_304_archive(archived):
    nav = gnssio.read(archived("rinex/BRDC00IGS_R_20250010000_01D_MN.rnx.gz")).navigation
    assert len(nav) == 24531
    field_by_system = {
        "G": ("tgd", "s", 6, 2),
        "R": ("frequency_channel", None, 2, 3),
        "E": ("bgd_e5a_e1", "s", 6, 2),
        "C": ("aodc", None, 7, 1),
        "J": ("codes_l2", None, 5, 1),
        "I": ("iodec", None, 1, 0),
        "S": ("iodn", None, 3, 3),
    }
    assert {record.source[0] for record in nav} == field_by_system.keys()
    for record in nav:
        name, unit, row, slot = field_by_system[record.source[0]]
        start = 4 + 19 * slot
        raw = record.raw_lines[row][start : start + 19].strip()
        expected = float(raw.replace("D", "E")) if raw else None
        named = {f.name: (f.value, f.unit) for f in record.named_fields}
        assert named[name] == (expected, unit)


@pytest.mark.parametrize("version", ["3.02", "3.03", "3.04", "3.05"])
def test_legacy_nav_qzss_accepts_space_padded_prn(version):
    source = _navigation(version, "J", 7).getvalue().replace("\nJ01 ", "\nJ 1 ")
    (record,) = gnssio.read(StringIO(source)).navigation
    assert record.satellite == "J01"
    assert record.raw_lines[0].startswith("J 1 ")
    assert {field.name: field.value for field in record.named_fields}["fit_interval_flag"] == 72
