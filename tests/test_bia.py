from datetime import date, timedelta
from decimal import Decimal
import gzip
from io import StringIO
import os
from pathlib import Path

import pytest

from pygnss.gnssio.core.exceptions import ParseError
from pygnss.gnssio.formats.bia import BiasSinexReader
from pygnss.gnssio.models.time import Epoch, TimeSystem


def fixture(end="2025:002:00000", value="0", slope=""):
    row = (f" {'OSB':4} {'G080':4} {'G01':3} {'':9} {'C1C':4} {'':4}"
           f" {'2025:001:00000':14} {end:14} {'ns':4} {value:>21} {'':11} {slope:>21}")
    return "\n".join(["%=BIA 1.00 COD 2025:006:25965 IGS 2025:001:00000 2025:002:00000 A 1",
                      "+BIAS/DESCRIPTION", f" {'TIME_SYSTEM':39} G", "-BIAS/DESCRIPTION",
                      "+BIAS/SOLUTION", row, "-BIAS/SOLUTION", "%=ENDBIA"])


def test_bias_jan1_zero_and_open_end():
    f = BiasSinexReader.parse(StringIO(fixture(end="0000:000:00000", slope="4D-12")))
    b = f.biases[0]
    assert (b.start.year, b.start.month, b.start.day) == (2025, 1, 1)
    assert b.start.system == TimeSystem.GPS
    assert b.end is None and b.value == 0 and b.standard_deviation is None
    assert b.observable_2 is None and b.station is None and b.slope == Decimal("4e-12")


@pytest.mark.parametrize("data", [fixture()[:-9], fixture(value="NaN"), fixture(end="2025:366:00000")])
def test_invalid_bias(data):
    with pytest.raises(ParseError):
        BiasSinexReader.parse(StringIO(data))


def test_gps_end_of_day_normalization_is_end_only():
    source = fixture(end="2025:365:86400").replace("2025:002:00000", "2025:365:86400")
    product = BiasSinexReader.parse(StringIO(source))
    expected = Epoch(2026, 1, 1, system=TimeSystem.GPS)
    assert product.biases[0].end == product.header.end_epoch == expected
    with pytest.raises(ParseError, match="invalid SINEX epoch"):
        BiasSinexReader.parse(StringIO(source.replace("2025:001:00000", "2025:001:86400")))


@pytest.mark.parametrize("name,count,first", [
    ("CAS0OPSRAP_20243640000_01D_01D_DCB.BIA.gz", 5929, "-0.8370"),
    ("COD0OPSFIN_20250010000_01D_01D_OSB.BIA.gz", 13244, "-6.5197"),
    ("COD0OPSFIN_20262420000_01D_01D_OSB.BIA.gz", 14609, "-6.2917"),
])
def test_real_bias_crosscheck(name, count, first):
    if not (root := os.getenv("PYGNSS_SINEX_TEST_DATA")) or not (path := Path(root) / name).is_file():
        pytest.skip("set PYGNSS_SINEX_TEST_DATA")
    with gzip.open(path, "rt", encoding="ascii", errors="replace") as stream:
        d = BiasSinexReader.parse(stream)
    assert len(d.biases) == count and d.biases[0].value == Decimal(first)
    with gzip.open(path, "rt", encoding="ascii", errors="replace") as stream:
        raw = [line for line in stream if line.startswith((" OSB ", " DSB "))]
    for record, line in zip(d.biases, raw, strict=True):
        direct = line[35:].split()
        for i, ep in enumerate((record.start, record.end)):
            year, doy, sod = (int(x) for x in direct[i].split(":"))
            expected = date(year, 1, 1) + timedelta(days=doy - 1)
            assert (ep.year, ep.month, ep.day) == (expected.year, expected.month, expected.day)
            assert ep.hour * 3600 + ep.minute * 60 + ep.second == sod
        assert record.value == Decimal(direct[3].replace("D", "E")) and record.unit == direct[2]
