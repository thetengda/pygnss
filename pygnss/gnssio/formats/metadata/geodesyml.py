"""Read station metadata from GeodesyML XML without retrieving external resources."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO
from xml.etree import ElementTree as ET

from ...core.base import TextReader
from ...core.exceptions import ParseError, UnsupportedFormatError

_XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
_GML_NAMESPACES = {"http://www.opengis.net/gml", "http://www.opengis.net/gml/3.2"}
_ICSM_NAMESPACE = re.compile(r"urn:xml-gov-au:icsm:egeodesy:\d+\.\d+$", re.IGNORECASE)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _namespace(tag: str) -> str:
    return tag[1 : tag.index("}")] if tag.startswith("{") else ""


def _elements(element: ET.Element, *names: str) -> tuple[ET.Element, ...]:
    wanted = {name.casefold() for name in names}
    return tuple(child for child in element.iter() if _local(child.tag).casefold() in wanted)


@dataclass(slots=True)
class GeodesyML:
    """Parsed GeodesyML tree and equipment elements, with schema validation status."""

    version: str | None
    header: dict[str, str]
    root: ET.Element
    site_logs: tuple[ET.Element, ...]
    receivers: tuple[ET.Element, ...]
    antennas: tuple[ET.Element, ...]
    schema_validated: bool


class GeodesyMLReader(TextReader):
    """Read GeodesyML XML and optionally validate against an explicit local XSD."""

    @classmethod
    def parse(cls, stream: TextIO, *, schema: str | Path | None = None, **options) -> GeodesyML:
        """Parse GeodesyML and optionally validate it with the supplied local XSD."""
        value = stream.read()
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", value, re.IGNORECASE):
            raise ParseError("DTD and entity declarations are not supported in GeodesyML")
        try:
            root = ET.fromstring(value)
        except ET.ParseError as exc:
            raise ParseError(f"invalid GeodesyML XML: {exc}") from exc
        namespaces = {
            ns for e in root.iter() if (ns := _namespace(e.tag)) and ns not in _GML_NAMESPACES
        }
        geo_ns = sorted(
            ns for ns in namespaces if "geodesyml" in ns.lower() or _ICSM_NAMESPACE.fullmatch(ns)
        )
        if not geo_ns:
            raise ParseError("XML document does not declare a GeodesyML element namespace")
        if schema is not None:
            cls._validate_schema(value, Path(schema))
        versions = {
            match[1] for ns in geo_ns if (match := re.search(r"(?:^|[/:])(\d+\.\d+)/?$", ns))
        }
        version = next(iter(versions)) if len(versions) == 1 else None
        header = dict(root.attrib)
        header["namespaces"] = " ".join(geo_ns)
        if schema_hint := root.get(_XSI + "schemaLocation"):
            header["source_schema_location"] = schema_hint
        return GeodesyML(
            version,
            header,
            root,
            _elements(root, "siteLog"),
            _elements(root, "gnssReceiver"),
            _elements(root, "gnssAntenna"),
            schema is not None,
        )

    @staticmethod
    def _validate_schema(value: str, path: Path) -> None:
        try:
            from lxml import etree
        except ImportError as exc:
            raise UnsupportedFormatError("GeodesyML XSD validation requires lxml") from exc
        try:
            parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
            schema = etree.XMLSchema(etree.parse(str(path), parser))
            # TextIO has already decoded the source. Remove the original XML encoding declaration.
            value = re.sub(r"^\ufeff?<\?xml[^?]*\?>", "", value, count=1)
            schema.assertValid(etree.fromstring(value.encode("utf-8"), parser))
        except (etree.LxmlError, OSError) as exc:
            raise ParseError(f"GeodesyML XSD validation failed: {exc}") from exc
