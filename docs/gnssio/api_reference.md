# API reference

- `read(source, *, format=None, member=None, **options)`: parse a path or open stream.
  `member` selects a named ZIP entry; optional reader-specific arguments are forwarded.
- `iter_records(source, *, format=None, member=None, **options)`: yield the format's native
  record type. A caller stopping early can explicitly close the generator to release resources.
- `inspect(source, *, format=None, member=None)`: return `FileInfo` without scanning the whole
  body. Header-derived bounds use the file's label scale. `None` means not declared/available.
- `validate(source, *, format=None, member=None, **options)`: return a `ValidationReport`
  with categorized errors and warnings.
- `write(data, destination, *, format=None, **options)`: use the registered writer for the
  given format or recognized destination suffix. Only SP3 is currently registered.
- `supported_formats()`: canonical registered keys, not a specification coverage certification.
- `parse_product_filename(name)`: parse nominal IGS filename fields, not file contents.

Explicit reader classes accept `Reader.read(source)` or `Reader.parse(open_stream)`.
The latter assumes compression has already been handled. Prefer inspecting the class and its
record types with `help()` for exact options and units. If reusing an open input after inspection,
rewind it first; neither operation promises to restore a stream's current position.
