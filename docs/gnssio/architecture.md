# Architecture

The repository was initialized in place because the supplied project directory was empty.
The wheel exposes `pygnss.gnssio`; it has no runtime dependencies for core ASCII formats.

1. `core.compression` opens paths or borrows user streams, recognizing compression by magic.
2. `core.detection` checks internal signatures before using the filename.
3. `core.registry` maps a format identifier to a lazily loaded reader and, if applicable, writer.
4. A reader parses a decoded text stream or a byte stream into immutable record objects.
   Models retain source fields and units. Format-specific record types live beside parsers;
   calendar epochs and physical unit conversion are independent of parsers.
5. `inspect` avoids materializing the body. `validate` reports detected errors from the
   implemented grammar. `iter_records` exposes bounded-memory parsers where available.

Add support by defining a typed format result, implementing `TextReader.parse` or
`BinaryReader.parse`, adding the registry key and an unambiguous signature or filename fallback,
and adding scientific-value and negative tests. A future writer is an independent implementation
that must pass scientific round-trip tests. Unknown blocks remain accessible where noted in the
coverage matrix; raw retention is distinct from decoding.
