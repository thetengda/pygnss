"""RINEX observations in source units, including signal and quality flags."""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from ...models.time import Epoch
from .base import (
    _SYSTEMS,
    HeaderRecord,
    Lines,
    RinexHeader,
    calendar,
    header_record,
    number,
    obs_types,
)


@dataclass(frozen=True, slots=True)
class Observation:
    """One signal slot with its original code and on-disk numerical value.

    Blank values and unset LLI/SSI digits are None; an explicit numeric zero is
    preserved but also flagged as missing by is_missing. Scale factors and
    clock or phase corrections are not applied."""

    code: str
    value: float | None
    lli: int | None
    ssi: int | None
    strength_unit: str | None = None

    @property
    def is_missing(self) -> bool:
        """RINEX allows blank or zero to encode a missing observation."""
        return self.value is None or self.value == 0

    @property
    def unit(self) -> str | None:
        """Return meters, cycles, hertz, channel, or the declared strength unit if known."""
        if self.code.startswith("S"):
            return self.strength_unit
        return {"C": "m", "P": "m", "L": "cycle", "D": "Hz", "X": "channel"}.get(self.code[:1])


@dataclass(frozen=True, slots=True)
class SatelliteObservation:
    """A constellation-prefixed satellite ID and signals in the active header order."""

    satellite: str
    signals: tuple[Observation, ...]


@dataclass(frozen=True, slots=True)
class ObservationEpoch:
    """One observation, cycle-slip, or external-event record.

    Time retains the observation time system; external events may omit the
    epoch. Receiver clock offsets, if present, are exact decimal seconds."""

    epoch: Epoch | None
    flag: int
    receiver_clock_offset_s: Decimal | None
    satellites: tuple[SatelliteObservation, ...]
    event_records: tuple[HeaderRecord, ...] = ()

    @property
    def is_cycle_slip_record(self) -> bool:
        """Return whether values are cycle slips (flag 6), not ordinary observables."""
        return self.flag == 6


def _satellite(field: str, default: str | None) -> str:
    if re.fullmatch(r"[GRECJIS](?:\d{2}| \d)", field):
        return f"{field[0]}{int(field[1:]):02d}"
    val = field.strip()
    if default and default in "GRECJIS" and re.fullmatch(r"\d{1,2}", val):
        return f"{default}{int(val):02d}"
    raise ValueError(f"invalid satellite identifier {field!r}")


def _signal(code: str, field: str, strength_unit: str | None) -> Observation:
    val = number(field[:14])
    lli = field[14:15].strip()
    ssi = field[15:16].strip()
    return Observation(
        code,
        val,
        int(lli) if lli else None,
        int(ssi) if ssi else None,
        strength_unit if code.startswith("S") else None,
    )


def _tail(line: str, width: int) -> None:
    if line[width:].strip():
        raise ValueError("more fields than declared in observation header")


def _strength_unit(payload: str) -> str | None:
    value = payload.strip()
    return "dB-Hz" if value.upper() == "DBHZ" else value or None


class _ObservationLayout:
    """Active observation declarations shared by the reader and writer."""

    def __init__(self, header: RinexHeader):
        self.major = int(header.version[0])
        self.system = header.time_system
        self.types = header.observation_types
        strength_rec = header.get("SIGNAL STRENGTH UNIT")
        self.strength_unit = _strength_unit(strength_rec[0]) if strength_rec else None

    def update(self, events: tuple[HeaderRecord, ...]) -> None:
        self.types = obs_types(events, self.major, "O", self.types)
        for rec in events:
            if rec.label == "SIGNAL STRENGTH UNIT":
                self.strength_unit = _strength_unit(rec.value)
        time_code = next(
            (rec.value[48:51].strip() for rec in events if rec.label == "TIME OF FIRST OBS"), ""
        )
        self.system = _SYSTEMS.get(time_code, self.system)


def iter_observations(lines: Lines, header: RinexHeader):
    """Yield one epoch or special event at a time, honoring in-band header changes."""
    layout = _ObservationLayout(header)
    modern = layout.major != 2
    for line in lines:
        if not line.strip():
            continue
        try:
            if modern:
                if not line.startswith(">"):
                    raise ValueError("expected observation epoch beginning with '>'")
                flag, count = int(line[31:32]), int(line[32:35])
                parts = line[1:29].split()
                clock = line[41:56].strip()
                suffix = ""
                if header.version == "4.02" and (extra := line[56:].rstrip()):
                    if not parts or not re.fullmatch(r" [0-9]{5}", extra):
                        raise ValueError("invalid RINEX 4.02 picosecond suffix")
                    suffix = extra[1:]
            else:
                flag, count = int(line[28:29]), int(line[29:32])
                parts = line[:26].split()
                clock = line[68:80].strip()
                suffix = ""
            if flag not in range(7) or not 0 <= count <= 999:
                raise ValueError(f"invalid observation flag/count ({flag}, {count})")
            if not parts and flag in {2, 3, 4, 5}:
                epoch = None
            else:
                epoch = calendar(parts, layout.system, short_year=not modern, second_tail=suffix)
            offset = Decimal(clock) if clock else None
            if offset is not None and not offset.is_finite():
                raise ValueError("non-finite receiver clock offset")
            if 2 <= flag <= 5:
                events = tuple(
                    header_record(lines.require("special event record")) for _ in range(count)
                )
                if flag in {3, 4}:
                    layout.update(events)
                yield ObservationEpoch(epoch, flag, offset, (), events)
                continue
            sats = []
            if modern:
                for _ in range(count):
                    row = lines.require("satellite observations")
                    sat = _satellite(row[:3], None)
                    if sat[0] not in layout.types:
                        raise ValueError(f"no observation type declaration for {sat}")
                    codes = layout.types[sat[0]]
                    _tail(row, 3 + 16 * len(codes))
                    sats.append(
                        SatelliteObservation(
                            sat,
                            tuple(
                                _signal(code, row[3 + 16 * i : 3 + 16 * (i + 1)], layout.strength_unit)
                                for i, code in enumerate(codes)
                            ),
                        )
                    )
            else:
                sat_ids = []
                for i in range(count):
                    if i > 0 and i % 12 == 0:
                        line = lines.require("RINEX 2 satellite list continuation")
                        if line[:32].strip():
                            raise ValueError("invalid RINEX 2 satellite list continuation")
                    j = 32 + 3 * (i % 12)
                    sat_ids.append(_satellite(line[j : j + 3], header.system or "G"))
                codes = layout.types["*"]
                for sat in sat_ids:
                    fields = []
                    for j in range(0, len(codes), 5):
                        row = lines.require("RINEX 2 observation fields")
                        n = min(5, len(codes) - j)
                        _tail(row, 16 * n)
                        fields.extend(
                            _signal(codes[j + i], row[16 * i : 16 * (i + 1)], layout.strength_unit)
                            for i in range(n)
                        )
                    sats.append(SatelliteObservation(sat, tuple(fields)))
            if len({sat.satellite for sat in sats}) != len(sats):
                raise ValueError("duplicate satellite in observation epoch")
            yield ObservationEpoch(epoch, flag, offset, tuple(sats))
        except (ValueError, InvalidOperation) as exc:
            raise lines.error(str(exc)) from exc
