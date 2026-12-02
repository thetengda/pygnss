from decimal import Decimal
from io import StringIO
import os
from pathlib import Path

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.ionex import IonexReader
from pygnss.gnssio.models.time import TimeSystem


def rec(label, value=""):
    return f"{value:60}{label}\n"


def axis(*coords):
    return "  " + "".join(f"{x:6.1f}" for x in coords)


def ionex(dimension=2):
    dt = "".join(f"{v:6}" for v in (2025, 1, 1, 0, 0, 0))
    ht_axis = (450, 450, 0) if dimension == 2 else (450, 500, 50)
    rows = [
        rec("LAT/LON1/LON2/DLON/H", axis(lat, -180, 180, 180, height))
        + "".join(f"{v:5d}" for v in (194 + i + j, 9999, -25))
        + "\n"
        for i, lat in enumerate((87.5, 85)) for j, height in enumerate((450,) if dimension == 2 else (450, 500))
    ]
    return "".join([
        rec("IONEX VERSION / TYPE", f"{1:8.1f}{'':12}{'IONOSPHERE MAPS':20}GPS"),
        rec("EPOCH OF FIRST MAP", dt), rec("EPOCH OF LAST MAP", dt),
        rec("INTERVAL", "3600"), rec("# OF MAPS IN FILE", "1"),
        rec("BASE RADIUS", "6371.0"), rec("MAPPING FUNCTION", "COSZ"),
        rec("MAP DIMENSION", str(dimension)), rec("EXPONENT", "-1"),
        rec("LAT1 / LAT2 / DLAT", axis(87.5, 85, -2.5)),
        rec("LON1 / LON2 / DLON", axis(-180, 180, 180)),
        rec("HGT1 / HGT2 / DHGT", axis(*ht_axis)),
        rec("START OF AUX DATA", "DIFFERENTIAL CODE BIASES"),
        rec("PRN / BIAS / RMS", "   G01    -0.404     0.031"),
        rec("END OF AUX DATA", "DIFFERENTIAL CODE BIASES"),
        rec("END OF HEADER"),
        rec("START OF TEC MAP", "1"), rec("EPOCH OF CURRENT MAP", dt),
        *rows, rec("END OF TEC MAP", "1"),
        rec("START OF RMS MAP", "1"), *rows, rec("END OF RMS MAP", "1"),
        rec("START OF HEIGHT MAP", "1"), *rows, rec("END OF HEIGHT MAP", "1"),
        rec("END OF FILE"),
    ])


def test_ionex_native_grids_and_missing():
    result = IonexReader.parse(StringIO(ionex()))
    assert result.version == "1.0"
    h = result.header
    assert h.mapping_function == "COSZ"
    assert h.first_epoch.system == TimeSystem.UTC
    assert h.latitude_deg.coordinates == (Decimal("87.5"), Decimal("85.0"))
    assert h.height_km.coordinates == (450,)
    assert any(k == "PRN / BIAS / RMS" for k, v in h.records)
    tec, rms, height = result.maps
    assert tec.epoch == rms.epoch == h.last_epoch
    assert rms.kind == "RMS" and rms.unit == "TECU"
    assert height.epoch == tec.epoch and height.unit == "km"
    assert tec.rows[0].raw_values == (194, 9999, -25)
    assert tec.scaled_values(tec.rows[0]) == (Decimal("19.4"), None, Decimal("-2.5"))
    assert tec.at(85, -180, 450) == Decimal("19.5")
    with pytest.raises(KeyError):
        tec.at(85, -90, 450)


def test_ionex_3d_and_iteration():
    tec, *_ = IonexReader.iter_records(StringIO(ionex(3)))
    assert {r.height_km for r in tec.rows} == {450, 500}
    assert tec.at(85, -180, 500) == Decimal("19.6")


@pytest.mark.parametrize("text", [
    ionex().replace("END OF FILE", "COMMENT"),
    ionex().replace("END OF TEC MAP", "END OF WRONG MAP"),
    ionex().replace(f"{9999:5d}", "", 1),
    ionex().replace(f"{85:6.1f}-180.0", f"{86:6.1f}-180.0", 1),
])
def test_ionex_invalid(text):
    with pytest.raises(ParseError):
        IonexReader.parse(StringIO(text))


def test_ionex_unsupported_version():
    with pytest.raises(UnsupportedFormatError):
        IonexReader.parse(StringIO(ionex().replace("1.0", "2.0", 1)))


def test_ionex_code_product():
    path = Path(os.environ.get("PYGNSS_IONEX_FIXTURES", ".")) / "COD0OPSFIN_20250010000_01D_01H_GIM.INX.gz"
    if not path.is_file():
        pytest.skip("optional CODE GIM sample not staged")
    data = IonexReader.read(path)
    tec = [m for m in data.maps if m.kind == "TEC"]
    assert data.header.interval_s == 3600
    assert len(tec) == 25
    assert tec[0].at(87.5, -180, 450) == Decimal("19.4")
