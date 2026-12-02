"""Exercise unified API paths with real products when a fixture directory is configured."""

import os
from pathlib import Path

import pytest

from pygnss import gnssio


def test_real_sp3_public_api(tmp_path):
    folder = os.getenv("GNSSIO_IGS_FIXTURES")
    if not folder:
        pytest.skip("optional IGS product directory not configured")
    src = Path(folder) / "COD0OPSFIN_20250010000_01D_05M_ORB.SP3.gz"
    info = gnssio.inspect(src)
    assert (info.format, info.version, info.compression) == ("sp3", "d", ("gzip",))
    assert info.time_range[0].year == 2025
    assert gnssio.validate(src).is_valid
    data = gnssio.read(src)
    assert len(data.epochs) == sum(1 for _ in gnssio.iter_records(src)) == 289
    out = tmp_path / "equivalent.sp3.gz"
    gnssio.write(data, out)
    rewritten = gnssio.read(out)
    stamp = rewritten.header.comments[-1]
    assert stamp.startswith("pygnss")
    assert rewritten.header.comments == (*data.header.comments, stamp)
    assert rewritten.header.raw_lines == (*data.header.raw_lines, "/* " + stamp)
    assert rewritten.epochs == data.epochs


def test_real_compact_header():
    folder = os.getenv("PYGNSS_RINEX_ARCHIVE")
    if not folder:
        pytest.skip("optional RINEX catalog not configured")
    source = Path(folder) / "WTZR00DEU_R_20250010000_01D_30S_MO.crx.gz"
    info = gnssio.inspect(source)
    assert info.format == "rinex"
    assert info.version == "3.05"
    assert info.compression == ("gzip", "hatanaka")
    assert info.time_range[0].year == 2025


def test_real_iono_header():
    folder = os.getenv("PYGNSS_IONEX_FIXTURES")
    if not folder:
        pytest.skip("optional IONEX catalog not configured")
    source = Path(folder) / "COD0OPSFIN_20250010000_01D_01H_GIM.INX.gz"
    info = gnssio.inspect(source)
    assert info.format == "ionex"
    assert info.time_range[0].year == 2025
