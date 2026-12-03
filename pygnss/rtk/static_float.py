"""Forward GPS L1 static float estimation."""

from ._float_filter import FloatSolution, PhaseLink, _FloatFilter

__all__ = ["FloatSolution", "PhaseLink", "StaticFloat"]


class StaticFloat(_FloatFilter):
    """Estimate a fixed ECEF XYZ and real-valued DD phase biases in meters.

    Prediction keeps both XYZ and surviving ambiguity states unchanged:
    x^- = x, P^- = P. Arc IDs are independent of state values.
    """
