"""Tests for SVG export.

Assertions parse the output as XML and inspect specific elements/attributes
rather than grepping the serialized string — a substring check is too weak
(``"#ff0000" in svg`` passes on any element bearing that value anywhere).
"""

from ai_exporter.model.colors import (
    CMYKColor,
    GradientColor,
    GradientStop,
    RGBColor,
)
from ai_exporter.model.document import AIDocument, AILayer
from ai_exporter.model.geometry import (
    BoundingBox,
    Matrix,
    PathSegment,
    Point,
    SegmentType,
)
from ai_exporter.model.objects import (
    AICompoundPath,
    AIGroup,
    AIImage,
    AIPath,
    AIText,
)
from ai_exporter.export.svg import export_svg

from ._svg_helpers import (
    assert_attr,
    assert_path_fill,
    assert_path_stroke,
    find_by_id,
    get_layers,
    get_paths,
    parse_svg,
    tag,
)


def make_rect_path(x, y, w, h, fill=None, stroke=None):
    """Helper to create a rectangular path."""
    return AIPath(
        segments=[
            PathSegment(SegmentType.MOVETO, [Point(x, y)]),
            PathSegment(SegmentType.LINETO, [Point(x + w, y)]),
            PathSegment(SegmentType.LINETO, [Point(x + w, y + h)]),
            PathSegment(SegmentType.LINETO, [Point(x, y + h)]),
            PathSegment(SegmentType.CLOSEPATH),
        ],
        fill=fill,
        stroke=stroke,
        closed=True,
    )


class TestSVGExport:
    def test_basic_export(self):
        doc = AIDocument(
            layers=[AILayer(name="Layer 1", children=[
                make_rect_path(0, 0, 100, 100, fill=CMYKColor(0, 0, 0, 1)),
            ])],
            bounding_box=BoundingBox(0, 0, 200, 200),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        assert tag(root) == "svg"
        assert_attr(root, "viewBox", "0 0 200 200")
        assert_attr(root, "width", "200")
        assert_attr(root, "height", "200")
        assert_attr(root, "version", "1.1")
        # Exactly one <path> for the single rectangle
        assert len(get_paths(root)) == 1

    def test_fill_color(self):
        doc = AIDocument(
            layers=[AILayer(children=[
                make_rect_path(0, 0, 100, 100, fill=RGBColor(1, 0, 0)),
            ])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        paths = get_paths(root)
        assert len(paths) == 1
        assert_path_fill(paths[0], "#ff0000")

    def test_stroke_color(self):
        doc = AIDocument(
            layers=[AILayer(children=[
                make_rect_path(0, 0, 100, 100, stroke=CMYKColor(0, 0, 0, 1)),
            ])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        paths = get_paths(root)
        assert len(paths) == 1
        # No fill was set, so fill must be "none" — proves the #000000
        # assertion is about stroke, not a CMYK(0,0,0,1) black fill.
        assert_path_fill(paths[0], "none")
        assert_path_stroke(paths[0], "#000000")

    def test_no_fill(self):
        path = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(100, 100)]),
            ],
            stroke=CMYKColor(0, 0, 0, 1),
            stroke_width=2.0,
        )
        doc = AIDocument(
            layers=[AILayer(children=[path])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        paths = get_paths(root)
        assert len(paths) == 1
        assert_path_fill(paths[0], "none")
        assert_path_stroke(paths[0], "#000000")
        assert_attr(paths[0], "stroke-width", "2")

    def test_group_export(self):
        group = AIGroup(
            name="TestGroup",
            children=[make_rect_path(0, 0, 50, 50, fill=CMYKColor(1, 0, 0, 0))],
        )
        doc = AIDocument(
            layers=[AILayer(name="Layer 1", children=[group])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        # The group should appear as a <g id="TestGroup"> inside the layer
        group_el = find_by_id(root, "TestGroup")
        assert group_el is not None, "named group should be emitted with id"
        assert tag(group_el) == "g"
        # And it should contain the rectangle's path
        path_children = [c for c in group_el if tag(c) == "path"]
        assert len(path_children) == 1
        assert_path_fill(path_children[0], "#00ffff")  # CMYK(1,0,0,0) = cyan

    def test_compound_path(self):
        compound = AICompoundPath(
            subpaths=[
                make_rect_path(0, 0, 100, 100),
                make_rect_path(10, 10, 80, 80),
            ],
            fill=CMYKColor(0, 0, 0, 1),
        )
        doc = AIDocument(
            layers=[AILayer(children=[compound])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        paths = get_paths(root)
        assert len(paths) == 1
        assert_attr(paths[0], "fill-rule", "evenodd")
        assert_attr(paths[0], "fill", "#000000")
        # Compound path d should contain two M commands (one per subpath)
        d = paths[0].get("d") or ""
        assert d.count("M") == 2, f"expected 2 moveto in compound path, got d={d!r}"

    def test_hidden_layer(self):
        doc = AIDocument(
            layers=[AILayer(
                name="Hidden",
                visible=False,
                children=[make_rect_path(0, 0, 100, 100, fill=CMYKColor(0, 0, 0, 1))],
            )],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        layers = get_layers(root)
        assert len(layers) == 1
        # visibility="hidden" must be on the layer element, not elsewhere
        assert_attr(layers[0], "visibility", "hidden")
        assert_attr(layers[0], "id", "Hidden")

    def test_visible_layer_has_no_visibility_attr(self):
        """Visible layers should not emit a redundant visibility attribute."""
        doc = AIDocument(
            layers=[AILayer(name="Shown", visible=True, children=[])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        layers = get_layers(root)
        assert len(layers) == 1
        assert layers[0].get("visibility") is None

    def test_layer_id(self):
        doc = AIDocument(
            layers=[AILayer(name="My Layer", children=[])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        layers = get_layers(root)
        assert len(layers) == 1
        # Spaces sanitized to hyphens
        assert_attr(layers[0], "id", "My-Layer")


# ── Object-type coverage ────────────────────────────────────
#
# Text, Image, and Gradient paths had zero dedicated tests.


class TestTextExport:
    """``AIText`` export rules: content, font sanitization, empty-content skip."""

    def _doc_with_text(self, text: AIText) -> AIDocument:
        return AIDocument(
            layers=[AILayer(children=[text])],
            bounding_box=BoundingBox(0, 0, 200, 200),
        )

    def test_text_element_has_content_and_attrs(self):
        doc = self._doc_with_text(AIText(
            content="Hello World",
            font="Helvetica",
            size=24,
            fill=CMYKColor(0, 0, 0, 1),
        ))
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all, tag

        texts = find_all(root, "text")
        assert len(texts) == 1
        t = texts[0]
        assert t.text == "Hello World"
        assert t.get("font-family") == "Helvetica"
        assert t.get("font-size") == "24"
        assert t.get("fill") == "#000000"

    def test_empty_text_content_skipped(self):
        """Empty ``content`` returns None → no <text> element emitted."""
        doc = self._doc_with_text(AIText(content=""))
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        assert find_all(root, "text") == []

    def test_unicode_content_preserved(self):
        doc = self._doc_with_text(AIText(content="Héllo Wörld ☃"))
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        texts = find_all(root, "text")
        assert len(texts) == 1
        assert texts[0].text == "Héllo Wörld ☃"

    def test_font_name_sanitized(self):
        """Non-printable / non-ASCII chars are stripped from font name."""
        doc = self._doc_with_text(AIText(
            content="Hi",
            # Embedded ESC + unicode: only ASCII printable survives.
            font="\x1bHelvetica-☃",
        ))
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        texts = find_all(root, "text")
        assert len(texts) == 1
        font = texts[0].get("font-family")
        # Control char + unicode stripped; remaining ASCII retained.
        assert "\x1b" not in font
        assert "☃" not in font
        assert "Helvetica" in font

    def test_font_name_falls_back_when_empty(self):
        """Sanitization that reduces to empty returns the default font."""
        doc = self._doc_with_text(AIText(content="Hi", font="\x1b\x02☃"))
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        texts = find_all(root, "text")
        assert texts[0].get("font-family") == "Helvetica"


class TestImageExport:
    def test_image_with_data_emits_image_element(self):
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\0" * 32  # Placeholder bytes
        doc = AIDocument(
            layers=[AILayer(children=[AIImage(
                width=50, height=40, data=png_bytes,
                transform=Matrix(1, 0, 0, 1, 5, 10),
            )])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        images = find_all(root, "image")
        assert len(images) == 1
        img = images[0]
        assert img.get("width") == "50"
        assert img.get("height") == "40"
        assert img.get("x") == "5"
        assert img.get("y") == "10"
        href = img.get("href") or ""
        assert href.startswith("data:image/png;base64,")

    def test_image_without_data_emits_placeholder_rect(self):
        doc = AIDocument(
            layers=[AILayer(children=[AIImage(
                width=30, height=20, data=b"",
                transform=Matrix(1, 0, 0, 1, 0, 0),
            )])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        rects = [r for r in find_all(root, "rect") if r.get("width") == "30"]
        assert len(rects) == 1
        rect = rects[0]
        assert rect.get("height") == "20"
        # Placeholder rect is always filled to be visible
        assert rect.get("fill") is not None


class TestGradientExport:
    def _gradient(self, gradient_type: int) -> GradientColor:
        return GradientColor(
            name="MyGradient",
            gradient_type=gradient_type,
            stops=[
                GradientStop(offset=0.0, color=RGBColor(1, 0, 0)),
                GradientStop(offset=1.0, color=RGBColor(0, 0, 1)),
            ],
        )

    def _rect_with_fill(self, fill):
        return AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(50, 0)]),
                PathSegment(SegmentType.LINETO, [Point(50, 50)]),
                PathSegment(SegmentType.CLOSEPATH),
            ],
            fill=fill,
            closed=True,
        )

    def test_linear_gradient_definition_emitted(self):
        doc = AIDocument(
            layers=[AILayer(children=[self._rect_with_fill(self._gradient(0))])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all, get_paths

        linears = find_all(root, "linearGradient")
        assert len(linears) == 1
        grad_id = linears[0].get("id")
        assert grad_id, "gradient must have an id for url() references"

        # Two stops with matching colors
        stops = [c for c in linears[0] if c.tag.endswith("stop")]
        assert len(stops) == 2
        assert stops[0].get("stop-color") == "#ff0000"
        assert stops[1].get("stop-color") == "#0000ff"

        # The <path> references the gradient via url(#id)
        paths = get_paths(root)
        assert paths[0].get("fill") == f"url(#{grad_id})"

    def test_radial_gradient_definition_emitted(self):
        doc = AIDocument(
            layers=[AILayer(children=[self._rect_with_fill(self._gradient(1))])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all

        radials = find_all(root, "radialGradient")
        assert len(radials) == 1


class TestClippedGroupExport:
    def test_clipped_group_emits_clippath_def(self):
        """A ``group.clipped=True`` group must emit a ``<clipPath>`` def and
        reference it via ``clip-path="url(#...)"`` on the group."""
        clip_rect = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(50, 0)]),
                PathSegment(SegmentType.LINETO, [Point(50, 50)]),
                PathSegment(SegmentType.CLOSEPATH),
            ],
            closed=True,
        )
        visible_rect = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(10, 10)]),
                PathSegment(SegmentType.LINETO, [Point(40, 10)]),
                PathSegment(SegmentType.LINETO, [Point(40, 40)]),
                PathSegment(SegmentType.CLOSEPATH),
            ],
            fill=CMYKColor(0, 1, 0, 0),
            closed=True,
        )
        group = AIGroup(
            name="Clipper",
            clipped=True,
            children=[clip_rect, visible_rect],
        )
        doc = AIDocument(
            layers=[AILayer(children=[group])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        svg = export_svg(doc)
        root = parse_svg(svg)

        from tests._svg_helpers import find_all, find_by_id

        # Exactly one <clipPath> in the defs
        clip_paths = find_all(root, "clipPath")
        assert len(clip_paths) == 1
        clip_id = clip_paths[0].get("id")
        assert clip_id is not None

        # The group referencing the clipPath
        clipper = find_by_id(root, "Clipper")
        assert clipper is not None
        assert clipper.get("clip-path") == f"url(#{clip_id})"


class TestDepthGuard:
    def test_deeply_nested_group_truncates(self, caplog):
        """Nesting beyond ``MAX_SVG_DEPTH`` logs a warning and stops emitting."""
        import logging

        from ai_exporter.export.svg import MAX_SVG_DEPTH

        innermost = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(1, 1)]),
            ],
        )
        node = AIGroup(children=[innermost])
        for _ in range(MAX_SVG_DEPTH + 5):
            node = AIGroup(children=[node])

        doc = AIDocument(
            layers=[AILayer(children=[node])],
            bounding_box=BoundingBox(0, 0, 10, 10),
        )
        with caplog.at_level(logging.WARNING):
            export_svg(doc)
        assert "nesting depth limit" in caplog.text.lower()
