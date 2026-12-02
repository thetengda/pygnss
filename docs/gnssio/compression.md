# Compression

The byte signature identifies gzip, bzip2, ZIP, or UNIX compress. Plain text is accepted; a
misleading filename does not select decompression. gzip/bzip2 are streamed. Select a member
with `read("archive.zip", member="station.rnx.gz")`; otherwise a ZIP must have exactly one
non-directory entry. Entries are opened as streams, not extracted into the filesystem.
Non-seekable ZIP sources are spooled. There is a two-layer limit for outer compression.
UNIX .Z uses optional `unlzw3` and buffers the result (compressed input limited to 128 MiB).
Hatanaka decoding/encoding uses `pygnss[hatanaka]` and is currently whole-file. It is separate
from outer gzip or ZIP compression. Inspecting a Compact RINEX header does not require the
Hatanaka codec. Supported output compression is writer-specific.
