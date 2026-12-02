"""Structured serializers for the modeled SINEX solution and metadata blocks."""

from decimal import Decimal
from typing import TYPE_CHECKING

from ...core.exceptions import ParseError
from .write_blocks import decimal_field, epoch_text, token, write_blocks

if TYPE_CHECKING:
    from . import Sinex


def _join(*fields):
    return " " + " ".join(fields)


def _angle(value):
    if value is None:
        return " " * 11
    total_tenths = round(abs(value) * 36000)
    # Convert from the rounded total to avoid 59.999... at minute boundaries.
    degree, rest = divmod(total_tenths, 36000)
    minute, tenth = divmod(rest, 600)
    degrees = ("-" if value.is_signed() else "") + str(degree)
    return f"{token(degrees, 3, right=True)} {minute:2d} {tenth / 10:4.1f}"


def _site(row):
    return _join(
        token(row.code, 4),
        token(row.point, 2),
        token(row.domes, 9),
        token(row.technique, 1),
        token(row.description, 22),
        _angle(row.longitude_degrees),
        _angle(row.latitude_degrees),
        decimal_field(row.height_m, 7),
    )


def _estimate(row):
    return _join(
        token(str(row.index), 5, right=True),
        token(row.parameter, 6),
        token(row.site, 4),
        token(row.point, 2),
        token(row.solution, 4, right=True),
        token(epoch_text(row.epoch), 12),
        token(row.unit, 4),
        token(row.constraint, 1),
        decimal_field(row.value, 21, scientific=True),
        decimal_field(row.standard_deviation, 11, scientific=True),
    )


def _epoch_row(row):
    return _join(
        token(row.site, 4),
        token(row.point, 2),
        token(row.solution, 4, right=True),
        token(row.technique, 1),
        *(token(epoch_text(e), 12) for e in (row.start, row.end, row.mean)),
    )


def _equipment(row):
    prefix = _join(
        token(row.site, 4),
        token(row.point, 2),
        token(row.solution, 4, right=True),
        token(row.technique, 1),
        token(epoch_text(row.start), 12),
        token(epoch_text(row.end), 12),
    )
    if row.kind == "SITE/ECCENTRICITY":
        if row.eccentricity_m is None or len(row.eccentricity_m) != 3:
            raise ParseError("SINEX eccentricity requires three components")
        return prefix + _join(
            token(row.designation, 3), *(decimal_field(v, 8) for v in row.eccentricity_m)
        )
    result = prefix + _join(token(row.designation, 20), token(row.serial, 5))
    if row.kind == "SITE/RECEIVER":
        result += _join(token(row.firmware, 11))
    return result


def _component(value):
    return (
        decimal_field(value, 19).strip() if isinstance(value, Decimal) else token(value, 19).strip()
    )


def _satellite(row):
    prefix = _join(token(row.svn, 4))
    values = row.values
    if row.kind == "IDENTIFIER":
        cospar, norad, name = values
        return prefix + _join(
            token(cospar, 9),
            token(str(norad) if norad is not None else "", 6, right=True),
            token(name, 15),
            row.comment,
        )
    if row.kind == "ECCENTRICITY":
        model, flag, *xyz = values
        return prefix + _join(token(model, 20), flag, *map(_component, xyz), row.comment)
    return prefix + _join(
        token(epoch_text(row.start, long_year=True), 14),
        token(epoch_text(row.end, long_year=True), 14),
        *map(_component, values),
        row.comment,
    )


def _matrix(row):
    if not 1 <= len(row.values) <= 3 or row.row < 1 or row.column < 1:
        raise ParseError("SINEX matrix row requires positive coordinates and 1–3 coefficients")
    return _join(
        token(str(row.row), 5, right=True),
        token(str(row.column), 5, right=True),
        *(decimal_field(value, 21, scientific=True) for value in row.values),
    )


def serialize_sinex(data: "Sinex", destination, reader):
    """Write known site, solution and satellite blocks; validate against the typed model."""
    grouped = {
        "SITE/ID": (data.sites, _site),
        "SOLUTION/ESTIMATE": (data.estimates, _estimate),
        "SOLUTION/APRIORI": (data.apriori, _estimate),
        "SOLUTION/EPOCHS": (data.epochs, _epoch_row),
        "SOLUTION/STATISTICS": (
            data.statistics,
            lambda row: _join(token(row[0], 30), decimal_field(row[1], 21, scientific=True)),
        ),
    }
    for kind in ("SITE/RECEIVER", "SITE/ANTENNA", "SITE/ECCENTRICITY"):
        grouped[kind] = (tuple(r for r in data.equipment if r.kind == kind), _equipment)
    for kind in (
        "IDENTIFIER",
        "PLANE",
        "PRN",
        "FREQUENCY_CHANNEL",
        "MASS",
        "COM",
        "ECCENTRICITY",
        "TX_POWER",
    ):
        grouped[f"SATELLITE/{kind}"] = (
            tuple(r for r in data.satellites if r.kind == kind),
            _satellite,
        )
    replacements = {}
    seen = set()
    matrices = iter(data.matrices)
    for index, block in enumerate(data.blocks):
        if block.name in grouped:
            if block.name in seen:
                raise ParseError(f"SINEX export requires a single {block.name} block")
            items, serialize = grouped[block.name]
            replacements[index] = [serialize(row) for row in items]
        elif block.name in {
            "SOLUTION/MATRIX_ESTIMATE",
            "SOLUTION/MATRIX_APRIORI",
            "SOLUTION/NORMAL_EQUATION_MATRIX",
        }:
            matrix = next(matrices, None)
            if (
                matrix is None
                or matrix.block != block.name
                or (matrix.triangle, matrix.representation)
                != (block.arguments[0], block.arguments[1] if len(block.arguments) > 1 else "")
            ):
                raise ParseError("SINEX matrix does not match its declared block")
            replacements[index] = [_matrix(row) for row in matrix.rows]
        seen.add(block.name)
    if any(items for name, (items, _) in grouped.items() if name not in seen) or next(
        matrices, None
    ):
        raise ParseError("SINEX structured records are missing their corresponding block")

    def verify(restored):
        for field in (
            "version",
            "header",
            "sites",
            "estimates",
            "apriori",
            "epochs",
            "equipment",
            "matrices",
            "statistics",
            "satellites",
        ):
            if getattr(restored, field) != getattr(data, field):
                raise ParseError(f"SINEX serialized {field} disagrees with its structured records")

    write_blocks(data, destination, "SNX", reader, replacements, verify)
