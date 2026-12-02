from decimal import Decimal
from io import StringIO

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.erp import ErpReader

HEADER = """version 2
EOP SOLUTION
 MJD Xpole Ypole UT1R-TAI LODR Xsig Ysig UTsig LODsig Nr Nf Nt Yrt Xrt XYCorr EXTRA
 native units
"""
ROW = "60673.50  147034 306014 -1509 -2659 3 4 0 7 0 0 32 -537 -1193 13 272.5"


def test_erp_reordered_values_and_ut1_reference():
    data = ErpReader.parse(StringIO(HEADER + ROW + "\n"))
    assert data.version == "2"
    assert data.header.ut1_reference == "UT1R-TAI"
    r = data.records[0]
    assert r.x_pole_arcsec == Decimal("0.147034")
    assert r.scaled("ut1r-tai") == Decimal("-0.0001509")
    assert r.scaled("lodr") == Decimal("-0.0002659")
    assert r.scaled("xrt") == Decimal("-0.001193")
    assert r.scaled("yrt") == Decimal("-0.000537")
    assert r.scaled("xycorr") == Decimal("0.013")
    assert r.raw("extra") == Decimal("272.5")
    assert r.raw("nt") == 32
    assert tuple(ErpReader.iter_records(StringIO(HEADER + ROW))) == data.records


def test_erp_optional_trailing_values():
    r = ErpReader.parse(StringIO(HEADER + " ".join(ROW.split()[:12]))).records[0]
    assert r.raw("UTsig") == 0
    assert r.raw("Yrt") is None


def test_erp_rejects_bad_version_and_rows():
    with pytest.raises(UnsupportedFormatError):
        ErpReader.parse(StringIO(HEADER.replace("version 2", "version 1") + ROW))
    with pytest.raises(ParseError, match="increasing"):
        ErpReader.parse(StringIO(HEADER + ROW + "\n" + ROW))
    with pytest.raises(ParseError, match="missing mandatory"):
        ErpReader.parse(StringIO(HEADER + "60673.50 1"))
