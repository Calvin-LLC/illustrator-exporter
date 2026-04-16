"""Deep semantic equality for AIDocument instances.

Used by round-trip tests. The original helper only checked layer + child
counts, which meant writer bugs that silently dropped colors, coordinates,
or stroke data went undetected. This comparator walks the full tree and
asserts every round-trip-relevant field matches.

Float comparisons use a tolerance of 1e-6, which is tight enough to catch
real drift but loose enough to accept benign formatting round-trips
(e.g. ``0.80`` → ``0.8``).
"""

from __future__ import annotations

import math
from typing import Any

from ai_exporter.model.colors import (
    AIColor,
    CMYKColor,
    GradientColor,
    GradientStop,
    GrayColor,
    RGBColor,
    SpotColor,
)
from ai_exporter.model.document import AIDocument, AILayer
from ai_exporter.model.geometry import Matrix, PathSegment, Point
from ai_exporter.model.objects import (
    AICompoundPath,
    AIGroup,
    AIImage,
    AIObject,
    AIPath,
    AIText,
)


FLOAT_TOL = 1e-6


class DocMismatch(AssertionError):
    """Raised when two documents differ. Message includes tree path."""


def _fail(path: str, detail: str) -> None:
    raise DocMismatch(f"{path}: {detail}")


def _eq_float(a: float, b: float, tol: float = FLOAT_TOL) -> bool:
    if a == b:
        return True
    if math.isnan(a) and math.isnan(b):
        return True
    return abs(a - b) <= tol


def _cmp_point(a: Point, b: Point, path: str) -> None:
    if not _eq_float(a.x, b.x):
        _fail(path, f"point x: {a.x!r} vs {b.x!r}")
    if not _eq_float(a.y, b.y):
        _fail(path, f"point y: {a.y!r} vs {b.y!r}")


def _cmp_matrix(a: Matrix, b: Matrix, path: str) -> None:
    for field in ("a", "b", "c", "d", "e", "f"):
        va, vb = getattr(a, field), getattr(b, field)
        if not _eq_float(va, vb):
            _fail(path, f"matrix.{field}: {va!r} vs {vb!r}")


def _cmp_color(a: AIColor | None, b: AIColor | None, path: str) -> None:
    if a is None and b is None:
        return
    if a is None or b is None:
        _fail(path, f"color presence: {a!r} vs {b!r}")
    if type(a) is not type(b):
        _fail(path, f"color type: {type(a).__name__} vs {type(b).__name__}")

    if isinstance(a, CMYKColor):
        for field in ("cyan", "magenta", "yellow", "black"):
            va, vb = getattr(a, field), getattr(b, field)
            if not _eq_float(va, vb):
                _fail(path, f"CMYK.{field}: {va!r} vs {vb!r}")
    elif isinstance(a, RGBColor):
        for field in ("red", "green", "blue"):
            va, vb = getattr(a, field), getattr(b, field)
            if not _eq_float(va, vb):
                _fail(path, f"RGB.{field}: {va!r} vs {vb!r}")
    elif isinstance(a, GrayColor):
        if not _eq_float(a.gray, b.gray):
            _fail(path, f"Gray.gray: {a.gray!r} vs {b.gray!r}")
    elif isinstance(a, SpotColor):
        if a.name != b.name:
            _fail(path, f"Spot.name: {a.name!r} vs {b.name!r}")
        for field in ("cyan", "magenta", "yellow", "black", "tint"):
            va, vb = getattr(a, field), getattr(b, field)
            if not _eq_float(va, vb):
                _fail(path, f"Spot.{field}: {va!r} vs {vb!r}")
    elif isinstance(a, GradientColor):
        if a.name != b.name:
            _fail(path, f"Gradient.name: {a.name!r} vs {b.name!r}")
        if a.gradient_type != b.gradient_type:
            _fail(
                path,
                f"Gradient.gradient_type: {a.gradient_type} vs {b.gradient_type}",
            )
        if len(a.stops) != len(b.stops):
            _fail(
                path,
                f"Gradient.stops count: {len(a.stops)} vs {len(b.stops)}",
            )
        for i, (sa, sb) in enumerate(zip(a.stops, b.stops)):
            _cmp_gradient_stop(sa, sb, f"{path}.stops[{i}]")
        _cmp_matrix(a.transform, b.transform, f"{path}.transform")
    else:
        _fail(path, f"unsupported color type {type(a).__name__}")


def _cmp_gradient_stop(
    a: GradientStop, b: GradientStop, path: str
) -> None:
    if not _eq_float(a.offset, b.offset):
        _fail(path, f"offset: {a.offset!r} vs {b.offset!r}")
    if not _eq_float(a.midpoint, b.midpoint):
        _fail(path, f"midpoint: {a.midpoint!r} vs {b.midpoint!r}")
    _cmp_color(a.color, b.color, f"{path}.color")


def _cmp_segments(
    a: list[PathSegment], b: list[PathSegment], path: str
) -> None:
    if len(a) != len(b):
        _fail(path, f"segment count: {len(a)} vs {len(b)}")
    for i, (sa, sb) in enumerate(zip(a, b)):
        if sa.type != sb.type:
            _fail(
                f"{path}[{i}]",
                f"segment type: {sa.type} vs {sb.type}",
            )
        if len(sa.points) != len(sb.points):
            _fail(
                f"{path}[{i}]",
                f"segment point count: {len(sa.points)} vs {len(sb.points)}",
            )
        for j, (pa, pb) in enumerate(zip(sa.points, sb.points)):
            _cmp_point(pa, pb, f"{path}[{i}].points[{j}]")
        # NOTE: `smooth` is a model-local flag derived from PGF operator
        # casing ('c' vs 'C'). It is not always preserved across synthesized
        # writes, so we don't assert on it here — verified via presence of
        # both operators in rebuilt PGF in test_curves_smooth_flag.


def _cmp_dash(a, b, path: str) -> None:
    if a is None and b is None:
        return
    if a is None or b is None:
        _fail(path, f"dash presence: {a!r} vs {b!r}")
    pattern_a, offset_a = a
    pattern_b, offset_b = b
    if len(pattern_a) != len(pattern_b):
        _fail(
            path,
            f"dash pattern length: {len(pattern_a)} vs {len(pattern_b)}",
        )
    for i, (va, vb) in enumerate(zip(pattern_a, pattern_b)):
        if not _eq_float(va, vb):
            _fail(path, f"dash pattern[{i}]: {va!r} vs {vb!r}")
    if not _eq_float(offset_a, offset_b):
        _fail(path, f"dash offset: {offset_a!r} vs {offset_b!r}")


def _cmp_path(a: AIPath, b: AIPath, path: str) -> None:
    _cmp_segments(a.segments, b.segments, f"{path}.segments")
    _cmp_color(a.fill, b.fill, f"{path}.fill")
    _cmp_color(a.stroke, b.stroke, f"{path}.stroke")
    if not _eq_float(a.stroke_width, b.stroke_width):
        _fail(path, f"stroke_width: {a.stroke_width!r} vs {b.stroke_width!r}")
    if a.line_cap != b.line_cap:
        _fail(path, f"line_cap: {a.line_cap} vs {b.line_cap}")
    if a.line_join != b.line_join:
        _fail(path, f"line_join: {a.line_join} vs {b.line_join}")
    if not _eq_float(a.miter_limit, b.miter_limit):
        _fail(path, f"miter_limit: {a.miter_limit!r} vs {b.miter_limit!r}")
    _cmp_dash(a.dash, b.dash, f"{path}.dash")
    if a.closed != b.closed:
        _fail(path, f"closed: {a.closed} vs {b.closed}")
    if not _eq_float(a.opacity, b.opacity):
        _fail(path, f"opacity: {a.opacity!r} vs {b.opacity!r}")
    if a.clip != b.clip:
        _fail(path, f"clip: {a.clip} vs {b.clip}")


def _cmp_group(a: AIGroup, b: AIGroup, path: str) -> None:
    if a.clipped != b.clipped:
        _fail(path, f"clipped: {a.clipped} vs {b.clipped}")
    if not _eq_float(a.opacity, b.opacity):
        _fail(path, f"opacity: {a.opacity!r} vs {b.opacity!r}")
    if len(a.children) != len(b.children):
        _fail(
            path,
            f"children count: {len(a.children)} vs {len(b.children)}",
        )
    for i, (ca, cb) in enumerate(zip(a.children, b.children)):
        _cmp_object(ca, cb, f"{path}.children[{i}]")


def _cmp_compound(a: AICompoundPath, b: AICompoundPath, path: str) -> None:
    _cmp_color(a.fill, b.fill, f"{path}.fill")
    _cmp_color(a.stroke, b.stroke, f"{path}.stroke")
    if not _eq_float(a.stroke_width, b.stroke_width):
        _fail(path, f"stroke_width: {a.stroke_width!r} vs {b.stroke_width!r}")
    if len(a.subpaths) != len(b.subpaths):
        _fail(
            path,
            f"subpaths count: {len(a.subpaths)} vs {len(b.subpaths)}",
        )
    for i, (pa, pb) in enumerate(zip(a.subpaths, b.subpaths)):
        _cmp_path(pa, pb, f"{path}.subpaths[{i}]")


def _cmp_text(a: AIText, b: AIText, path: str) -> None:
    if a.content != b.content:
        _fail(path, f"content: {a.content!r} vs {b.content!r}")
    if a.font != b.font:
        _fail(path, f"font: {a.font!r} vs {b.font!r}")
    if not _eq_float(a.size, b.size):
        _fail(path, f"size: {a.size!r} vs {b.size!r}")
    if a.text_type != b.text_type:
        _fail(path, f"text_type: {a.text_type} vs {b.text_type}")
    _cmp_color(a.fill, b.fill, f"{path}.fill")
    _cmp_color(a.stroke, b.stroke, f"{path}.stroke")
    _cmp_matrix(a.transform, b.transform, f"{path}.transform")


def _cmp_image(a: AIImage, b: AIImage, path: str) -> None:
    if a.width != b.width:
        _fail(path, f"width: {a.width} vs {b.width}")
    if a.height != b.height:
        _fail(path, f"height: {a.height} vs {b.height}")
    if a.bits_per_component != b.bits_per_component:
        _fail(
            path,
            f"bits_per_component: {a.bits_per_component} vs {b.bits_per_component}",
        )
    if a.color_space != b.color_space:
        _fail(path, f"color_space: {a.color_space!r} vs {b.color_space!r}")
    # Don't require byte-identical image data — writers may re-encode.
    # Assert only data presence parity.
    if bool(a.data) != bool(b.data):
        _fail(path, f"data presence: {bool(a.data)} vs {bool(b.data)}")
    _cmp_matrix(a.transform, b.transform, f"{path}.transform")


def _cmp_object(a: AIObject, b: AIObject, path: str) -> None:
    if type(a) is not type(b):
        _fail(
            path,
            f"object type: {type(a).__name__} vs {type(b).__name__}",
        )
    if isinstance(a, AIPath):
        _cmp_path(a, b, path)
    elif isinstance(a, AIGroup):
        _cmp_group(a, b, path)
    elif isinstance(a, AICompoundPath):
        _cmp_compound(a, b, path)
    elif isinstance(a, AIText):
        _cmp_text(a, b, path)
    elif isinstance(a, AIImage):
        _cmp_image(a, b, path)
    else:
        _fail(path, f"unsupported object type {type(a).__name__}")


def _cmp_layer(a: AILayer, b: AILayer, path: str) -> None:
    if a.name != b.name:
        _fail(path, f"name: {a.name!r} vs {b.name!r}")
    if a.visible != b.visible:
        _fail(path, f"visible: {a.visible} vs {b.visible}")
    if a.locked != b.locked:
        _fail(path, f"locked: {a.locked} vs {b.locked}")
    if a.printable != b.printable:
        _fail(path, f"printable: {a.printable} vs {b.printable}")
    if a.color != b.color:
        _fail(path, f"color: {a.color!r} vs {b.color!r}")
    if len(a.children) != len(b.children):
        _fail(
            path,
            f"children count: {len(a.children)} vs {len(b.children)}",
        )
    for i, (ca, cb) in enumerate(zip(a.children, b.children)):
        _cmp_object(ca, cb, f"{path}.children[{i}]")


def assert_docs_equal(
    doc_a: AIDocument, doc_b: AIDocument, msg: str = ""
) -> None:
    """Deep semantic equality for two parsed documents.

    Walks layer → object → subfield and fails with a tree-path message at
    the first mismatch. Intended for round-trip tests where a write+reparse
    must preserve every model-visible field.

    Float fields compare with tolerance 1e-6; color components and
    coordinates are treated as floats.
    """
    prefix = f"{msg}: " if msg else ""
    if len(doc_a.layers) != len(doc_b.layers):
        raise DocMismatch(
            f"{prefix}layer count: {len(doc_a.layers)} vs {len(doc_b.layers)}"
        )
    for i, (la, lb) in enumerate(zip(doc_a.layers, doc_b.layers)):
        try:
            _cmp_layer(la, lb, f"layers[{i}]")
        except DocMismatch as e:
            raise DocMismatch(f"{prefix}{e}") from None
