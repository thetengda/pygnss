"""Read generic JSON/YAML product metadata, not GNSS observation data."""

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, TextIO

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError


@dataclass(frozen=True, slots=True)
class StructuredMetadata:
    """Product metadata document with its source format and parsed mapping or sequence."""

    format: str
    data: Any
    version: str | None = None
    header: tuple[str, ...] = ()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ParseError(f"duplicate metadata key: {key!r}")
        result[key] = value
    return result


def _bad_number(constant):
    raise ParseError(f"non-JSON numeric constant: {constant}")


class JsonMetadataReader(TextReader):
    """Read JSON without dropping precision or silently overriding duplicate keys."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> StructuredMetadata:
        """Parse JSON metadata with exact decimal values and reject duplicate keys."""
        try:
            data = json.loads(
                stream.read().lstrip("\ufeff"),
                parse_float=Decimal,
                parse_constant=_bad_number,
                object_pairs_hook=_unique_pairs,
            )
        except json.JSONDecodeError as exc:
            raise ParseError(f"invalid JSON metadata: {exc}") from exc
        return StructuredMetadata("json", data)


class YamlMetadataReader(TextReader):
    """Safely read a single YAML document; duplicate keys are rejected."""

    @classmethod
    def parse(cls, stream: TextIO, **options) -> StructuredMetadata:
        """Parse YAML metadata via PyYAML SafeLoader and reject duplicate keys."""
        try:
            import yaml
        except ImportError as exc:
            raise UnsupportedFormatError(
                "YAML reading requires the optional PyYAML dependency"
            ) from exc

        class UniqueSafeLoader(yaml.SafeLoader):
            def construct_mapping(self, node, deep=False):
                self.flatten_mapping(node)
                try:
                    return _unique_pairs(self.construct_pairs(node, deep=deep))
                except TypeError as exc:
                    raise ParseError("non-hashable YAML mapping key") from exc

        try:
            data = yaml.load(stream, Loader=UniqueSafeLoader)
        except yaml.YAMLError as exc:
            raise ParseError(f"invalid YAML metadata: {exc}") from exc
        return StructuredMetadata("yaml", data)
