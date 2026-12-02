from decimal import Decimal
from io import StringIO
import os
from pathlib import Path

import pytest

from pygnss.gnssio.core.exceptions import ParseError
from pygnss.gnssio.formats.sinex import SatelliteSinexReader, SinexReader

HEADER = "%=SNX 2.02 IGN 22:201:43340 IGN 94:002:00000 00:000:00000 P   212 2 S"


def test_sinex_estimate_matrix_open_header():
    entry = "     1 ALOG_E ANTC  A ---- 10:058:23656 m    2 -1.28699198121674e-01 5.41878e-04"
    f = SinexReader.parse(StringIO("\n".join([
        HEADER, "+SOLUTION/ESTIMATE", entry, "-SOLUTION/ESTIMATE",
        "+SOLUTION/MATRIX_ESTIMATE L COVA", "     1     1  2.3e-07", "-SOLUTION/MATRIX_ESTIMATE L COVA",
        "+EXTENSION/UNKNOWN", " preserved", "-EXTENSION/UNKNOWN", "%ENDSNX"])))
    e = f.estimates[0]
    assert (e.epoch.year, e.epoch.month, e.epoch.day) == (2010, 2, 27)
    assert (e.site, e.parameter, e.unit) == ("ANTC", "ALOG_E", "m")
    assert e.value == Decimal("-0.128699198121674") and f.header.end_epoch is None
    assert f.matrices[0].rows[0].values == (Decimal("2.3E-7"),)
    assert f.blocks[-1].lines == (" preserved",)


def test_bad_block_end():
    with pytest.raises(ParseError):
        SinexReader.parse(StringIO(HEADER + "\n+SITE/ID\n-SITE/ANTENNA\n%ENDSNX"))


def test_real_sinex_estimates():
    if not (root := os.getenv("PYGNSS_SINEX_TEST_DATA")) or not (path := Path(root) / "psd_IGS20.snx").is_file():
        pytest.skip("set PYGNSS_SINEX_TEST_DATA")
    with path.open(encoding="ascii", errors="replace") as stream:
        d = SinexReader.parse(stream)
    assert len(d.estimates) == 212 and len(d.sites) == 37
    assert d.estimates[0].value == Decimal("-0.128699198121674")
    assert d.estimates[0].epoch.day == 27


def test_real_satellite_metadata():
    if not (path := os.getenv("PYGNSS_SINEX_SATELLITES")) or not Path(path).is_file():
        pytest.skip("set PYGNSS_SINEX_SATELLITES")
    with Path(path).open(encoding="ascii", errors="replace") as stream:
        d = SatelliteSinexReader.parse(stream)
    g1 = next(r for r in d.satellites if r.svn == "G001" and r.kind == "IDENTIFIER")
    assert g1.values == ("1978-020A", 10684, "GPS-I")
    prn = next(r for r in d.satellites if r.svn == "G001" and r.kind == "PRN")
    assert prn.values == ("G04",)
    mass = next(r for r in d.satellites if r.svn == "G001" and r.kind == "MASS")
    assert mass.values == (Decimal(455),) and mass.end is None
