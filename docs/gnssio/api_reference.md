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
the original header entries, record order and time system; it does not generate a
header, change revisions, or convert time systems. Number fields are regenerated,
not copied as bytes. Edits must fit exactly, and optional quantities must form a
contiguous prefix after the bias. The writer uses revision-specific fixed columns,
including the wider value spacing and continuation indentation of CLK 3.04.
For a path, validation failures leave any
existing destination intact. For a caller-owned stream, a failure can leave
partially written output; the stream remains open.

## Write SP3

SP3-a/c/d can be written as plain ASCII, gzip, or to an open text stream.
For a path, the writer replaces the destination only after successful serialization;
a validation or encoding failure leaves any existing destination intact. Unsupported
archive suffixes such as `.sp3.zip` are rejected. A caller-owned stream remains open
and can contain partial output if serialization fails.

## Writer provenance

CLK outputs add a `COMMENT` before `END OF HEADER`; SP3-d outputs add an
`/*` record before the first epoch. The comment identifies pygnss and includes
its version when available and when it fits. SP3-a/c keep their four comment
slots: a spare slot is preferred, otherwise the signature is appended within
an existing row if it fits. If even the short name cannot fit, the header is
left unchanged. Original producer and analysis-centre fields are never
replaced. Rewriting with the same writer stamp does not add duplicates.
