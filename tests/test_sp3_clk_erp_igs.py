"""Optional checks against full real IGS products and an independent reader."""
from io import StringIO
import os
from pathlib import Path

import pytest

from pygnss.gnssio.formats.clk import ClockReader
from pygnss.gnssio.formats.erp import ErpReader
from pygnss.gnssio.formats.sp3 import Sp3Reader, Sp3Writer


def _sample(name):
    base = os.getenv("GNSSIO_IGS_FIXTURES")
    if not base or not (path := Path(base, name)).is_file():
        pytest.skip(f"set GNSSIO_IGS_FIXTURES to a directory containing {name}")
    return path


@pytest.mark.parametrize(("name", "version", "epochs", "count"), [
    ("COD0OPSFIN_20250010000_01D_05M_ORB.SP3.gz", "d", 289, 23698),
    ("IGS0OPSFIN_20250010000_01D_15M_ORB.SP3.gz", "c", 96, 3072),
    ("IGS0OPSRAP_20250010000_01D_15M_ORB.SP3.gz", "c", 96, 3072),
])
def test_real_sp3(name, version, epochs, count):
    source = _sample(name)
    product = Sp3Reader.read(source)
    assert (product.version, len(product.epochs), sum(1 for _ in product.records)) == (version, epochs, count)
    out = StringIO()
    Sp3Writer.write(product, out)
    rewritten = Sp3Reader.parse(StringIO(out.getvalue()))
    assert rewritten.epochs == product.epochs
    assert any("pygnss" in line for line in rewritten.header.comments)
    assert tuple(line for line in rewritten.header.raw_lines if not line.startswith("/*")) == tuple(
        line for line in product.header.raw_lines if not line.startswith("/*")
    )
    assert all(
        any(line.startswith(comment) for line in rewritten.header.comments)
        for comment in product.header.comments
    )


@pytest.mark.parametrize(("rate", "count"), [("05M", 68320), ("30S", 143442)])
def test_real_clk(rate, count):
    from decimal import Decimal

    product = ClockReader.read(_sample(f"IGS0OPSFIN_20250010000_01D_{rate}_CLK.CLK.gz"))
    assert product.version == "3.00"
    assert len(product.records) == count
    assert product.records[0].bias_s == Decimal("5.804166651661e-9")
    assert product.records[0].bias_sigma_s == 0


def test_real_erp():
    from decimal import Decimal

    product = ErpReader.read(_sample("IGS0OPSFIN_20243640000_07D_01D_ERP.ERP.gz"))
    assert len(product.records) == 7
    row = product.records[0]
    assert row.mjd == Decimal("60673.50")
    assert row.x_pole_arcsec == Decimal(".147034")
    assert row.scaled("UT1-UTC") == Decimal(".0455421")
    assert row.scaled("LOD") == Decimal("-.0002659")
