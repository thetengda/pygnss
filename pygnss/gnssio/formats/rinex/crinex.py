"""Optional Hatanaka codec; used only with explicit Compact RINEX input."""

from ...core.exceptions import ParseError, UnsupportedFormatError


def _codec():
    try:
        import hatanaka

        return hatanaka
    except ImportError as exc:
        raise UnsupportedFormatError(
            "Compact RINEX requires the optional hatanaka dependency"
        ) from exc


def decompress_crinex(data: bytes) -> bytes:
    """Expand a CRINEX payload to RINEX OBS, without changing time or units."""
    codec = _codec()
    try:
        return codec.crx2rnx(data)
    except (ValueError, OSError, codec.HatanakaException) as exc:
        raise ParseError(f"Compact RINEX: {exc}") from exc


def compress_crinex(data: bytes) -> bytes:
    """Encode plain RINEX OBS to CRINEX, with no outer compression.

    RNXCMP 4.1.0 does not encode the RINEX 4.02 picosecond suffix. Such input
    is rejected by the codec rather than writing rounded observation epochs.
    """
    codec = _codec()
    try:
        return codec.rnx2crx(data)
    except (ValueError, OSError, codec.HatanakaException) as exc:
        raise ParseError(f"Compact RINEX: {exc}") from exc
