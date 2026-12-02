"""Regression coverage for Wuhan University's rapid MGEX products."""

import gzip
from decimal import Decimal

import pytest

from pygnss import gnssio
from pygnss.gnssio.models.time import Epoch, TimeSystem


def _wum(archived, suffix):
    return archived(f"wum/WUM0MGXRAP_20261230000_01D_{suffix}.gz")


def test_wum_osb_code_phase_and_end_of_day(archived):
    """Keep code and phase biases and normalize WHU's end-of-day GPS timestamp."""
    product = gnssio.read(_wum(archived, "01D_OSB.BIA"))
    assert product.version == "1.00"
    assert len(product.biases) == 2541
    first = product.biases[0]
    assert (first.prn, first.observable_1, first.unit, first.value) == (
        "G01", "C1C", "ns", Decimal("-6.1062")
    )
    assert first.start == Epoch(2026, 5, 3, 0, 0, Decimal(0), TimeSystem.GPS)
    assert first.end == product.header.end_epoch == Epoch(2026, 5, 4, 0, 0, Decimal(0), TimeSystem.GPS)
    assert any(row.observable_1.startswith("L") for row in product.biases if row.observable_1)
    assert any(row.prn.startswith("C") for row in product.biases if row.prn)


def test_wum_orbit_and_clock_same_gps_epoch(archived):
    """Cross-check the SP3 and CLK files' aligned timestamps and native units."""
    path = _wum(archived, "05M_ORB.SP3")
    orbit = gnssio.read(path)
    assert orbit.version == "d"
    assert orbit.header.gps_week == 2417 and orbit.header.interval_s == 300
    assert (len(orbit.epochs), len(orbit.header.satellite_ids)) == (289, 107)
    first = orbit.epochs[0].records[0]
    with gzip.open(path, "rt", encoding="ascii") as raw:
        fields = next(line for line in raw if line.startswith("PG01"))
    assert first.xyz_si == tuple(Decimal(fields[i:i + 14]) * 1000 for i in (4, 18, 32))
    clocks = gnssio.read(_wum(archived, "30S_CLK.CLK"))
    assert len(clocks.records) == 368604
    record = clocks.records[0]
    assert record.epoch == first.epoch and record.identifier == first.satellite == "G01"
    assert record.bias_s == Decimal("0.000287683670761")


def test_wum_erp_native_units(archived):
    """Verify the WUM daily terrestrial rotation row against the original columns."""
    result = gnssio.read(_wum(archived, "01D_ERP.ERP"))
    (row,) = result.records
    assert row.mjd == Decimal("61163.50")
    assert row.values[:5] == tuple(map(Decimal, ("61163.50", "158834", "416719", "321466", "1340")))


def test_wum_attitude_quaternions(archived):
    """Check a complete day and a real normalized attitude quaternion."""
    product = gnssio.read(_wum(archived, "30S_ATT.OBX"))
    assert len(product.epochs) == 2881
    assert product.epochs[0].epoch == Epoch(2026, 5, 3, 0, 0, Decimal(0), TimeSystem.GPS)
    assert product.epochs[-1].epoch == Epoch(2026, 5, 4, 0, 0, Decimal(0), TimeSystem.GPS)
    first = product.epochs[0].records[0]
    assert first.satellite == "G01" and first.type == "ATT"
    assert sum(float(value) ** 2 for value in first.values) == pytest.approx(1, abs=2e-7)
