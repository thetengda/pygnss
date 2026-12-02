"""Shared RINEX header and line handling; no numerical corrections applied."""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from math import isfinite
from types import MappingProxyType

from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem


@dataclass(frozen=True, slots=True)
class HeaderRecord:
    """A fixed-width header record retaining its label, opaque payload and source text."""

    label: str
    value: str
    raw: str


@dataclass(frozen=True, slots=True)
class RinexHeader:
    """Common RINEX header summary, plus all known and unknown source records.

    Epochs retain declared time systems; the RINEX 2 observation type list is
    keyed by '*'. Approximate ECEF position and antenna H/E/N are in meters.
    Absent metadata is None. Compact encoding metadata is reported separately."""

    version: str
    file_type: str
    system: str | None
    records: tuple[HeaderRecord, ...]
    observation_types: Mapping[str, tuple[str, ...]]
    time_system: TimeSystem
    first_epoch: Epoch | None
    last_epoch: Epoch | None
    marker_name: str | None
    approximate_position_m: tuple[float, float, float] | None
    antenna_delta_hen_m: tuple[float, float, float] | None
    receiver: tuple[str, str, str] | None
    antenna: tuple[str, str] | None
    clock_offsets_applied: int | None
    compact_version: str | None = None
    compact_records: tuple[HeaderRecord, ...] = ()

    def get(self, label: str) -> tuple[str, ...]:
        """Return all fixed-width payloads for a header label in source order."""
        return tuple(r.value for r in self.records if r.label == label)


class Lines:
    """Track source lines for diagnostics; iteration makes no read-ahead."""

    def __init__(self, rows: Iterator[str]):
        """Wrap source lines with a counter that begins before the first line."""
        self.rows = iter(rows)
        self.number = 0

    def __iter__(self):
        """Return this single-use line iterator."""
        return self

    def __next__(self) -> str:
        """Read the next line without CR/LF, preserving all other fixed-width spaces."""
        line = next(self.rows)
        self.number += 1
        return line.rstrip("\r\n")

    def require(self, what: str) -> str:
        """Read a mandatory line or raise an error naming the expected record."""
        line = next(self, None)
        if line is None:
            raise self.error(f"unexpected EOF reading {what}")
        return line

    def error(self, message: str) -> ParseError:
        """Create a format error annotated with the current source line number."""
        return ParseError(f"RINEX line {self.number}: {message}")


def number(value: str) -> float | None:
    """Read a RINEX Fortran numeric field. Blanks are not zeros."""
    value = value.strip()
    if not value:
        return None
    result = float(value.replace("D", "E").replace("d", "e"))
    if not isfinite(result):
        raise ValueError("non-finite number")
    return result


def year_2digit(year: int) -> int:
    """Expand a RINEX two-digit year using the inclusive 1980 to 2079 interval."""
    if not 0 <= year < 100:
        raise ValueError(f"expected a two-digit year, got {year}")
    return year + (1900 if year >= 80 else 2000)


_SYSTEMS = {
    "GPS": TimeSystem.GPS,
    "GLO": TimeSystem.GLO,
    "GAL": TimeSystem.GAL,
    "BDT": TimeSystem.BDT,
    "QZS": TimeSystem.QZS,
    "IRN": TimeSystem.IRN,
    "UTC": TimeSystem.UTC,
}
_NAV_SYSTEMS = {
    "G": TimeSystem.GPS,
    "R": TimeSystem.GLO,
    "E": TimeSystem.GAL,
    "C": TimeSystem.BDT,
    "J": TimeSystem.QZS,
    "S": TimeSystem.GPS,
    "I": TimeSystem.IRN,
}
_OBS_SYSTEMS = _NAV_SYSTEMS


def calendar(
    parts: list[str], system: TimeSystem, *, short_year: bool = False, second_tail: str = ""
) -> Epoch:
    """Parse native calendar fields, exactly combining any picosecond suffix."""
    if len(parts) != 6:
        raise ValueError("expected six epoch fields")
    y, m, d, h, minute = [int(x) for x in parts[:5]]
    seconds = parts[5]
    if second_tail:
        if not (
            re.fullmatch(r"[0-9]{1,2}\.[0-9]{7}", seconds)
            and re.fullmatch(r"[0-9]{5}", second_tail)
        ):
            raise ValueError("invalid RINEX 4.02 picosecond epoch")
        # Decimal construction from text is exact, regardless of the caller's context.
        seconds += second_tail
    sec = Decimal(seconds)
    if not sec.is_finite() or not 0 <= sec < 61:
        raise ValueError("seconds outside 0–60")
    return Epoch(year_2digit(y) if short_year else y, m, d, h, minute, sec, system)


def header_record(line: str) -> HeaderRecord:
    """Split payload and label at columns 60 and 80, retaining source text."""
    return HeaderRecord(line[60:80].strip(), line[:60], line)


def obs_types(
    records: tuple[HeaderRecord, ...],
    major: int,
    kind: str,
    inherited: Mapping[str, tuple[str, ...]] | None = None,
) -> Mapping[str, tuple[str, ...]]:
    """Assemble and verify ordered OBS/MET codes, inheriting unaffected declarations."""
    modern = kind == "O" and major >= 3
    label = "SYS / # / OBS TYPES" if modern else "# / TYPES OF OBSERV"
    expected: dict[str, int] = {}
    by_system: dict[str, list[str]] = {}
    last = "*"
    for rec in records:
        if rec.label != label:
            continue
        val = rec.value
        if modern:
            if val[:1].strip():
                last = val[0]
                if last in expected:
                    raise ValueError(f"duplicate observation type declaration for {last}")
                expected[last] = int(val[3:6])
                by_system[last] = []
            elif last not in expected:
                raise ValueError("orphan observation type continuation")
            entries = [val[j : j + 3].strip() for j in range(7, 59, 4)]
        else:
            if val[:6].strip():
                if "*" in expected:
                    raise ValueError("duplicate observation type declaration")
                expected["*"] = int(val[:6])
                by_system["*"] = []
            elif "*" not in expected:
                raise ValueError("orphan observation type continuation")
            entries = [val[j : j + 6].strip() for j in range(6, 60, 6)]
        by_system[last].extend(x for x in entries if x)
    for system, count in expected.items():
        if count < 1 or len(by_system[system]) != count:
            raise ValueError(
                f"observation type count for {system}: expected {count}, got {len(by_system[system])}"
            )
        if len(set(by_system[system])) != count:
            raise ValueError(f"duplicate observation codes for {system}")
    result = dict(inherited or {})
    result.update({k: tuple(v) for k, v in by_system.items()})
    return MappingProxyType(result)


def read_header(lines: Lines) -> RinexHeader:
    """Consume records through END OF HEADER and leave the iterator at the body."""
    first = header_record(lines.require("version header"))
    if first.label != "RINEX VERSION / TYPE":
        raise lines.error("expected RINEX VERSION / TYPE")
    version = first.value[:9].strip()
    # Some official legacy NAV archives write version 2 as an integer.
    if version in {"2", "2.0"}:
        version = "2.00"
    if version not in {
        "2.00",
        "2.01",
        "2.10",
        "2.11",
        "2.12",
        "3.00",
        "3.01",
        "3.02",
        "3.03",
        "3.04",
        "3.05",
        "4.00",
        "4.01",
        "4.02",
    }:
        raise UnsupportedFormatError(f"unsupported RINEX version {version!r}")
    major = int(version[0])
    kind = first.value[20:21]
    system = first.value[40:41].strip() or None
    if version == "2.12" and kind == "N" and system in {"E", "J"}:
        # The 2.12 extensions use N with an explicit constellation marker.
        pass
    elif major == 2 and kind in {"N", "G", "L", "H", "J", "B", "I", "C"}:
        system = {"N": "G", "G": "R", "L": "E", "H": "S", "J": "J", "B": "C", "I": "I", "C": "C"}[
            kind
        ]
        kind = "N"
    if kind not in {"O", "N", "M"}:
        raise UnsupportedFormatError(f"RINEX {version} file type {kind!r} is not OBS/NAV/MET")
    records = [first]
    for line in lines:
        rec = header_record(line)
        records.append(rec)
        if rec.label == "END OF HEADER":
            break
    else:
        raise lines.error("missing END OF HEADER")
    raw = tuple(records)

    def value(label: str):
        return next((r.value for r in raw if r.label == label), None)

    def vector(label: str):
        field = value(label)
        if field is None:
            return None
        vals = tuple(number(field[i : i + 14]) for i in (0, 14, 28))
        if any(x is None for x in vals):
            raise ValueError(f"missing field in {label}")
        return vals

    def metadata(label: str, n: int):
        field = value(label)
        return (
            tuple(field[i * 20 : i * 20 + 20].strip() for i in range(n))
            if field is not None
            else None
        )

    try:
        types = obs_types(raw, major, kind)
        if kind in {"O", "M"} and not types:
            raise ValueError("missing observation type declarations")
        st = value("TIME OF FIRST OBS")
        et = value("TIME OF LAST OBS")
        fallback = (
            _OBS_SYSTEMS.get(system or "G", TimeSystem.UNKNOWN)
            if kind == "O"
            else TimeSystem.UNKNOWN
        )
        code = st[48:51].strip() if st else ""
        ts = _SYSTEMS.get(code, TimeSystem.UNKNOWN) if code else fallback
        first_epoch = calendar(st[:43].split(), ts) if st else None
        last_code = et[48:51].strip() if et else ""
        last_ts = _SYSTEMS.get(last_code, TimeSystem.UNKNOWN) if last_code else ts
        last_epoch = calendar(et[:43].split(), last_ts) if et else None
        marker = value("MARKER NAME")
        clock = value("RCV CLOCK OFFS APPL")
        return RinexHeader(
            version,
            kind,
            system,
            raw,
            types,
            ts,
            first_epoch,
            last_epoch,
            marker.strip() if marker else None,
            vector("APPROX POSITION XYZ"),
            vector("ANTENNA: DELTA H/E/N"),
            metadata("REC # / TYPE / VERS", 3),
            metadata("ANT # / TYPE", 2),
            int(clock[:6]) if clock else None,
        )
    except (ValueError, InvalidOperation) as exc:
        raise lines.error(str(exc)) from exc
