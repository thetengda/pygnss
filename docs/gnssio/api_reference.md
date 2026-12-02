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
  given format or recognized destination suffix. SP3 and CLK are registered.
- `supported_formats()`: canonical registered keys, not a specification coverage certification.
- `parse_product_filename(name)`: parse nominal IGS filename fields, not file contents.

Explicit reader classes accept `Reader.read(source)` or `Reader.parse(open_stream)`.
The latter assumes compression has already been handled. Prefer inspecting the class and its
record types with `help()` for exact options and units. If reusing an open input after inspection,
rewind it first; neither operation promises to restore a stream's current position.

## Write CLK

```python
from pygnss import gnssio

clocks = gnssio.read("original.clk.gz")
gnssio.write(clocks, "rewritten.clk.gz")
```

A parsed CLK 3.00, 3.02 or 3.04 product can be written as ASCII, gzip, or to an
open text stream (supply `format="clk"` for an unnamed stream). The writer keeps
the original header, record order and time system; it does not generate a
header, change revisions, or convert time systems. Number fields are regenerated,
not copied as bytes. Edits must fit exactly, and optional quantities must form a
contiguous prefix after the bias. For a path, validation failures leave any
existing destination intact. For a caller-owned stream, a failure can leave
partially written output; the stream remains open.
