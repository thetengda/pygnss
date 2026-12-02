"""Generate ANTEX antenna calibration records from their parsed data model."""

from decimal import Decimal
from pathlib import Path
from typing import TextIO

from ...core.exceptions import ParseError
from ...core.provenance import writer_software
from ...core.text_output import write_text
from .reader import _ENDS, AntexData, _width, read_header


def _label(value, width):
    value = value or ""
    if len(value) > width or not value.isascii() or any(ord(c) < 32 for c in value):
        raise ParseError(f"ANTEX text does not fit width {width}")
    return value.ljust(width)


def _record(key, value=""):
    return _label(value, 60) + _label(key, 20).rstrip()


def _decimal(value, width, decimals):
    if value is None:
        return " " * width
    n = Decimal(str(value))
    if not n.is_finite() or n.adjusted() >= width:
        raise ParseError(f"ANTEX value outside F{width}.{decimals}")
    field = f"{n:{width}.{decimals}f}"
    if len(field) != width or Decimal(field) != n:
        raise ParseError(f"ANTEX value cannot be written exactly in F{width}.{decimals}")
    return field


def _validity(epoch):
    if epoch.system.value != "GPS":
        raise ParseError("ANTEX antenna validity requires GPS time")
    return "".join(
        f"{field:6d}" for field in (epoch.year, epoch.month, epoch.day, epoch.hour, epoch.minute)
    ) + _decimal(epoch.second, 13, 7)


def _metadata(original, fields, *, canonical=False):
    if canonical:
        for label, payload in fields.items():
            if payload is not None:
                yield _record(label, payload)
        for label, payload in original:
            if label not in fields:
                yield _record(label, payload)
        return
    emitted = set()
    for label, payload in original:
        if label in fields:
            if label in emitted:
                continue
            emitted.add(label)
            payload = fields[label]
        if payload is not None:
            yield _record(label, payload)
    for label, payload in fields.items():
        if label not in emitted and payload is not None:
            yield _record(label, payload)


def _pattern(pattern, cal, legacy):
    kind = pattern.kind
    end = "END OF FREQUENCY" if legacy and kind == "PHASE" else _ENDS.get(kind)
    if end is None or kind not in ({cal.kind, "PHASE_RMS"} if legacy else {cal.kind}):
        raise ParseError("ANTEX pattern type differs from calibration")
    start = "START" + end[3:]
    if (
        not pattern.bands
        or len(pattern.bands) > 10
        or any(len(band) != 3 or not band.isascii() or not band.isalnum() for band in pattern.bands)
    ):
        raise ParseError("ANTEX invalid frequency bands")
    bands = "".join(f"   {band}" for band in pattern.bands)
    yield _record(start, bands)
    offset_label = "NORTH / EAST / UP" if legacy else ("OFFSET" if kind == "GAIN" else "X / Y / Z")
    if pattern.offset is not None:
        if (
            len(pattern.offset) != (1 if kind == "GAIN" else 3)
            or pattern.offset_label != offset_label
        ):
            raise ParseError("ANTEX offset does not match frequency pattern format")
        offset = "".join(_decimal(x, 10, 2) for x in pattern.offset)
        # Preserve only an unknown suffix, not the parsed numeric offsets.
        suffix = next((v[len(offset) :] for k, v in pattern.records if k == offset_label), "")
        yield _record(offset_label, offset + suffix)
    elif kind != "PHASE_RMS":
        raise ParseError("ANTEX required offset is missing")
    for label, payload in pattern.records:
        if label != offset_label:
            if label.startswith(("START OF ", "END OF ")):
                raise ParseError("ANTEX unexpected marker in ancillary pattern records")
            yield _record(label, payload)
    n = _width(cal.zenith_grid_deg)
    seen = set()
    for row in pattern.rows:
        az = row.azimuth_deg
        if az in seen or len(row.values) != n or (legacy and None in row.values):
            raise ParseError("ANTEX duplicate azimuth, wrong grid size or missing legacy value")
        seen.add(az)
        pos = "   NOAZI" if az is None else _decimal(az, 8, 1)
        yield pos + "".join(_decimal(v, 8, 2) for v in row.values)
    step = cal.azimuth_step_deg
    if not step.is_finite() or step < 0:
        raise ParseError("ANTEX invalid azimuth step")
    required = {None} if legacy else set()
    if step:
        turns = Decimal(360) / step
        if turns != int(turns) or not 1 <= turns <= 10000:
            raise ParseError("ANTEX invalid azimuth step")
        required.update(i * step for i in range(int(turns) + 1))
    if not seen or seen != required:
        raise ParseError("ANTEX missing or off-grid azimuth rows")
    yield _record(end, bands if legacy else "")


def _calibration(cal, original, identity, legacy):
    if not legacy:
        yield _record("START OF CALIB")
    count = sum(p.kind == cal.kind for p in cal.patterns)
    if count == 0 or (legacy and cal.kind != "PHASE"):
        raise ParseError("ANTEX invalid calibration type/count")
    method = None
    if any(v is not None for v in (cal.method, cal.agency, cal.sample_count, cal.date)):
        numbers = "" if cal.sample_count is None else str(cal.sample_count)
        method = (
            _label(cal.method, 20)
            + _label(cal.agency, 20)
            + _label(numbers, 6).rstrip().rjust(6)
            + " " * 4
            + _label(cal.date, 10)
        )
    fields = {
        **identity,
        **(
            {"# OF FREQUENCIES": f"{count:6d}"}
            if legacy
            else {"TYPE / # OF FREQS": f"{cal.kind:10}{count:6d}"}
        ),
        "METH / BY / # / DATE": method if method is not None or legacy else "",
        "VALID FROM": _validity(cal.valid_from) if cal.valid_from else None,
        "VALID UNTIL": _validity(cal.valid_until) if cal.valid_until else None,
        "DAZI": "  " + _decimal(cal.azimuth_step_deg, 6, 1),
        "ZEN1 / ZEN2 / DZEN": "  " + "".join(_decimal(v, 6, 1) for v in cal.zenith_grid_deg),
    }
    yield from _metadata(original, fields, canonical=not legacy)
    for pattern in cal.patterns:
        yield from _pattern(pattern, cal, legacy)
    if not legacy:
        yield _record("END OF CALIB")


def _antenna(antenna, legacy):
    yield _record("START OF ANTENNA")
    if legacy:
        if len(antenna.calibrations) != 1 or (
            antenna.is_satellite != bool(antenna.svn or antenna.cospar)
            or antenna.prn != (antenna.serial if antenna.is_satellite else None)
        ):
            raise ParseError("ANTEX 1.4 antenna identity or calibration count is inconsistent")
        identity = {
            "TYPE / SERIAL NO": (
                _label(antenna.name, 20)
                + _label(antenna.serial, 20)
                + _label(antenna.svn, 10)
                + _label(antenna.cospar, 10)
            )
        }
        yield from _calibration(antenna.calibrations[0], antenna.records, identity, True)
    else:
        if not antenna.calibrations:
            raise ParseError("ANTEX 2.0 antenna needs a calibration")
        if antenna.prn is not None or antenna.cospar is not None:
            raise ParseError("ANTEX 2.0 cannot represent PRN or COSPAR in an antenna identity")
        if antenna.is_satellite:
            if antenna.serial is not None or not antenna.svn:
                raise ParseError("ANTEX 2.0 satellite requires an SVN and has no serial field")
            if antenna.origin not in {"COM", "ARP"}:
                raise ParseError("ANTEX 2.0 satellite requires COM or ARP origin")
            identity = {
                "TYPE / SVN": _label(antenna.name, 20) + " " * 20 + _label(antenna.svn, 4),
                "ORIGIN": antenna.origin,
                "TYPE / SN": None,
            }
        else:
            if antenna.svn is not None or antenna.origin is not None:
                raise ParseError("ANTEX 2.0 receiver has no SVN or origin field")
            identity = {
                "TYPE / SN": _label(antenna.name, 20) + _label(antenna.serial, 20),
                "TYPE / SVN": None,
                "ORIGIN": None,
            }
        yield from _metadata(antenna.records, identity, canonical=True)
        for cal in antenna.calibrations:
            yield from _calibration(cal, cal.records, {}, False)
    yield _record("END OF ANTENNA")


class AntexWriter:
    """Write same-version ANTEX including typed phase, RMS, code and gain data."""

    @staticmethod
    def write(data: AntexData, destination: str | Path | TextIO) -> None:
        """Generate the antenna and calibration sections from parsed fields."""
        if not isinstance(data, AntexData) or data.version not in ("1.4", "2.0"):
            raise ParseError("ANTEX writer requires a supported ANTEX model")
        legacy = data.version == "1.4"
        header = data.header
        first = _record(
            "ANTEX VERSION / SYST" if legacy else "ANTEX VERSION",
            f"{data.version:>8}" + (" " * 12 + (header.system or "") if legacy else ""),
        )
        original = (first, *(_record(k, v) for k, v in header.records), _record("END OF HEADER"))
        if read_header(iter(original)) != header:
            raise ParseError("ANTEX header differs from its declaration")
        stamp = f"Written by {writer_software()}"
        comments = () if ("COMMENT", stamp) in header.records else (_record("COMMENT", stamp),)

        def emit(stream):
            stream.writelines(row + "\n" for row in (*original[:-1], *comments, original[-1]))
            for antenna in data.antennas:
                stream.writelines(row + "\n" for row in _antenna(antenna, legacy))
            stream.writelines(_record(k, v) + "\n" for k, v in data.extra_records)

        write_text(destination, emit)
