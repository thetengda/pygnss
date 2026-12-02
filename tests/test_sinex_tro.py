from decimal import Decimal
from io import StringIO
from pathlib import Path
import gzip
import os

import pytest

from pygnss.gnssio.core.exceptions import ParseError
from pygnss.gnssio.formats.sinex_tro import SinexTroReader
from pygnss.gnssio.models.time import TimeSystem


def fixture(data):
    meta = [("TIME SYSTEM", "G"), ("TROPO PARAMETER NAMES", "TROTOT STDDEV TRODRY"),
            ("TROPO PARAMETER UNITS", "1000 1000 1000"), ("TROPO PARAMETER WIDTH", "8 7 8")]
    return "\n".join([
        "%=TRO 2.00 COD 2025:001:00000 IGS 2025:001:00000 2025:002:00000 P WTZR00DEU",
        "+TROP/DESCRIPTION", *[f" {k:30}{v}" for k,v in meta], "-TROP/DESCRIPTION",
        "+TROP/SOLUTION", data, "-TROP/SOLUTION", "%=ENDTRO"])


def test_trop2_scales_missing_and_zero():
    data = f" WTZR00DEU 2025:001:00000 {'2203.9':>8} {'':>7} {'0':>8}"
    r = SinexTroReader.parse(StringIO(fixture(data))).records[0]
    assert r.epoch.day == 1 and r.epoch.system == TimeSystem.GPS
    assert [f.base_value for f in r.fields] == [Decimal("2.2039"), None, Decimal(0)]


def test_trop_invalid_field():
    with pytest.raises(ParseError):
        SinexTroReader.parse(StringIO(fixture(" WTZR00DEU 2025:001:00000 'malformed'")))


def test_trop2_slant_with_satellite_code():
    description = [("SLANT PARAMETER NAMES", "SLTTOT SAT SATELE"),
                   ("SLANT PARAMETER WIDTH", "8 4 7"),
                   ("SLANT PARAMETER UNITS", "1000 1 1")]
    data = "\n".join([
        "%TRO 2.00 GOP 2017:157:61799 GOP 2013:168:64500 2013:168:86100 P MIX",
        "+TROP/DESCRIPTION", *[f" {k:30}{v}" for k, v in description], "-TROP/DESCRIPTION",
        "+SLANT/SOLUTION", f" GOPE00CZE 2013:168:64500 {'8363.0':>8} {'G05':>4} {'16.000':>7}",
        "-SLANT/SOLUTION", "%=ENDTRO",
    ])
    result = SinexTroReader.parse(StringIO(data))
    assert not result.records and len(result.slant_records) == 1
    distance, satellite, elevation = result.slant_records[0].fields
    assert distance.base_value == Decimal("8.363")
    assert satellite.raw_value == "G05" and satellite.base_value is None
    assert elevation.base_value == Decimal("16")


    from dataclasses import replace
    from pygnss import gnssio

    entry = result.slant_records[0]
    edited = replace(entry, raw="", fields=(replace(distance, raw_value=Decimal("8000")), satellite, elevation))
    blocks = tuple(replace(b, lines=()) if b.name == "SLANT/SOLUTION" else b for b in result.blocks)
    out = StringIO()
    gnssio.write(replace(result, blocks=blocks, source_lines=(), slant_records=(edited,)),
                 out, format="sinex-tro")
    assert gnssio.read(StringIO(out.getvalue())).slant_records == (edited,)


def test_real_ngl_trop_fixture():
    if not (root := os.getenv("PYGNSS_SINEX_TEST_DATA")) or not (path := Path(root) / "WTZR.2025.001.trop.gz").is_file():
        pytest.skip("set PYGNSS_SINEX_TEST_DATA")
    with gzip.open(path,"rt",encoding="ascii",errors="replace") as stream:
        f = SinexTroReader.parse(stream)
    assert len(f.records) == 288
    fields = f.records[0].fields
    assert fields[0].base_value == Decimal("2.2039")
    assert fields[2].name == "TRWET" and fields[2].base_value == Decimal("0.0354")
