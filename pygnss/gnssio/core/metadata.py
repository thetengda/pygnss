"""Uniform inspection and validation reports."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class FileInfo:
    """File format, header-derived metadata, and any declared time interval."""

    format: str
    version: str | None
    compression: tuple[str, ...]
    time_range: tuple[Any, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A stable diagnostic category and a human-readable message."""

    category: str
    message: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """Parse and consistency findings, kept separate from specification coverage."""

    format: str | None
    errors: tuple[Diagnostic, ...] = ()
    warnings: tuple[Diagnostic, ...] = ()

    @property
    def is_valid(self) -> bool:
        """Return True if no errors were detected; warnings are nonfatal."""
        return not self.errors
