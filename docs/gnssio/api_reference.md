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
  given format or recognized destination suffix. See [format coverage](supported_formats.md).
- `supported_formats()`: canonical registered keys, not a specification coverage certification.
- `parse_product_filename(name)`: parse nominal IGS filename fields, not file contents.

Explicit reader classes accept `Reader.read(source)` or `Reader.parse(open_stream)`.
The latter assumes compression has already been handled. Prefer inspecting the class and its
record types with `help()` for exact options and units. If reusing an open input after inspection,
rewind it first; neither operation promises to restore a stream's current position.

## Write RINEX OBS

~~~python
from pygnss import gnssio

obs = gnssio.read("station.rnx.gz")
gnssio.write(obs, "station-copy.rnx.gz")
~~~

The writer accepts parsed **RINEX OBS 2.00, 2.01, 2.10–2.12, 3.00–3.05, and 4.00–4.02**
models. It keeps the source version and header,
unknown header records, event records, epoch and satellite order, observation values,
LLI, SSI, and receiver clock offsets. Flag 3/4 event updates control the layout
for subsequent records. Numeric edits must fit the native fields exactly;
they are not silently rounded. RINEX 2 uses two-digit years (1980–2079), wrapped
satellite and measurement rows, and nanosecond receiver clock offsets. RINEX 4.02
supports picosecond epochs via the optional five-digit extension, independent of the
caller's Decimal precision. Malformed extensions are rejected. Whitespace is
regenerated; the write is not a byte-for-byte copy. The writer does not update source header summaries
such as declared time bounds or observation totals after edits.

Paths support plain ASCII or gzip and are replaced only after successful serialization.
For an unnamed open text stream, specify `format="rinex"`; the stream stays open and
can contain partial output on error. A model read from CRINEX can also be written, but
the writer outputs ordinary RINEX. Use `compress_crinex()` separately if needed.
There is no cross-version conversion or header synthesis.

## Write RINEX NAV and MET

~~~python
from pygnss import gnssio

nav = gnssio.read("broadcast.rnx.gz")
gnssio.write(nav, "broadcast-copy.nav.gz")

met = gnssio.read("station.met")
gnssio.write(met, "station-copy.met")
~~~

Both writers accept a parsed model and keep its source version and header. Paths
support plain ASCII and gzip with atomic replacement; for an unnamed text stream,
specify `format="rinex"`. The writer adds a provenance comment once. It neither
converts between versions nor builds a new header.

NAV generates EPH, STO, EOP and ION records from the typed epoch, message
identifiers and native data fields. Numbers must fit the 19-character scientific
fields exactly. Original data rows are not required for these messages. Unknown
RINEX 4 message bodies remain opaque and can be written through unchanged.

MET writes GPS time at whole-second resolution, preserving the order of declared
weather codes and the distinction between blanks and numeric zero. Edited values
must fit F7.1 exactly. Legacy versions through 3.01 use two-digit years
(1980–2079); later versions use four-digit years. Source sensor metadata is kept.

## Write CLK

```python
from pygnss import gnssio

clocks = gnssio.read("original.clk.gz")
gnssio.write(clocks, "rewritten.clk.gz")
```

A parsed CLK 2.00, 3.00, 3.02 or 3.04 product can be written as ASCII, gzip, or to an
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
P/V and supported EP/EV records are generated from typed fields. Values and
epochs that cannot fit their file precision exactly are rejected, not rounded.
For a path, the writer replaces the destination only after successful serialization;
a validation or encoding failure leaves any existing destination intact. Unsupported
archive suffixes such as `.sp3.zip` are rejected. A caller-owned stream remains open
and can contain partial output if serialization fails.

## Write Bias-SINEX

~~~python
from pygnss import gnssio

biases = gnssio.read("original.BIA.gz")
gnssio.write(biases, "rewritten.BIA.gz")
~~~

Bias-SINEX 1.00 generates solution rows from typed identifiers, validity epochs,
native bias values, standard deviations and slopes. Opaque extensions, blocks and
legacy comment bytes can be retained. With a source file, its row identities, units
and validity must not change. Numerical fields must fit exactly. Edited rows and
rows without source text must supply a standard deviation and cannot supply a
slope standard deviation without a slope. The typed description must agree with
the emitted description block, even without source text.
Unedited legacy blank uncertainties remain blank. WUM's end-of-day GPS spelling
is normalized to the next day's midnight without changing the epoch. Output uses LF.

Plain and gzip paths are replaced only after successful serialization. For a caller-owned
text stream, specify `format="bia"` when unnamed. The stream must support any preserved
legacy characters (for byte-preserving output to a UTF-8 wrapper, use
`errors="surrogateescape"`).

## Write other precise products

```python
from pygnss import gnssio

gnssio.write(gnssio.read("original.erp.gz"), "copy.erp")
gnssio.write(gnssio.read("original.inx.gz"), "copy.inx.gz")
gnssio.write(gnssio.read("original.obx.gz"), "copy.obx.gz")
```

- **ERP v2:** numerical edits use native-unit `Decimal` values. Column order and
  UT1 reference come from the source header. Only trailing optional fields may
  be omitted; MJD must match the first column, increase strictly and be exact to
  0.01 day. Receiver and satellite counts must be nonnegative integers.
  Whitespace between values and inter-record comments are not retained.
- **IONEX 1.0:** edits use native integer grid cells in complete TEC/RMS/HEIGHT
  maps. Preserve the source header and grid; missing cells remain 9999. Header
  standard satellite and station DCBs are also generated from typed ns fields. Extra body records
  remain within their map or at the end of the body, not at their original line.
- **ANTEX:** generate typed calibration identities, validity, offsets and grids.
- **SINEX:** generate modeled site, solution, matrix and satellite records. Unmodeled
  blocks stay opaque. Use `format="satellite-sinex"` to enforce that profile.
- **SINEX_TRO:** generate modeled zenith and slant solution rows; keep their declared
  units. Unmodeled blocks, including ancillary site/covariance data, stay opaque.
  Use `format="sinex-tro"` when the filename ends in `.SNX`.
- **ORBEX:** generate epoch, attitude, orbit and clock records from precise typed
  fields. Declared epoch bounds and any numeric epoch interval must match the data;
  use an `IRREGULAR` declaration for nonuniform intervals.

The writers do not synthesize headers or convert versions. Plain/gzip paths are
replaced only on success. An unnamed text stream requires an explicit format,
remains open, and can hold partial output after an error.

## Writer provenance

RINEX and CLK outputs add a `COMMENT` before `END OF HEADER`; SP3-d outputs add an
`/*` record before the first epoch. The comment identifies pygnss and includes
its version when available and when it fits. Bias-SINEX adds an asterisk comment
after the original version line. SP3-a/c keep their four comment
slots: a spare slot is preferred, otherwise the signature is appended within
an existing row if it fits. If even the short name cannot fit, the header is
left unchanged. Original producer and analysis-centre fields are never
replaced. Rewriting with the same writer stamp does not add duplicates.
