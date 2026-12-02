"""Source-preserving writer for ANTEX 1.4/2.0 calibration products."""

from pathlib import Path
from typing import TextIO

from ...core.exceptions import ParseError
from ..preserved import write_preserved
from .reader import AntexData, AntexReader


class AntexWriter:
    """Export parsed ANTEX without changing calibration text."""

    @staticmethod
    def write(data: AntexData, destination: str | Path | TextIO) -> None:
        """Write the original calibration and add a header COMMENT."""
        if not isinstance(data, AntexData):
            raise ParseError("ANTEX writer requires parsed AntexData")
        end = next(
            (i for i, line in enumerate(data.source_lines)
             if line[60:].strip() == "END OF HEADER"),
            0,
        )
        write_preserved(
            data, destination, AntexData, AntexReader,
            comment="{stamp:60}COMMENT", index=end,
        )
