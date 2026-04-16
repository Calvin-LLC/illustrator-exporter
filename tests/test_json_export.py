"""Tests for export/json_export.py.

The module had zero direct coverage — only incidental exercise via the
``extract`` CLI command. These tests pin the JSON schema so downstream
consumers can rely on field names and shapes.
"""

from __future__ import annotations

import json
from pathlib import Path

from ai_exporter.export.json_export import (
    _serialize_color,
    _serialize_segments,
    export_json,
    export_json_to_file,
)
from ai_exporter.model.colors import (
    CMYKColor,
    GradientColor,
    GradientStop,
    GrayColor,
    RGBColor,
    SpotColor,
)
from ai_exporter.model.document import AIDocument, AILayer
from ai_exporter.model.geometry import (
    BoundingBox,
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


# ── _serialize_color: shape check for every color type ─────


class TestSerializeColor:
    def test_none_returns_none(self):
        assert _serialize_color(None) is None

    def test_cmyk(self):
        out = _serialize_color(CMYKColor(0.1, 0.2, 0.3, 0.4))
        assert out == {
            "type": "cmyk",
            "cmyk": [0.1, 0.2, 0.3, 0.4],
            "rgb_hex": CMYKColor(0.1, 0.2, 0.3, 0.4).to_hex(),
        }

    def test_rgb(self):
        out = _serialize_color(RGBColor(1.0, 0.5, 0.25))
        assert out["type"] == "rgb"
        assert out["rgb"] == [1.0, 0.5, 0.25]
        assert out["rgb_hex"] == "#ff8040"

    def test_gray(self):
        out = _serialize_color(GrayColor(0.5))
        assert out["type"] == "gray"
        assert out["gray"] == 0.5
        assert out["rgb_hex"] == "#808080"

    def test_spot(self):
        out = _serialize_color(SpotColor("Scarlet", 0, 1, 0.95, 0, tint=0.8))
        assert out["type"] == "spot"
        assert out["name"] == "Scarlet"
        assert out["cmyk"] == [0, 1, 0.95, 0]
        assert out["tint"] == 0.8

    def test_gradient_linear(self):
        g = GradientColor(
            name="G1",
            gradient_type=0,
            stops=[
                GradientStop(offset=0.0, color=RGBColor(1, 0, 0)),
                GradientStop(offset=1.0, color=RGBColor(0, 0, 1)),
            ],
        )
        out = _serialize_color(g)
        assert out["type"] == "gradient"
        assert out["gradient_type"] == "linear"
        assert len(out["stops"]) == 2
        assert out["stops"][0]["offset"] == 0.0
        assert out["stops"][0]["color"]["rgb_hex"] == "#ff0000"
        assert out["stops"][1]["color"]["rgb_hex"] == "#0000ff"

    def test_gradient_radial(self):
        g = GradientColor(name="G2", gradient_type=1, stops=[])
        out = _serialize_color(g)
        assert out["gradient_type"] == "radial"


# ── _serialize_segments ─────────────────────────────────────


class TestSerializeSegments:
    def test_moveto_and_lineto(self):
        segs = [
            PathSegment(SegmentType.MOVETO, [Point(1, 2)]),
            PathSegment(SegmentType.LINETO, [Point(3, 4)]),
        ]
        out = _serialize_segments(segs)
        assert out == [
            {"op": "M", "x": 1, "y": 2},
            {"op": "L", "x": 3, "y": 4},
        ]

    def test_curveto_includes_three_control_points(self):
        """CURVETO serialization must emit all three control points."""
        seg = PathSegment(
            SegmentType.CURVETO,
            [Point(1, 2), Point(3, 4), Point(5, 6)],
        )
        out = _serialize_segments([seg])
        assert out == [{
            "op": "C",
            "x1": 1, "y1": 2,
            "x2": 3, "y2": 4,
            "x3": 5, "y3": 6,
        }]

    def test_closepath(self):
        segs = [PathSegment(SegmentType.CLOSEPATH)]
        out = _serialize_segments(segs)
        assert out == [{"op": "Z"}]


# ── export_json: top-level schema ──────────────────────────


class TestExportJsonSchema:
    def _minimal_doc(self) -> AIDocument:
        path = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(100, 100)]),
                PathSegment(SegmentType.CLOSEPATH),
            ],
            fill=CMYKColor(0, 0.5, 0.8, 0),
            closed=True,
        )
        return AIDocument(
            layers=[AILayer(
                name="Layer 1",
                visible=True,
                locked=False,
                children=[path],
            )],
            version="14.0",
            color_mode="CMYK",
            bounding_box=BoundingBox(0, 0, 200, 200),
            spot_colors=[SpotColor("Scarlet", 0, 1, 0.95, 0)],
        )

    def test_top_level_fields_present(self):
        doc = self._minimal_doc()
        parsed = json.loads(export_json(doc))

        assert parsed["version"] == "14.0"
        assert parsed["color_mode"] == "CMYK"
        assert parsed["bounding_box"] == [0, 0, 200, 200]
        assert parsed["spot_colors"] == [{
            "name": "Scarlet",
            "cmyk": [0, 1, 0.95, 0],
            "rgb_hex": SpotColor("Scarlet", 0, 1, 0.95, 0).to_hex(),
        }]
        assert len(parsed["layers"]) == 1

    def test_layer_fields(self):
        parsed = json.loads(export_json(self._minimal_doc()))
        layer = parsed["layers"][0]
        assert layer["name"] == "Layer 1"
        assert layer["visible"] is True
        assert layer["locked"] is False
        assert layer["printable"] is True
        assert len(layer["objects"]) == 1

    def test_path_object_serialization(self):
        parsed = json.loads(export_json(self._minimal_doc()))
        obj = parsed["layers"][0]["objects"][0]
        assert obj["type"] == "path"
        assert obj["closed"] is True
        assert obj["fill"]["type"] == "cmyk"
        assert obj["stroke"] is None
        assert len(obj["segments"]) == 3
        assert obj["segments"][0] == {"op": "M", "x": 0, "y": 0}

    def test_group_serialization(self):
        group = AIGroup(name="G", children=[
            AIPath(segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(1, 1)]),
            ]),
        ], clipped=True)
        doc = AIDocument(layers=[AILayer(children=[group])])
        parsed = json.loads(export_json(doc))
        obj = parsed["layers"][0]["objects"][0]
        assert obj["type"] == "group"
        assert obj["name"] == "G"
        assert obj["clipped"] is True
        assert len(obj["children"]) == 1

    def test_compound_path_serialization(self):
        cp = AICompoundPath(
            fill=CMYKColor(0, 0, 0, 1),
            subpaths=[
                AIPath(segments=[
                    PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                    PathSegment(SegmentType.LINETO, [Point(10, 10)]),
                ]),
            ],
        )
        doc = AIDocument(layers=[AILayer(children=[cp])])
        parsed = json.loads(export_json(doc))
        obj = parsed["layers"][0]["objects"][0]
        assert obj["type"] == "compound_path"
        assert obj["fill"]["type"] == "cmyk"
        assert len(obj["subpaths"]) == 1

    def test_text_serialization(self):
        text = AIText(
            content="Hi ☃",
            font="Helvetica",
            size=12,
            fill=CMYKColor(0, 0, 0, 1),
            text_type=0,
        )
        doc = AIDocument(layers=[AILayer(children=[text])])
        parsed = json.loads(export_json(doc))
        obj = parsed["layers"][0]["objects"][0]
        assert obj["type"] == "text"
        assert obj["content"] == "Hi ☃"
        assert obj["font"] == "Helvetica"
        assert obj["size"] == 12
        assert obj["text_type"] == "point"

    def test_image_serialization(self):
        img = AIImage(
            width=32, height=16, color_space="RGB",
            bits_per_component=8, data=b"some bytes here",
        )
        doc = AIDocument(layers=[AILayer(children=[img])])
        parsed = json.loads(export_json(doc))
        obj = parsed["layers"][0]["objects"][0]
        assert obj["type"] == "image"
        assert obj["width"] == 32
        assert obj["height"] == 16
        assert obj["color_space"] == "RGB"
        assert obj["bits_per_component"] == 8
        assert obj["has_data"] is True

    def test_bytes_encoder_serializes_to_length_marker(self):
        """``AIDocumentEncoder.default`` formats raw ``bytes`` fields as
        a placeholder ``<N bytes>`` string rather than erroring out."""
        img = AIImage(width=1, height=1, data=b"abcd")
        # Inject raw bytes into an AIText field that normally isn't bytes,
        # to force the encoder's bytes branch via a custom extras dict.
        # Simpler: just serialize a bytes value directly through json.dumps
        # with the encoder.
        from ai_exporter.export.json_export import AIDocumentEncoder

        out = json.dumps({"blob": b"abcd"}, cls=AIDocumentEncoder)
        assert '"<4 bytes>"' in out


# ── export_json_to_file ────────────────────────────────────


class TestExportJsonToFile:
    def test_writes_file_with_expected_schema(self, tmp_path: Path):
        doc = AIDocument(
            layers=[AILayer(name="L1")],
            bounding_box=BoundingBox(0, 0, 50, 50),
        )
        out = tmp_path / "out.json"
        ret = export_json_to_file(doc, out)
        assert ret == out
        assert out.exists()
        parsed = json.loads(out.read_text(encoding="utf-8"))
        assert parsed["layers"][0]["name"] == "L1"
        assert parsed["bounding_box"] == [0, 0, 50, 50]

    def test_creates_parent_directory(self, tmp_path: Path):
        doc = AIDocument()
        nested = tmp_path / "a" / "b" / "c.json"
        export_json_to_file(doc, nested)
        assert nested.exists()
