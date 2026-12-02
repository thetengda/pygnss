"""IETF/IANA leap-seconds.list input."""

from ..core.base import TextReader
from ..models.time import LeapSecondTable


class LeapSecondsReader(TextReader):
    """Read effective UTC dates and signed integral TAI-minus-UTC offsets."""

    @classmethod
    def parse(cls, stream, **options):
        """Validate and parse the supplied opened text stream."""
        return LeapSecondTable.read(stream)
