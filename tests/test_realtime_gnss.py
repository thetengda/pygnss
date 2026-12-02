from io import BytesIO, StringIO

import pytest

from pygnss.gnssio.core.exceptions import ParseError, UnsupportedFormatError
from pygnss.gnssio.formats.rtcm import RtcmFramer, RtcmReader, crc24q, encode_frame
from pygnss.gnssio.formats.sbas import GeoSbasReader
from pygnss.gnssio.formats.ssr import IgsSsrReader, decode_igs_ssr


def _bits(*fields):
    # Independently assemble payload from the wire layout in the reference tables.
    s = "".join(f"{value % (1 << width):0{width}b}" for width, value in fields)
    s += "0" * (-len(s) % 8)
    return int(s, 2).to_bytes(len(s) // 8, "big")


def _station(number):
    fields = (
        (12, number),
        (12, 55),
        (6, 20),
        (1, 1),
        (1, 0),
        (1, 1),
        (1, 0),
        (38, -123456789),
        (1, 1),
        (1, 0),
        (38, 341234567),
        (2, 2),
        (38, 526789012),
    )
    return _bits(*(fields + (((16, 1234),) if number == 1006 else ())))


def _igs(kind, *fields, version=1):
    return _bits(
        (12, 4076),
        (3, version),
        (8, kind),
        (20, 1),
        (4, 3),
        (1, 0),
        (4, 3),
        (16, 256),
        (4, 7),
        *fields,
    )


def test_rtcm_framing_chunks_and_recovery():
    assert crc24q(b"123456789") == 0xCDE703
    a = encode_frame(_station(1005))
    b = encode_frame(_station(1006))
    corrupt = a[:-1] + bytes((a[-1] ^ 42,))
    raw = b"abc" + a + corrupt + b + b"\xd3"
    framer = RtcmFramer(strict=False)
    frames = []
    for x in raw:
        frames += framer.feed(bytes((x,)))
    frames += framer.finish()
    assert [f.message_type for f in frames] == [1005, 1006]
    assert [f.offset for f in frames] == [3, 3 + 2 * len(a)]
    assert framer.issues[0].reason == "CRC-24Q mismatch"
    assert framer.issues[-1].reason == "truncated transport header"
    with pytest.raises(ParseError, match="CRC"):
        RtcmReader.parse(BytesIO(raw), use_pyrtcm=False)
    f = RtcmReader.parse(BytesIO(raw), strict=False, chunk_size=7, use_pyrtcm=False)
    assert f.issue_count == framer.issue_count
    msg = f.records[-1].decoded
    assert msg.xyz_m == pytest.approx((-12345.6789, 34123.4567, 52678.9012))
    assert msg.antenna_height_m == pytest.approx(0.1234)


def test_igs_ssr_phase_and_protocol_distinction():
    msg = _igs(
        86,
        (1, 0),
        (1, 1),
        (6, 1),
        (6, 2),
        (5, 1),
        (9, 256),
        (8, -1),
        (5, 4),
        (1, 1),
        (2, 2),
        (4, 5),
        (20, -123),
    )
    rtcm_ssr = encode_frame(_bits((12, 1057), (4, 0)))
    native = encode_frame(msg)
    records = RtcmReader.parse(BytesIO(rtcm_ssr + native), use_pyrtcm=False).records
    assert [x.protocol for x in records] == ["rtcm-ssr", "igs-ssr"]
    ssr = IgsSsrReader.parse(BytesIO(rtcm_ssr + native))
    assert ssr.messages == (records[-1].decoded,)
    s = ssr.messages[0].satellites[0]
    assert s.prn == 194
    assert s.yaw_semicircles == 1 and s.yaw_rate_semicircles_s == -1 / 8192
    assert s.biases[0].value_m == pytest.approx(-0.0123)
    assert s.biases[0].discontinuity_counter == 5
    for unsupported_version in (2, 3):
        with pytest.raises(UnsupportedFormatError, match="version"):
            decode_igs_ssr(_igs(86, version=unsupported_version))


def test_igs_ssr_combined_and_vtec():
    msg = decode_igs_ssr(
        _igs(
            103,
            (1, 1),
            (6, 1),
            (6, 1),
            (8, 12),
            (22, 321),
            (20, -(1 << 19)),
            (20, 63),
            (21, -8),
            (19, -16),
            (19, 5),
            (22, 343),
            (21, 25),
            (27, -127),
        )
    )
    assert msg.header.epoch_time_scale == "BDT"
    assert msg.header.orbit_clock_reference_sow == 6
    assert msg.header.regional_crs
    sat = msg.satellites[0]
    assert sat.orbit_rac_m[1] is None
    assert sat.clock_m_mps_mps2 == pytest.approx((0.0343, 0.000025, -0.00000254))

    vtec = decode_igs_ssr(
        _igs(
            201,
            (9, 30),
            (2, 0),
            (8, 45),
            (4, 0),
            (4, 0),
            (16, 1000),
            (16, -20),
            (16, 30),
            (16, -40),
        )
    )
    assert vtec.vtec_quality_tecu == 1.5
    (layer,) = vtec.layers
    assert layer.height_km == 450
    assert layer.cosine == ((0, 0, 5.0), (1, 0, -0.1), (1, 1, 0.15))
    assert layer.sine == ((1, 1, -0.2),)


def test_geo_sbas_receiver_and_message():
    payload = bytes(range(35))
    header = (
        f"{'     2.10':20}B{'':39}RINEX VERSION / TYPE\n"
        f"{'     1':20}{'receiver':20}{'fw-1':20}REC INDEX/TYPE/VERS\n"
        f"{'':60}END OF HEADER\n"
    )
    record = (
        "122 02 01 29 00 00  0.1  L1    35     1   SBA\n"
        f"  2    {' '.join(f'{b:02X}' for b in payload[:18])}\n"
        f"       {' '.join(f'{b:02X}' for b in payload[18:])}\n"
    )
    f = GeoSbasReader.parse(StringIO(header + record))
    assert f.header.receivers[0].firmware == "fw-1"
    (r,) = f.records
    assert r.data == payload and r.identifier == 122 and r.receiver_index == 1
    assert r.epoch.second.as_tuple().exponent == -1 and r.epoch.system == "GPS"
    with pytest.raises(ParseError, match="hexadecimal data width"):
        GeoSbasReader.parse(StringIO(header + record.rstrip()[:-3]))


def test_orbex_record_schema_and_end_marker():
    from pygnss.gnssio.formats.orbex import OrbexReader
    from pygnss.gnssio.models import TimeSystem

    def row(name, satellite, values):
        return f" {name:3} {satellite:3}{'':14}{len(values)} " + " ".join(values) + "\n"

    data = (
        "%=ORBEX  0.09\n%%\n"
        "+FILE/DESCRIPTION\n TIME_SYSTEM GPS   \n FRAME_TYPE ECEF\n"
        " ORBIT_XYZ_UNITS METERS\n-FILE/DESCRIPTION\n"
        "+SATELLITE/ID_AND_DESCRIPTION\n G07 GPS test\n-SATELLITE/ID_AND_DESCRIPTION\n"
        "+EPHEMERIS/DATA\n## 2024 01 02 03 04 05.100000000001 1\n"
        + row("POS", "G07", ("123.0", "-456.0", "1.5D+06"))
        + row("ATT", "G07", ("1", "0", "0", "0"))
        + "-EPHEMERIS/DATA\n%END_ORBEX\n"
    )
    result = OrbexReader.parse(StringIO(data))
    assert result.epochs[0].epoch.system is TimeSystem.GPS
    assert result.header.description["ORBIT_XYZ_UNITS"] == "METERS"
    assert result.epochs[0].epoch.second.as_tuple().exponent == -12
    assert result.epochs[0].records[0].values == (123, -456, 1500000)
    assert result.epochs[0].records[1].quaternion_scalar_first == (1, 0, 0, 0)
    with pytest.raises(ParseError, match="satellite count"):
        OrbexReader.parse(StringIO(data.replace("05.100000000001 1", "05.100000000001 2")))
    with pytest.raises(ParseError, match="%END_ORBEX"):
        OrbexReader.parse(StringIO(data.replace("%END_ORBEX", "")))


def test_rtcm2_chunked_station_message():
    from decimal import Decimal

    from pygnss.gnssio.formats.rtcm import Rtcm2Reader

    data = _bits(
        (8, 0x66),
        (6, 3),
        (10, 55),
        (13, 123),
        (3, 2),
        (5, 4),
        (3, 1),
        (32, -386929751),
        (32, 343657133),
        (32, 371736938),
    )
    # IS-GPS-200 Table 20-XIV user parity taps; indexed from first data bit.
    parity_taps = (
        (29, 1, 2, 3, 5, 6, 10, 11, 12, 13, 14, 17, 18, 20, 23),
        (30, 2, 3, 4, 6, 7, 11, 12, 13, 14, 15, 18, 19, 21, 24),
        (29, 1, 3, 4, 5, 7, 8, 12, 13, 14, 15, 16, 19, 20, 22),
        (30, 2, 4, 5, 6, 8, 9, 13, 14, 15, 16, 17, 20, 21, 23),
        (30, 1, 3, 5, 6, 7, 9, 10, 14, 15, 16, 17, 18, 21, 22, 24),
        (29, 3, 5, 6, 8, 9, 10, 11, 13, 15, 19, 22, 23, 24),
    )
    a, b = 0, 0
    wire = ""
    for offset in range(0, len(data), 3):
        bits = f"{int.from_bytes(data[offset : offset + 3], 'big'):024b}"
        values = dict(enumerate(map(int, bits), 1)) | {29: a, 30: b}
        parity = "".join(str(sum(values[k] for k in taps) % 2) for taps in parity_taps)
        wire += "".join(str(int(bit) ^ b) for bit in bits) + parity
        a, b = map(int, parity[-2:])
    frame = bytes(0x40 | int(wire[i : i + 6][::-1], 2) for i in range(0, len(wire), 6))
    result = Rtcm2Reader.parse(BytesIO(frame), chunk_size=1)
    (msg,) = result.records
    assert msg.sequence == 2 and msg.station_id == 55
    assert msg.z_count_s == Decimal("73.8")
    assert msg.position_xyz_m == tuple(map(Decimal, ("-3869297.51", "3436571.33", "3717369.38")))
    with pytest.raises(ParseError, match="truncated"):
        Rtcm2Reader.parse(BytesIO(frame[:-1]))


def test_binex_endian_and_checksum_coverage():
    from binascii import crc_hqx
    from functools import reduce
    from operator import xor

    from pygnss.gnssio.formats.binex import BinexReader

    small = b"\x00\x06\x00\x00\x27\x60\x04\x01"
    first = b"\xe2" + small + bytes((reduce(xor, small),))
    # LE: record ID 128 in two bytes; payload length 129 in two bytes.
    large = b"\x80\x01\x81\x01" + bytes(range(129))
    second = b"\xc2" + large + crc_hqx(large, 0).to_bytes(2, "little")
    result = BinexReader.parse(BytesIO(first + second), chunk_size=1)
    metadata, private = result.records
    assert metadata.epoch.to_week_tow() == (1, 1) and metadata.source == 1
    assert private.record_id == 128 and private.byte_order == "little"
    assert private.payload == bytes(range(129)) and private.offset == len(first)
    with pytest.raises(ParseError, match="checksum"):
        BinexReader.parse(BytesIO(first[:-1] + bytes((first[-1] ^ 1,))))
    with pytest.raises(UnsupportedFormatError, match="sync byte"):
        BinexReader.parse(BytesIO(b"\xf2"))
