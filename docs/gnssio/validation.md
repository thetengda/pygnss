# Validation

`validate()` parses and reports only what the selected reader checks. Categories include
format/version, compression, syntax, structure, consistency, and I/O. For example, malformed
clock numerics, an SP3 declared epoch-count mismatch, and an RTCM CRC error are different
checks. The current API reports the first fatal parser error; it does not promise exhaustive
diagnostics on damaged files. A valid result does not certify fields retained as raw,
unsupported variants, time-datum consistency across products, or positioning suitability.
For detailed behavior inspect the reader's docstring and the [coverage matrix](supported_formats.md).
