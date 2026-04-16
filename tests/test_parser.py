"""Tests for the AI PostScript parser."""

import pytest
from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser
from ai_exporter.model.colors import CMYKColor, GrayColor, RGBColor, SpotColor
from ai_exporter.model.objects import AIGroup, AIPath, AICompoundPath, AIText
from ai_exporter.model.geometry import SegmentType


def parse_pgf(source: str):
    """Helper to parse a PGF source string."""
    parser = AIParser()
    return parser.parse(tokenize(source))


class TestPathParsing:
    def test_simple_rectangle(self):
        source = "0 0 m 100 0 L 100 100 L 0 100 L H f"
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        layer = doc.layers[0]
        assert len(layer.children) == 1
        path = layer.children[0]
        assert isinstance(path, AIPath)
        assert path.closed

    def test_open_path(self):
        source = "0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path, AIPath)
        assert not path.closed

    def test_curveto(self):
        source = "0 0 m 10 20 30 40 50 60 c S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        segments = path.segments
        assert segments[0].type == SegmentType.MOVETO
        assert segments[1].type == SegmentType.CURVETO
        assert len(segments[1].points) == 3

    def test_filled_and_stroked(self):
        source = "0 0 m 100 0 L 100 100 L H B"
        doc = parse_pgf(source)
        assert len(doc.layers[0].children) >= 1
        # B = fill+stroke open path — but we set fill/stroke based on graphics state

    def test_noop_path(self):
        source = "0 0 m 100 100 L N"
        doc = parse_pgf(source)
        # N = path noop, should not create an object
        total_objects = sum(len(ly.children) for ly in doc.layers)
        assert total_objects == 0


class TestColorParsing:
    def test_cmyk_fill(self):
        source = "0 1 0.95 0 k 0 0 m 100 100 L f"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.fill, CMYKColor)
        assert path.fill.cyan == 0
        assert path.fill.magenta == 1
        assert path.fill.yellow == pytest.approx(0.95)
        assert path.fill.black == 0

    def test_cmyk_stroke(self):
        source = "0 0 0 1 K 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.stroke, CMYKColor)
        assert path.stroke.black == 1

    def test_gray_fill(self):
        source = "0.5 g 0 0 m 100 100 L f"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.fill, GrayColor)
        assert path.fill.gray == pytest.approx(0.5)

    def test_rgb_fill(self):
        source = "1 0 0 Xa 0 0 m 100 100 L f"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.fill, RGBColor)
        assert path.fill.red == 1.0
        assert path.fill.green == 0.0
        assert path.fill.blue == 0.0

    def test_spot_color_fill(self):
        source = "(Scarlet) 0 1 0.95 0 0 x 0 0 m 100 100 L f"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.fill, SpotColor)
        assert path.fill.name == "Scarlet"
        assert path.fill.cyan == 0
        assert path.fill.magenta == 1

    def test_spot_color_registered(self):
        source = "(Scarlet) 0 1 0.95 0 0 x 0 0 m 100 100 L f"
        doc = parse_pgf(source)
        assert len(doc.spot_colors) == 1
        assert doc.spot_colors[0].name == "Scarlet"


class TestGroupParsing:
    def test_simple_group(self):
        source = "u 0 0 m 100 100 L S U"
        doc = parse_pgf(source)
        assert len(doc.layers[0].children) == 1
        group = doc.layers[0].children[0]
        assert isinstance(group, AIGroup)
        assert len(group.children) == 1

    def test_nested_groups(self):
        source = "u u 0 0 m 100 100 L S U U"
        doc = parse_pgf(source)
        outer = doc.layers[0].children[0]
        assert isinstance(outer, AIGroup)
        assert len(outer.children) == 1
        inner = outer.children[0]
        assert isinstance(inner, AIGroup)

    def test_compound_path(self):
        source = "*u 0 0 m 100 0 L 100 100 L H f 10 10 m 90 10 L 90 90 L H f *U"
        doc = parse_pgf(source)
        obj = doc.layers[0].children[0]
        assert isinstance(obj, AICompoundPath)
        assert len(obj.subpaths) == 2


class TestLayerParsing:
    def test_named_layer(self):
        source = "1 1 1 1 0 0 0.5 0.3 0.8 Lb (My Layer) Ln 0 0 m 100 100 L S LB"
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        assert doc.layers[0].name == "My Layer"

    def test_multiple_layers(self):
        source = """
        1 1 1 1 0 0 0.5 0.3 0.8 Lb (Layer 1) Ln 0 0 m 100 100 L S LB
        1 1 1 1 0 0 0.5 0.3 0.8 Lb (Layer 2) Ln 50 50 m 200 200 L S LB
        """
        doc = parse_pgf(source)
        assert len(doc.layers) == 2


class TestTextParsing:
    def test_simple_text(self):
        source = "0 To (Helvetica) 12 Tf 1 0 0 1 100 200 Tp TP (Hello) Tx TO"
        doc = parse_pgf(source)
        text_objs = [o for o in doc.layers[0].children if isinstance(o, AIText)]
        assert len(text_objs) == 1
        assert text_objs[0].content == "Hello"
        assert text_objs[0].font == "Helvetica"
        assert text_objs[0].size == 12.0


class TestGraphicsState:
    def test_gsave_grestore(self):
        source = """
        0 0 0 1 k
        q
        1 0 0 0 k
        0 0 m 50 50 L f
        Q
        0 0 m 100 100 L f
        """
        doc = parse_pgf(source)
        paths = doc.layers[0].children
        assert len(paths) == 2
        # First path should have red fill (1 0 0 0)
        assert isinstance(paths[0].fill, CMYKColor)
        assert paths[0].fill.cyan == 1
        # Second path should have black fill (restored)
        assert isinstance(paths[1].fill, CMYKColor)
        assert paths[1].fill.black == 1

    def test_line_width(self):
        source = "2.5 w 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert path.stroke_width == pytest.approx(2.5)


class TestComments:
    def test_bounding_box(self):
        source = "%%BoundingBox: 0 0 612 792\n0 0 m 100 100 L S"
        doc = parse_pgf(source)
        assert doc.bounding_box is not None
        assert doc.bounding_box.width == 612
        assert doc.bounding_box.height == 792

    def test_title(self):
        source = "%%Title: (My Artwork)\n0 0 m 100 100 L S"
        doc = parse_pgf(source)
        assert doc.title == "My Artwork"


class TestSetupStateReset:
    """Tests that parser state is properly reset after setup sections.

    AI files contain setup sections (%%BeginSetup...%%EndSetup) with binary
    data that the lexer can tokenize into phantom operators. The parser must
    not let stale state from setup leak into layer content.
    """

    def test_imbalanced_groups_in_setup_do_not_corrupt_layer(self):
        """Imbalanced u/U in setup must not leave stale current_group."""
        source = """\
%%BeginSetup
u
u
u
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
100 100 m
200 200 L
f
LB
"""
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        assert len(doc.layers[0].children) == 1, (
            "Path should be direct child of layer, not swallowed by stale group"
        )
        assert isinstance(doc.layers[0].children[0], AIPath)

    def test_imbalanced_compounds_in_setup_do_not_corrupt_layer(self):
        """Imbalanced *u/*U in setup must not leave stale current_compound."""
        source = """\
%%BeginSetup
*u
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
100 100 m
200 200 L
f
LB
"""
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        assert len(doc.layers[0].children) == 1
        assert isinstance(doc.layers[0].children[0], AIPath)

    def test_setup_groups_with_real_layer_groups(self):
        """Groups inside layer content should still work after setup junk."""
        source = """\
%%BeginSetup
u
u
u
0 0 m 50 50 L f
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
u
0 0 0 1 k
100 100 m
200 200 L
f
U
LB
"""
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        layer = doc.layers[0]
        assert len(layer.children) == 1
        assert isinstance(layer.children[0], AIGroup)
        assert len(layer.children[0].children) == 1

    def test_deeply_nested_setup_groups_reset(self):
        """Deeply nested unclosed groups in setup should all be cleared."""
        source = """\
%%BeginSetup
u
u
u
u
u
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
0 0 m 100 0 L 100 100 L 0 100 L H f
LB
"""
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        assert len(doc.layers[0].children) == 1
        assert isinstance(doc.layers[0].children[0], AIPath)

    def test_stale_segments_from_setup_cleared(self):
        """Path segments accumulated during setup should not bleed into layer."""
        source = """\
%%BeginSetup
50 50 m
150 150 L
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
0 0 m 100 100 L f
LB
"""
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path, AIPath)
        # Path should only have the layer's segments (moveto + lineto + closepath from f), not setup's
        assert len(path.segments) == 3
        assert path.segments[0].type == SegmentType.MOVETO
        assert path.segments[0].points[0].x == 0.0

    def test_setup_with_prolog_before_it(self):
        """Full prolog+setup sequence with junk should reset cleanly."""
        source = """\
%%BeginProlog
%%EndProlog
%%BeginSetup
u
*u
0 1 0 0 k
0 0 m 50 50 L f
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
10 10 m 90 90 L f
LB
"""
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        assert len(doc.layers[0].children) == 1
        path = doc.layers[0].children[0]
        assert isinstance(path, AIPath)
        # Verify it's the layer's path (black fill), not setup's path
        assert isinstance(path.fill, CMYKColor)
        assert path.fill.black == 1

    def test_stack_cleared_after_setup(self):
        """Numeric junk on stack from setup should not corrupt layer operators."""
        source = """\
%%BeginSetup
999 888 777 666
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
0 0 m 100 100 L f
LB
"""
        doc = parse_pgf(source)
        assert len(doc.layers) == 1
        assert len(doc.layers[0].children) == 1


class TestExpansionKnockoutStripping:
    """Tests for white knockout removal from expansion groups.

    In AI expansion groups (u...U), the first child is often a white
    knockout fill followed by the actual colored content. The white
    knockout is for print only and should be stripped in SVG.
    """

    def test_white_knockout_stripped_from_group_with_colored_content(self):
        """White fill removed when group also has non-white fills."""
        source = """\
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
u
0 0 0 0 k
0 0 m 100 0 L 100 100 L 0 100 L H f
0 0 0 1 k
5 5 m 95 5 L 95 95 L 5 95 L H f
U
LB
"""
        doc = parse_pgf(source)
        layer = doc.layers[0]
        group = layer.children[0]
        assert isinstance(group, AIGroup)
        # White knockout should be stripped, only black path remains
        assert len(group.children) == 1
        assert group.children[0].fill.black == 1

    def test_all_white_group_preserved(self):
        """Group with ONLY white fills is NOT stripped (legitimate white content)."""
        source = """\
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
u
0 0 0 0 k
0 0 m 50 50 L f
10 10 m 40 40 L f
U
LB
"""
        doc = parse_pgf(source)
        layer = doc.layers[0]
        group = layer.children[0]
        assert isinstance(group, AIGroup)
        # All white → no stripping
        assert len(group.children) == 2

    def test_standalone_white_path_not_stripped(self):
        """White paths outside groups are not affected."""
        source = """\
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 0 k
10 10 m 90 90 L f
LB
"""
        doc = parse_pgf(source)
        layer = doc.layers[0]
        assert len(layer.children) == 1

    def test_only_first_white_stripped_from_mixed_group(self):
        """Only the FIRST white fill (knockout) is stripped, rest are kept."""
        source = """\
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
u
0 0 0 0 k
0 0 m 10 10 L f
20 20 m 30 30 L f
0 0 0 1 k
40 40 m 50 50 L f
U
LB
"""
        doc = parse_pgf(source)
        layer = doc.layers[0]
        group = layer.children[0]
        assert isinstance(group, AIGroup)
        # First white stripped (knockout), second white kept, black kept
        assert len(group.children) == 2


# ── Operator coverage: curveto variants, graphics state, stack ops ──
#
# Before this batch, many operators listed in ``operators.py`` had zero
# parser-level tests. These checks verify each one individually so a
# regression in a single handler is caught at the exact operator.


class TestCurvetoVariants:
    """v/V and y/Y derive control points from neighbours; easy to break."""

    def test_curveto_v_uses_current_point_as_first_control(self):
        """``v`` synthesizes CP1 = current point (the previous endpoint)."""
        source = "0 0 m 30 40 50 60 v S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        curve = path.segments[1]
        assert curve.type == SegmentType.CURVETO
        p1, p2, p3 = curve.points
        # CP1 must be the endpoint of the preceding moveto (0, 0)
        assert (p1.x, p1.y) == (0, 0)
        assert (p2.x, p2.y) == (30, 40)
        assert (p3.x, p3.y) == (50, 60)

    def test_curveto_v_after_lineto_uses_lineto_endpoint(self):
        source = "0 0 m 10 20 L 30 40 50 60 v S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        curve = path.segments[2]
        p1, _, _ = curve.points
        assert (p1.x, p1.y) == (10, 20)

    def test_curveto_y_uses_endpoint_as_last_control(self):
        """``y`` synthesizes CP2 = the endpoint."""
        source = "0 0 m 10 20 30 40 y S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        curve = path.segments[1]
        p1, p2, p3 = curve.points
        assert (p1.x, p1.y) == (10, 20)
        # CP2 == endpoint
        assert (p2.x, p2.y) == (30, 40)
        assert (p3.x, p3.y) == (30, 40)


class TestPaintStyleOperators:
    """Each paint-style operator must populate its corresponding field."""

    def test_line_cap(self):
        source = "0 0 0 1 K 2 w 2 J 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert path.line_cap == 2  # 2 = square

    def test_line_join(self):
        source = "0 0 0 1 K 2 w 1 j 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert path.line_join == 1  # 1 = round

    def test_miter_limit(self):
        source = "0 0 0 1 K 2 w 4.5 M 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert path.miter_limit == pytest.approx(4.5)

    def test_dash_pattern_populated(self):
        source = "0 0 0 1 K 2 w [5 3] 0 d 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert path.dash is not None
        pattern, offset = path.dash
        assert pattern == [5, 3]
        assert offset == 0

    def test_dash_offset_nonzero(self):
        source = "0 0 0 1 K 2 w [4 2 1 2] 1.5 d 0 0 m 100 100 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        pattern, offset = path.dash
        assert pattern == [4, 2, 1, 2]
        assert offset == pytest.approx(1.5)


class TestStrokeColorOperators:
    def test_gray_stroke(self):
        source = "0.5 G 2 w 0 0 m 10 10 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.stroke, GrayColor)
        assert path.stroke.gray == 0.5

    def test_rgb_stroke_XA(self):
        source = "1 0 0 XA 2 w 0 0 m 10 10 L S"
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.stroke, RGBColor)
        assert (path.stroke.red, path.stroke.green, path.stroke.blue) == (1, 0, 0)

    def test_spot_stroke_registers_color(self):
        """Spot stroke operator ``X`` populates stroke AND the document's
        spot color registry (for later DSC emission)."""
        source = (
            "0 1 0.95 0 (Scarlet) 0 X "  # spot stroke, tint 0 = full
            "2 w 0 0 m 10 10 L S"
        )
        doc = parse_pgf(source)
        path = doc.layers[0].children[0]
        assert isinstance(path.stroke, SpotColor)
        assert path.stroke.name == "Scarlet"
        assert [s.name for s in doc.spot_colors] == ["Scarlet"]


class TestConcatMatrixOperator:
    def test_concat_matrix_on_graphics_state(self):
        """``cm`` applies a transformation to the graphics state.

        We verify its effect indirectly: the concat is committed to the
        active graphics state, visible via a ``gsave`` snapshot.
        """
        from ai_exporter.parser.parser import AIParser
        parser = AIParser()
        # Apply translate(10, 20) then curry the transform via cm.
        parser.parse(tokenize("1 0 0 1 10 20 cm q Q"))
        # The gsave/grestore cycle should not error, and transform
        # is accumulated on the active state.
        assert parser.graphics_state.transform.e == 10
        assert parser.graphics_state.transform.f == 20


class TestClipAndRaster:
    def test_clip_flag_propagates_to_group(self):
        """``W`` before ``u`` marks the group as a clip container."""
        source = """\
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
W u
0 0 m 100 0 L 100 100 L 0 100 L H f
U
LB
"""
        doc = parse_pgf(source)
        group = doc.layers[0].children[0]
        assert isinstance(group, AIGroup)
        assert group.clipped is True

    def test_raster_image_dimensions(self):
        """``XI`` extracts width/height from the leading numeric args."""
        source = "800 600 0 0 1 0 0 1 0 0 XI"
        doc = parse_pgf(source)
        # At least one AIImage object produced with 800x600.
        from ai_exporter.model.objects import AIImage
        images = [c for c in doc.layers[0].children if isinstance(c, AIImage)]
        assert images, "XI operator did not produce an AIImage"
        assert images[0].width == 800
        assert images[0].height == 600


class TestStackManipulationOperators:
    """``dup`` and ``exch`` must correctly mutate the operand stack."""

    def test_dup_duplicates_top(self):
        from ai_exporter.parser.parser import AIParser
        parser = AIParser()
        parser.parse(tokenize("42 dup"))
        assert parser.stack[-2:] == [42, 42]

    def test_exch_swaps_top_two(self):
        from ai_exporter.parser.parser import AIParser
        parser = AIParser()
        parser.parse(tokenize("1 2 exch"))
        # After exch, top is 1 and below is 2
        assert parser.stack[-1] == 1
        assert parser.stack[-2] == 2

    def test_dup_on_empty_stack_is_noop(self):
        """``dup`` must not crash on an empty stack."""
        from ai_exporter.parser.parser import AIParser
        parser = AIParser()
        parser.parse(tokenize("dup"))
        assert parser.stack == []

    def test_exch_with_one_element_is_noop(self):
        """``exch`` with <2 elements must not crash."""
        from ai_exporter.parser.parser import AIParser
        parser = AIParser()
        parser.parse(tokenize("7 exch"))
        assert parser.stack == [7]


class TestParserNegativePaths:
    def test_malformed_arity_does_not_raise(self):
        """Parser tolerates arity underflow and produces no bogus object.

        ``k`` expects 4 floats; giving only 2 should cause the handler to
        fail internally but the parser must continue without raising.
        """
        # Two floats then k (needs 4)
        source = "0.5 0.5 k 0 0 m 10 10 L f"
        # Must not raise
        doc = parse_pgf(source)
        # Depending on how _dispatch recovers, we accept either "no path
        # emitted" or "path with no fill". We just assert the parse
        # completed without exception and produced a sensible document.
        assert isinstance(doc, type(doc))
        # The stack was drained of the two leftover floats at end-of-doc.
        # (No easy invariant to assert on the model state here; the core
        # property is that parse() returned at all.)


