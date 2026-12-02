"""Round-trip regression checks against complete analysis-centre clock products."""

import pytest


@pytest.mark.parametrize(
    ("relative", "count"),
    [
        ("igs/IGS0OPSFIN_20250010000_01D_30S_CLK.CLK.gz", 143442),
        ("revisions/qzf24170.clk", 49756),
        ("code-clk/COD21730.CLK.Z", 234651),
        ("code-clk/COD21730_v3.CLK.Z", 234651),
        ("code-clk/COD21730_v3.CLK_05S.Z", 997851),
    ],
)
def test_real_clk_writer_round_trip(archived, tmp_path, relative, count):
    """Preserve full daily header and every clock record across source revisions."""
    from pygnss import gnssio

    original = gnssio.read(archived(relative), format="clk")
    assert len(original.records) == count
    output = tmp_path / "rewritten.clk"
    gnssio.write(original, output)
    header = gnssio.inspect(output).metadata["header"]
    assert header.entries[:-1] == original.header.entries
    assert header.entries[-1][0] == "COMMENT"
    assert header.entries[-1][1].startswith("Written by pygnss")
    assert header.raw_lines[:-2] + header.raw_lines[-1:] == original.header.raw_lines
    for actual, expected in zip(gnssio.iter_records(output), original.records, strict=True):
        assert actual == expected


def test_real_code_clk_200_matches_parallel_304(archived):
    """Compare all epochs and quantities in the same-day CODE revisions."""
    from dataclasses import replace

    from pygnss import gnssio

    old = archived("code-clk/COD21730.CLK.Z")
    modern = archived("code-clk/COD21730_v3.CLK.Z")
    assert (gnssio.inspect(old).format, gnssio.inspect(old).version) == ("clk", "2.00")
    assert gnssio.inspect(modern).version == "3.04"
    aliases = {}
    pairs = zip(gnssio.iter_records(old), gnssio.iter_records(modern), strict=True)
    count = 0
    for short, long in pairs:
        if long.data_type == "AR":
            assert short.identifier == long.identifier[:4]
            assert aliases.setdefault(short.identifier, long.identifier) == long.identifier
            long = replace(long, identifier=short.identifier)
        assert short == long
        count += 1
    assert count == 234651
