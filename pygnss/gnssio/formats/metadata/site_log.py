"""Read the IGS ASCII site log, keeping fields and multiline values."""

import re
from dataclasses import dataclass
from typing import TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError

_SECTION = re.compile(r"^\s*(\d+(?:\.(?:\d+|[xXnN]))*)\.?\s+([^\s].*)$")
_FIELD = re.compile(r"^(\s*)([^:]+?)\s*:\s*(.*)$")
_CONTINUATION = re.compile(r"^\s*:\s?(.*)$")
_IDENTIFIER = re.compile(
    r"\b([A-Za-z0-9]{9}|[A-Za-z0-9]{4})\s+Site Information Form\b", re.IGNORECASE
)
_VERSION = re.compile(r"sitelog_instr_v(\d+\.\d+)\.txt", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SiteLogField:
    """Single site-log label and its verbatim logical value, including continuation lines."""

    label: str
    value: str

    @property
    def is_blank(self) -> bool:
        """Return whether the field contains no non-whitespace characters."""
        return not self.value.strip()


@dataclass(frozen=True, slots=True)
class SiteLogSection:
    """Numbered section containing labeled fields and otherwise unclassified source lines."""

    number: str
    title: str
    fields: tuple[SiteLogField, ...]
    other_lines: tuple[str, ...]

    def get(self, label: str) -> str | None:
        """Return the first case-insensitive match, preserving blank values."""
        return next((f.value for f in self.fields if f.label.casefold() == label.casefold()), None)


@dataclass(frozen=True, slots=True)
class SiteLog:
    """IGS station site log, with optional template version and chronological equipment entries."""

    version: str | None
    header: tuple[str, ...]
    station_id: str | None
    sections: tuple[SiteLogSection, ...]

    @property
    def receivers(self) -> tuple[SiteLogSection, ...]:
        """Return numbered receiver entries, excluding template placeholders."""
        return tuple(s for s in self.sections if re.fullmatch(r"3\.\d+", s.number))

    @property
    def antennas(self) -> tuple[SiteLogSection, ...]:
        """Return numbered antenna entries, excluding template placeholders."""
        return tuple(s for s in self.sections if re.fullmatch(r"4\.\d+", s.number))


class SiteLogReader(TextReader):
    """Read v2-style site logs (no external equipment-catalog validation)."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> SiteLog:
        """Read the ASCII site log while retaining unknown fields and original units."""
        header: list[str] = []
        sections: list[SiteLogSection] = []
        number: str | None = None
        title = ""
        fields: list[SiteLogField] = []
        other: list[str] = []
        field_at: int | None = None

        def finish() -> None:
            if number is not None:
                sections.append(SiteLogSection(number, title, tuple(fields), tuple(other)))

        for raw in stream:
            line = raw.rstrip("\r\n")
            # Headings in the IGS template are left aligned. Date-like strings
            # in indented free text do not open a new section.
            match = _SECTION.fullmatch(line) if line and not line[0].isspace() else None
            if match:
                finish()
                number, title = match.groups()
                fields = []
                other = []
                field_at = None
                if section_field := _FIELD.fullmatch(title):
                    _, label, value = section_field.groups()
                    title = label.strip()
                    fields.append(SiteLogField(title, value.strip()))
                    field_at = 0
            elif number is None:
                header.append(line)
            elif (cont := _CONTINUATION.fullmatch(line)) and field_at is not None:
                field = fields[field_at]
                fields[field_at] = SiteLogField(field.label, field.value + "\n" + cont[1])
            elif (item := _FIELD.fullmatch(line)) and item[1]:
                _, label, value = item.groups()
                fields.append(SiteLogField(label.strip(), value.strip()))
                field_at = len(fields) - 1
            else:
                other.append(line)
                if line.strip():
                    field_at = None
        finish()
        header_text = "\n".join(header)
        identifier = _IDENTIFIER.search(header_text)
        if not identifier or not any(s.number == "1" for s in sections):
            raise ParseError("expected IGS site information form and section 1")
        version = _VERSION.search(header_text)
        return SiteLog(
            version[1] if version else None, tuple(header), identifier[1].upper(), tuple(sections)
        )
