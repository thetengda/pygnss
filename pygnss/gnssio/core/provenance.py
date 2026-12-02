"""Shared provenance text for scientific writers."""

from importlib.metadata import PackageNotFoundError, version


def writer_software() -> str:
    """Return the installed pygnss version, or just its name in a source-only checkout."""
    try:
        return f"pygnss {version('pygnss')}"
    except PackageNotFoundError:
        return "pygnss"
