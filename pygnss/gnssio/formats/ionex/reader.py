"""IONEX 1.0 map files, preserving native grids and auxiliary records."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError
from ...models.time import Epoch, TimeSystem


@dataclass(frozen=True, slots=True)
class GridAxis:
    """Grid endpoints and signed increment as written in the file.

    Units come from context: degrees for latitude and longitude, km for height.
    A zero increment represents a singleton axis when its endpoints coincide.
    """

    start: Decimal
    stop: Decimal
    increment: Decimal

    @property
    def size(self) -> int:
        """Return the inclusive node count, raising ParseError for invalid axes."""
        if not all(value.is_finite() for value in (self.start, self.stop, self.increment)):
            raise ParseError("nonfinite IONEX grid axis")
        if not self.increment:
            if self.start != self.stop:
                raise ParseError("zero grid increment on non-singleton IONEX axis")
            return 1
        span = (self.stop - self.start) / self.increment
        if span < 0 or span != span.to_integral_value():
            raise ParseError("inconsistent IONEX grid endpoints and increment")
        return int(span) + 1

    @property
    def coordinates(self) -> tuple[Decimal, ...]:
        """Return exact Decimal coordinates in native ascending or descending order."""
        return tuple(self.start + i * self.increment for i in range(self.size))


@dataclass(frozen=True, slots=True)
class IonexBias:
    """A satellite or station differential code bias and RMS in nanoseconds."""

    identifier: str
    bias_ns: Decimal
    rms_ns: Decimal
    station: str | None = None
    domes: str | None = None


_BIAS_LABELS = {"PRN / BIAS / RMS", "STATION / BIAS / RMS"}


def _bias(label: str, value: str) -> IonexBias:
    if label == "PRN / BIAS / RMS":
        ident, bias, rms = value[3:6].strip(), value[6:16], value[16:26]
        station = domes = None
        valid = len(ident) in (2, 3) and ident[-2:].isdigit()
    else:
        ident = value[3:4].strip()
        station, domes = value[6:10].strip(), value[11:20].strip() or None
        bias, rms = value[26:36], value[36:46]
        valid = bool(station)
    try:
        b, r = Decimal(bias.strip()), Decimal(rms.strip())
        if valid and b.is_finite() and r.is_finite() and r >= 0:
            return IonexBias(ident, b, r, station, domes)
    except ArithmeticError:
        pass
    raise ParseError(f"invalid IONEX {label} record")


@dataclass(frozen=True, slots=True)
class IonexHeader:
    """Product metadata and native grid geometry for an IONEX file.

    The interval is in seconds, heights and base radius in km, and latitude and
    longitude in degrees. IONEX labels the epoch time scale UT, represented here
    as UTC; unprovided optional metadata is None. Standard DCBs use native nanoseconds.
    """

    version: str
    system: str
    first_epoch: Epoch | None
    last_epoch: Epoch | None
    interval_s: int | None
    map_count: int | None
    mapping_function: str | None
    base_radius_km: Decimal | None
    dimension: int
    latitude_deg: GridAxis
    longitude_deg: GridAxis
    height_km: GridAxis
    exponent: int
    records: tuple[tuple[str, str], ...]
    version_record: str = ""
    biases: tuple[IonexBias, ...] = ()


@dataclass(frozen=True, slots=True)
class IonexRow:
    """Values are raw integers; compare coordinate origin before concatenating."""

    latitude_deg: Decimal
    longitude_deg: GridAxis
    height_km: Decimal
    raw_values: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class IonexMap:
    """One map. Stored raw 9999 is missing.

    HEIGHT values are offsets in km from HGT1, not absolute heights.
    The IONEX 1.0 format denotes the epoch scale as UT.
    """

    kind: str
    number: int
    epoch: Epoch
    exponent: int
    rows: tuple[IonexRow, ...]
    extra_records: tuple[tuple[str, str], ...] = ()

    @property
    def unit(self) -> str:
        """Return km for HEIGHT offsets or TECU for TEC and RMS maps."""
        return "km" if self.kind == "HEIGHT" else "TECU"

    def scaled_values(self, row: IonexRow) -> tuple[Decimal | None, ...]:
        """Scale one row by ten to the map exponent, mapping raw 9999 to None."""
        scale = Decimal(10) ** self.exponent
        return tuple(None if value == 9999 else value * scale for value in row.raw_values)

    def at(self, latitude_deg: float, longitude_deg: float, height_km: float) -> Decimal | None:
        """Return a grid-node value. Does not interpolate or wrap longitude."""
        lat, lon, hgt = (Decimal(str(x)) for x in (latitude_deg, longitude_deg, height_km))
        for row in self.rows:
            if row.latitude_deg == lat and row.height_km == hgt:
                try:
                    i = row.longitude_deg.coordinates.index(lon)
                except ValueError:
                    break
                return self.scaled_values(row)[i]
        raise KeyError((latitude_deg, longitude_deg, height_km))


@dataclass(frozen=True, slots=True)
class IonexData:
    """File version, header, complete maps in file order, and extra body records."""

    version: str
    header: IonexHeader
    maps: tuple[IonexMap, ...]
    extra_records: tuple[tuple[str, str], ...] = ()


_MAP_KINDS = ("TEC", "RMS", "HEIGHT")


def _record(line: str) -> tuple[str, str]:
    return line[60:].strip(), line[:60].rstrip()


def _epoch(value: str) -> Epoch:
    fields = value.split()
    if len(fields) != 6:
        raise ParseError("IONEX epoch must have six fields")
    return Epoch(*map(int, fields[:5]), Decimal(fields[5]), TimeSystem.UTC)


def _axis(value: str) -> GridAxis:
    padded = value.ljust(20)
    return GridAxis(*(Decimal(padded[i : i + 6].strip()) for i in (2, 8, 14)))


def read_header(lines: Iterator[str]) -> IonexHeader:
    """Consume only the IONEX header, leaving the stream at the body."""
    try:
        version_record = next(lines).rstrip("\r\n")
        label, value = _record(version_record)
        if label != "IONEX VERSION / TYPE" or value[20:21] != "I":
            raise ParseError("missing IONEX version/type record")
        version = value[:8].strip()
        if Decimal(version) != Decimal("1.0"):
            raise UnsupportedFormatError(f"unsupported IONEX version: {version}")
        system = value[40:60].strip()
        records = []
        biases = []
        aux = False
        fields = {}
        for line in lines:
            label, value = _record(line)
            if label == "END OF HEADER":
                if aux:
                    raise ParseError("unterminated IONEX auxiliary data")
                break
            records.append((label, value))
            if label in _BIAS_LABELS:
                biases.append(_bias(label, value))
            if label == "START OF AUX DATA":
                if aux:
                    raise ParseError("nested IONEX auxiliary data")
                aux = True
            elif label == "END OF AUX DATA":
                if not aux:
                    raise ParseError("unexpected IONEX end of auxiliary data")
                aux = False
            elif not aux:
                fields[label] = value
        else:
            raise ParseError("unterminated IONEX header")

        def get(label, converter):
            return converter(fields[label]) if label in fields else None

        dim = int(fields["MAP DIMENSION"])
        if dim not in (2, 3):
            raise ParseError(f"invalid IONEX map dimension: {dim}")
        start, end = (get(f"EPOCH OF {which} MAP", _epoch) for which in ("FIRST", "LAST"))
        lat = _axis(fields["LAT1 / LAT2 / DLAT"])
        lon = _axis(fields["LON1 / LON2 / DLON"])
        height = _axis(fields["HGT1 / HGT2 / DHGT"])
        # Real products generally have 5-degree grids; cap grid sizes before allocating.
        if lat.size * lon.size * height.size > 10_000_000:
            raise ParseError("IONEX grid is too large")
        if dim == 2 and height.size != 1:
            raise ParseError("two-dimensional IONEX requires one height")
        exp = int(fields.get("EXPONENT", "-1"))
        if not -99 <= exp <= 99:
            raise ParseError(f"unsupported IONEX exponent {exp}")
        return IonexHeader(
            version,
            system,
            start,
            end,
            get("INTERVAL", int),
            get("# OF MAPS IN FILE", int),
            get("MAPPING FUNCTION", str.strip),
            get("BASE RADIUS", Decimal),
            dim,
            lat,
            lon,
            height,
            exp,
            tuple(records),
            version_record,
            tuple(biases),
        )
    except ParseError:
        raise
    except (ArithmeticError, ValueError, KeyError, StopIteration) as exc:
        raise ParseError(f"invalid or truncated IONEX header: {exc}") from exc


def _values(lines: Iterator[str], count: int) -> tuple[int, ...]:
    result: list[int] = []
    while len(result) < count:
        data = next(lines).rstrip("\r\n").rstrip()
        if not data or len(data) % 5 or len(data) > 80:
            raise ParseError("malformed IONEX grid values (expected 5 columns each)")
        result.extend(int(data[i : i + 5]) for i in range(0, len(data), 5))
    if len(result) != count:
        raise ParseError("IONEX longitude row has more values than its grid")
    return tuple(result)


def _read_map(
    lines: Iterator[str],
    kind: str,
    number: int,
    header: IonexHeader,
    related_epoch: Epoch | None,
) -> IonexMap:
    epoch = None
    exponent = header.exponent
    extra = []
    rows = []
    expected_rows = set(product(header.latitude_deg.coordinates, header.height_km.coordinates))
    for line in lines:
        label, value = _record(line)
        if label == "EPOCH OF CURRENT MAP":
            if epoch is not None:
                raise ParseError(f"duplicate IONEX {kind} map epoch")
            epoch = _epoch(value)
        elif label == "EXPONENT":
            exponent = int(value)
            if not -99 <= exponent <= 99:
                raise ParseError(f"unsupported IONEX exponent {exponent}")
        elif label == "LAT/LON1/LON2/DLON/H":
            lat, lon1, lon2, dlon, height = [
                Decimal(value[i : i + 6].strip()) for i in range(2, 32, 6)
            ]
            axis = GridAxis(lon1, lon2, dlon)
            if axis != header.longitude_deg or (lat, height) not in expected_rows:
                raise ParseError(f"IONEX grid row ({lat}, {height}) is duplicate or off-grid")
            expected_rows.remove((lat, height))
            rows.append(IonexRow(lat, axis, height, _values(lines, axis.size)))
        elif label == f"END OF {kind} MAP":
            if epoch is not None and related_epoch is not None and epoch != related_epoch:
                raise ParseError(f"IONEX {kind} epoch differs from the associated TEC map")
            epoch = epoch if epoch is not None else related_epoch
            if int(value) != number or epoch is None or expected_rows:
                raise ParseError(f"incomplete or mismatched IONEX {kind} map {number}")
            return IonexMap(kind, number, epoch, exponent, tuple(rows), tuple(extra))
        elif label.startswith(("START OF ", "END OF ")):
            raise ParseError(f"misplaced IONEX section marker: {label}")
        elif line.strip():
            extra.append((label, value))
    raise ParseError(f"unterminated IONEX {kind} map {number}")


def _body(lines: Iterator[str], header: IonexHeader, extra: list | None = None):
    count = 0
    ended = False
    tec_epochs: dict[int, Epoch] = {}
    seen: set[tuple[str, int]] = set()
    try:
        for line in lines:
            label, value = _record(line)
            if label in {f"START OF {kind} MAP" for kind in _MAP_KINDS}:
                kind = label.split()[2]
                number = int(value)
                if number < 1 or (kind, number) in seen:
                    raise ParseError(f"invalid or duplicate IONEX {kind} map number {number}")
                seen.add((kind, number))
                related_epoch = tec_epochs.get(number) if kind != "TEC" else None
                current = _read_map(lines, kind, number, header, related_epoch)
                if kind == "TEC":
                    count += 1
                    tec_epochs[number] = current.epoch
                yield current
            elif label == "END OF FILE":
                ended = True
                break
            elif label.startswith(("START OF ", "END OF ")):
                raise ParseError(f"unsupported or misplaced IONEX section marker: {label}")
            elif line.strip() and extra is not None:
                extra.append((label, value))
        if not ended:
            raise ParseError("missing IONEX END OF FILE")
        if header.map_count is not None and count != header.map_count:
            raise ParseError(f"expected {header.map_count} IONEX TEC maps, found {count}")
        if any(line.strip() for line in lines):
            raise ParseError("nonblank data following IONEX END OF FILE")
    except ParseError:
        raise
    except (ArithmeticError, ValueError, StopIteration) as exc:
        raise ParseError(f"invalid or truncated IONEX map: {exc}") from exc


class IonexReader(TextReader):
    """Parse IONEX 1.0; iter_records streams complete maps from a text stream."""

    @classmethod
    def parse_header(cls, stream: TextIO) -> IonexHeader:
        """Read header metadata without materializing the scientific records."""
        return read_header(iter(stream))

    @classmethod
    def parse(cls, stream: TextIO, **options) -> IonexData:
        """Read all maps from a decoded, caller-owned stream.

        Check declared grid coverage, record boundaries and the TEC map count.
        Invalid records raise ParseError.
        """
        if options:
            raise TypeError(f"unexpected IONEX options: {', '.join(options)}")
        lines = iter(stream)
        header = read_header(lines)
        extra: list[tuple[str, str]] = []
        maps = tuple(_body(lines, header, extra))
        return IonexData(header.version, header, maps, tuple(extra))

    @classmethod
    def iter_records(cls, stream: TextIO) -> Iterator[IonexMap]:
        """Yield complete maps in file order without closing the decoded stream."""
        lines = iter(stream)
        yield from _body(lines, read_header(lines))
