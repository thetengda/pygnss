"""Bias-SINEX 1.00 (OSB, DSB/DCB, ISB and extensible bias labels)."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError
from ...models.time import Epoch
from ..sinex.base import Block, Header, epoch, frame, header, number, system_of
from .writer import BiasSinexWriter

__all__ = ["Bias", "BiasSinex", "BiasSinexReader", "BiasSinexWriter"]


@dataclass(frozen=True, slots=True)
class Bias:
    """A bias in its declared unit, with optional slope, uncertainties, and open endpoints."""

    kind: str
    svn: str | None
    prn: str | None
    station: str | None
    observable_1: str | None
    observable_2: str | None
    start: Epoch | None
    end: Epoch | None
    unit: str
    value: Decimal
    standard_deviation: Decimal | None
    slope: Decimal | None
    slope_standard_deviation: Decimal | None
    raw: str = field(default="", compare=False, repr=False)
    extension: str = ""


@dataclass(frozen=True, slots=True)
class BiasSinex:
    """Typed Bias-SINEX solutions and ordered description entries with raw blocks."""

    version: str
    header: Header
    description: tuple[tuple[str, str], ...]
    biases: tuple[Bias, ...]
    blocks: tuple[Block, ...]
    source_lines: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def records(self) -> tuple[Bias, ...]:
        """Return the bias solution rows in file order, without dropping repeated entries."""
        return self.biases


def _description(blocks: tuple[Block, ...]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (line[1:41].strip(), line[41:].strip())
        for block in blocks
        if block.name == "BIAS/DESCRIPTION"
        for _, line in block.records()
    )


class BiasSinexReader(TextReader):
    """Read Bias-SINEX 1.00 without converting native bias or slope units."""

    # CODE archives can contain legacy non-UTF-8 bytes in descriptive text.
    text_errors = "surrogateescape"

    @classmethod
    def parse(cls, stream: TextIO, **options) -> BiasSinex:
        """Parse fixed-column bias records; blank optional values and open epochs become None."""
        source_lines: list[str] = []
        version, raw, blocks = frame(
            stream, "BIA", lambda v: v == "1.00", source_lines=source_lines
        )
        if not raw.isascii():
            raise ParseError("Bias-SINEX file header must be ASCII")
        desc = _description(blocks)
        system = system_of(dict(desc).get("TIME_SYSTEM", ""))
        rows = []
        for block in blocks:
            if block.name != "BIAS/SOLUTION":
                continue
            for line_no, line in block.records():
                try:
                    if not line.isascii():
                        raise ParseError("Bias-SINEX solution fields must be ASCII")
                    kind = line[1:5].strip()
                    unit = line[65:69].strip()
                    if not kind or not unit:
                        raise ParseError("missing bias label or unit")
                    fields = tuple(
                        line[a:b].strip() or None
                        for a, b in ((6, 10), (11, 14), (15, 24), (25, 29), (30, 34))
                    )
                    start = epoch(line[35:49].strip(), system)
                    end = epoch(line[50:64].strip(), system, gps_end_of_day=True)
                    value = number(line[70:91], required=True)
                    assert value is not None
                    rows.append(
                        Bias(
                            kind,
                            *fields,
                            start,
                            end,
                            unit,
                            value,
                            number(line[92:103]),
                            number(line[104:125]),
                            number(line[126:137]),
                            line,
                            line[137:].rstrip(),
                        )
                    )
                except ParseError as exc:
                    raise ParseError(f"BIAS/SOLUTION line {line_no}: {exc}") from exc
        return BiasSinex(
            version,
            header(raw, system, gps_end_of_day=True),
            desc,
            tuple(rows),
            blocks,
            tuple(source_lines),
        )
