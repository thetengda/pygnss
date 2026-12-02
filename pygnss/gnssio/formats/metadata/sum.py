"""Read the IGS final orbit-combination SUM report and locate its tables."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError

_HEADING = re.compile(r"^\s*(?:\d+[.)]\s*)?([A-Z][A-Z0-9 ,/()\-]{4,})\s*:?\s*$")
_SUM_VERSION = re.compile(r"\bsum-file\s+Version\s+(\d+\.\d+)", re.IGNORECASE)
_REPORT_WEEK = re.compile(r"\borbit\s+combination\s*[-–]\s*week\s+(\d+)", re.IGNORECASE)
_TABLE = re.compile(r"^\s*Table\s+(\d+(?:\.\d+)*)\b[ :] *(.*)$", re.IGNORECASE)
_TABLE_WEEK = re.compile(r"\bGPS week:\s*(\d+)")
_TABLE_DAY = re.compile(r"\bDay:\s*([0-6])")
_TABLE_MJD = re.compile(r"\bMJD:\s*(\d+(?:\.\d+)?)")
_UNDERLINE = re.compile(r"\s*-{3,}\s*")


@dataclass(frozen=True, slots=True)
class SummarySection:
    """A report heading and its original body lines."""

    heading: str
    source_lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SummaryTable:
    """A numbered report table with optional GPS week, day and decimal MJD."""

    identifier: str
    title: str
    gps_week: int | None
    gps_day: int | None
    mjd: Decimal | None
    source_lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProductSummary:
    """IGS orbit combination report with version, week, sections and indexed tables."""

    version: str | None
    header: tuple[str, ...]
    gps_week: int | None
    sections: tuple[SummarySection, ...]
    tables: tuple[SummaryTable, ...]
    source_lines: tuple[str, ...]


class SumReader(TextReader):
    """Parse report structure and the dated table indices of IGS final orbit SUM.

    Numeric table contents are preserved verbatim; independent clock and SINEX
    combinations may use different reports and are not claimed here.
    """

    @classmethod
    def parse(cls, stream: TextIO, **options) -> ProductSummary:
        """Read an IGS final orbit-combination report without changing its numeric table contents."""
        lines = tuple(line.rstrip("\r\n") for line in stream)
        prefix = "\n".join(lines[:40])
        if not (
            re.search(r"\b(?:IGS|INTERNATIONAL GNSS SERVICE)\b", prefix, re.IGNORECASE)
            and re.search(r"\b(?:SUMMARY|COMBINATION|COMBINED)\b", prefix, re.IGNORECASE)
        ):
            raise ParseError("expected an IGS product combination summary heading")
        starts = [
            (i, line.strip().removesuffix(":"))
            for i, line in enumerate(lines)
            if line.strip()
            and not _UNDERLINE.fullmatch(line)
            and (
                (i + 1 < len(lines) and _UNDERLINE.fullmatch(lines[i + 1]))
                or _HEADING.fullmatch(line)
            )
        ]
        sections = tuple(
            SummarySection(
                heading, lines[i + 1 : starts[j + 1][0] if j + 1 < len(starts) else len(lines)]
            )
            for j, (i, heading) in enumerate(starts)
        )
        version = _SUM_VERSION.search(prefix)
        week = _REPORT_WEEK.search(prefix)
        table_starts = [(i, m) for i, line in enumerate(lines) if (m := _TABLE.match(line))]
        tables = []
        for j, (i, m) in enumerate(table_starts):
            identifier, title = m.groups()
            table_week = _TABLE_WEEK.search(title)
            day = _TABLE_DAY.search(title)
            mjd = _TABLE_MJD.search(title)
            tables.append(
                SummaryTable(
                    identifier,
                    title,
                    int(table_week[1]) if table_week else None,
                    int(day[1]) if day else None,
                    Decimal(mjd[1]) if mjd else None,
                    lines[
                        i + 1 : table_starts[j + 1][0] if j + 1 < len(table_starts) else len(lines)
                    ],
                )
            )
        return ProductSummary(
            version[1] if version else None,
            lines[: starts[0][0]] if starts else lines[:40],
            int(week[1]) if week else None,
            sections,
            tuple(tables),
            lines,
        )
