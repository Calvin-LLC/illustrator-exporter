"""SVG editing round-trip tests.

Tests the core workflow: .ai → SVG → edit SVG → import → rebuild .ai.
Every test uses synthetic PGF — no real files or external data needed.
"""

from __future__ import annotations

import re

from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser
from ai_exporter.export.svg import export_svg
from ai_exporter.export.metadata import extract_metadata, save_metadata, load_metadata
from ai_exporter.importer.svg_importer import SVGImporter
from ai_exporter.writer.pgf_writer import write_pgf
from ai_exporter.model.colors import SpotColor
from ai_exporter.model.document import AIDocument


def _parse(pgf: str) -> AIDocument:
    return AIParser().parse(tokenize(pgf))


# ── Synthetic PGF sources ─────────────────────────────────

# Single CMYK red rectangle
PGF_RED_RECT = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 200 200
%%HiResBoundingBox: 0 0 200 200
%%DocumentProcessColors: Cyan Magenta Yellow Black
%AI5_FileFormat 14.0
%AI9_ColorModel: 2
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0.5 0.8 0 k
0 0 m
100 0 L
100 100 L
0 100 L
H
f
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# CMYK stroked path
PGF_STROKED = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 200 200
%%HiResBoundingBox: 0 0 200 200
%%DocumentProcessColors: Cyan Magenta Yellow Black
%AI5_FileFormat 14.0
%AI9_ColorModel: 2
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 K
2 w
10 10 m
190 10 L
S
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# Spot color fill
PGF_SPOT = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 200 200
%%HiResBoundingBox: 0 0 200 200
%%DocumentProcessColors: Cyan Magenta Yellow Black
%%DocumentCustomColors: (Scarlet)
%%CMYKCustomColor: 0 1 0.95 0 (Scarlet)
%AI5_FileFormat 14.0
%AI9_ColorModel: 2
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 1 0.95 0 (Scarlet) 0 x
0 0 m
100 0 L
100 100 L
0 100 L
H
f
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""


# ── Tests ─────────────────────────────────────────────────


class TestSVGEditRoundTrip:
    """Test the SVG editing workflow: export → edit → import → rebuild."""

    def test_change_fill_color(self):
        """Changing a fill color in SVG must produce different PGF.

        Asserts both that the original color is gone AND the new color's
        operator bytes appear — a writer that silently drops the fill would
        pass the absence check alone.
        """
        doc = _parse(PGF_RED_RECT)
        svg = export_svg(doc)

        # Original fill is CMYK(0, 0.5, 0.8, 0) → hex #ff8033
        assert "#ff8033" in svg

        # Edit: change red to blue (RGB)
        edited_svg = svg.replace("#ff8033", "#0000ff")
        assert "#0000ff" in edited_svg

        importer = SVGImporter()
        edited_doc = importer.import_svg_string(edited_svg)
        assert edited_doc.layers
        assert edited_doc.layers[0].children

        # Model check: fill is blue RGB (0, 0, 1)
        path = edited_doc.layers[0].children[0]
        fill = path.fill
        assert fill is not None
        assert fill.to_hex() == "#0000ff", f"fill hex: {fill.to_hex()}"

        rebuilt_pgf = write_pgf(edited_doc, metadata=None)

        # Original CMYK red must be gone...
        assert "0 0.5 0.8 0 k" not in rebuilt_pgf, (
            "original CMYK red still in rebuilt PGF"
        )
        # ...AND the new blue RGB fill operator must be present.
        # Xa is the AI RGB fill operator (uppercase XA is stroke).
        assert "0 0 1 Xa" in rebuilt_pgf, (
            "new blue RGB fill operator '0 0 1 Xa' not in rebuilt PGF; "
            f"first 500 chars: {rebuilt_pgf[:500]!r}"
        )

    def test_change_stroke_color(self):
        """Changing a stroke color in SVG must produce different PGF.

        Asserts presence of the new stroke operator bytes, not just absence
        of the old ones.
        """
        doc = _parse(PGF_STROKED)
        svg = export_svg(doc)

        # Original stroke is CMYK(0,0,0,1) → hex #000000
        assert "#000000" in svg

        # Edit: change black stroke to red (RGB)
        edited_svg = svg.replace("#000000", "#ff0000")

        importer = SVGImporter()
        edited_doc = importer.import_svg_string(edited_svg)

        # Model check: stroke is red RGB (1, 0, 0)
        path = edited_doc.layers[0].children[0]
        assert path.stroke is not None
        assert path.stroke.to_hex() == "#ff0000"

        rebuilt_pgf = write_pgf(edited_doc, metadata=None)

        # Original black CMYK stroke must be gone...
        assert "0 0 0 1 K" not in rebuilt_pgf, (
            "original black CMYK stroke still in rebuilt PGF"
        )
        # ...AND the new red RGB stroke operator must be present.
        # XA is the AI RGB stroke operator.
        assert "1 0 0 XA" in rebuilt_pgf, (
            "new red RGB stroke operator '1 0 0 XA' not in rebuilt PGF"
        )

    def test_spot_color_preserved_when_unchanged(self, tmp_path):
        """Spot colors must survive round-trip if SVG hex is unchanged."""
        doc = _parse(PGF_SPOT)
        svg = export_svg(doc)
        meta = extract_metadata(doc, "pdf", PGF_SPOT)

        # Spot color Scarlet should be in metadata color_hex_map
        scarlet_hex = SpotColor("Scarlet", 0, 1, 0.95, 0).to_hex()
        assert scarlet_hex in svg
        assert scarlet_hex.lower() in meta.color_hex_map

        # Save/load metadata (simulates real workflow)
        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded_meta = load_metadata(meta_path)

        # Import SVG unchanged, WITH metadata
        importer = SVGImporter(metadata=loaded_meta)
        reimported = importer.import_svg_string(svg)

        # The fill should be a SpotColor, not CMYKColor
        path = reimported.layers[0].children[0]
        assert isinstance(path.fill, SpotColor), (
            f"expected SpotColor, got {type(path.fill).__name__}"
        )
        # Numeric ground truth from the original spot definition
        # (CMYKCustomColor: 0 1 0.95 0 (Scarlet))
        assert path.fill.name == "Scarlet"
        assert path.fill.cyan == 0
        assert path.fill.magenta == 1.0
        assert path.fill.yellow == 0.95
        assert path.fill.black == 0

        # PGF should use spot color operator 'x', not CMYK operator 'k'
        rebuilt_pgf = write_pgf(reimported, metadata=None)
        assert "(Scarlet)" in rebuilt_pgf
        # Look for the spot fill operator pattern: "c m y k (name) tint x"
        assert re.search(r"\(Scarlet\)\s+\S+\s+x", rebuilt_pgf), (
            "spot color operator 'x' not found in rebuilt PGF"
        )

    def test_spot_color_lost_when_hex_changed(self, tmp_path):
        """Changing a spot color's hex in SVG loses spot identity."""
        doc = _parse(PGF_SPOT)
        svg = export_svg(doc)
        meta = extract_metadata(doc, "pdf", PGF_SPOT)

        scarlet_hex = SpotColor("Scarlet", 0, 1, 0.95, 0).to_hex()

        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded_meta = load_metadata(meta_path)

        # Edit: change spot color hex to something not in metadata
        edited_svg = svg.replace(scarlet_hex, "#0000ff")

        importer = SVGImporter(metadata=loaded_meta)
        edited_doc = importer.import_svg_string(edited_svg)

        # The fill should NOT be a SpotColor anymore (hex not in color_hex_map)
        path = edited_doc.layers[0].children[0]
        assert not isinstance(path.fill, SpotColor), (
            "fill should NOT be SpotColor after hex change"
        )

        # PGF should use CMYK operator 'k', not spot operator 'x'
        rebuilt_pgf = write_pgf(edited_doc, metadata=None)
        assert "(Scarlet)" not in rebuilt_pgf, (
            "spot color name should not appear in PGF after hex change"
        )

    def test_rebuild_cli_path_applies_edits(self, tmp_path):
        """The rebuild workflow must apply SVG edits, not replay original PGF.

        Simulates the exact CLI rebuild path: load metadata (which has
        layer_pgf), import edited SVG, clear layer_pgf, write PGF.
        This tests the fix in cli.py that clears layer_pgf before write_pgf.
        """
        doc = _parse(PGF_RED_RECT)
        svg = export_svg(doc)
        meta = extract_metadata(doc, "pdf", PGF_RED_RECT)

        # Metadata has layer_pgf (lossless data)
        assert meta.layer_pgf, "metadata should have layer_pgf"

        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded_meta = load_metadata(meta_path)
        assert loaded_meta.layer_pgf, "loaded metadata should have layer_pgf"

        # Edit SVG: change red to blue
        edited_svg = svg.replace("#ff8033", "#0000ff")

        # Import the edited SVG
        importer = SVGImporter(metadata=loaded_meta)
        edited_doc = importer.import_svg_string(edited_svg)

        # This is what cli.py rebuild does — clear layer_pgf so edits take effect
        loaded_meta.layer_pgf = []

        rebuilt_pgf = write_pgf(edited_doc, loaded_meta)

        # The rebuilt PGF must contain the NEW color, not the original
        assert "0 0.5 0.8 0 k" not in rebuilt_pgf, (
            "original red CMYK still in rebuilt PGF — "
            "layer_pgf was replayed instead of generating from modified document"
        )

    def test_write_pgf_with_layer_pgf_replays_original(self):
        """Confirm: write_pgf WITH layer_pgf replays original (lossless mode).

        This is correct behavior for the extract command's round-trip.
        The rebuild command must clear layer_pgf first (tested above).
        """
        doc = _parse(PGF_RED_RECT)
        meta = extract_metadata(doc, "pdf", PGF_RED_RECT)
        assert meta.layer_pgf

        rebuilt_pgf = write_pgf(doc, meta)

        # Lossless mode: original layer PGF must be present verbatim
        assert meta.layer_pgf[0]["pgf"] in rebuilt_pgf

    def test_add_path_inside_layer_group(self):
        """Adding a path inside a layer <g> must increase object count."""
        doc = _parse(PGF_RED_RECT)
        svg = export_svg(doc)
        original_count = len(doc.layers[0].children)

        # Add a new path inside the layer <g> group (first </g>)
        new_path = '<path d="M 150 150 L 180 150 L 180 180 L 150 180 Z" fill="#00ff00"/>'
        edited_svg = svg.replace("</g>", f"{new_path}</g>", 1)

        importer = SVGImporter()
        edited_doc = importer.import_svg_string(edited_svg)

        new_count = sum(len(layer.children) for layer in edited_doc.layers)
        assert new_count > original_count, (
            f"expected more objects after adding path inside layer: "
            f"original={original_count}, rebuilt={new_count}"
        )

    def test_add_path_outside_layer_groups(self):
        """Adding a path outside layer <g> groups must still be imported."""
        doc = _parse(PGF_RED_RECT)
        svg = export_svg(doc)
        original_count = sum(len(l.children) for l in doc.layers)

        # Add a new path as sibling of layer <g>, inside the content root <g>
        # The SVG structure is: <svg><g transform="..."><g id="Layer-1">...</g></g></svg>
        # We insert before the second </g> (the content root close)
        new_path = '<path d="M 150 150 L 180 150 L 180 180 L 150 180 Z" fill="#00ff00"/>'

        # Find the last </g></g> pair and insert before it
        # Replace last </g> before </svg> with path + </g>
        idx = svg.rfind("</g>")
        edited_svg = svg[:idx] + new_path + svg[idx:]

        importer = SVGImporter()
        edited_doc = importer.import_svg_string(edited_svg)

        new_count = sum(len(l.children) for l in edited_doc.layers)
        assert new_count > original_count, (
            f"expected more objects after adding loose path: "
            f"original={original_count}, rebuilt={new_count}"
        )

    def test_full_edit_roundtrip_produces_different_pgf(self, tmp_path):
        """Full workflow: extract → edit SVG → import → write PGF.

        The rebuilt PGF must differ from the original when colors change.
        """
        # Step 1: Parse and export
        doc = _parse(PGF_RED_RECT)
        svg = export_svg(doc)
        meta = extract_metadata(doc, "pdf", PGF_RED_RECT)

        # Step 2: Save metadata (simulates real file workflow)
        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded_meta = load_metadata(meta_path)

        # Step 3: Edit SVG
        edited_svg = svg.replace("#ff8033", "#00ff00")

        # Step 4: Import edited SVG with metadata
        importer = SVGImporter(metadata=loaded_meta)
        edited_doc = importer.import_svg_string(edited_svg)

        # Step 5: Write PGF (clear layer_pgf to force regeneration)
        loaded_meta.layer_pgf = []
        rebuilt_pgf = write_pgf(edited_doc, loaded_meta)

        # Rebuilt PGF must differ from original (byte-level)
        original_pgf = write_pgf(doc, None)
        assert rebuilt_pgf != original_pgf, (
            "rebuilt PGF is identical to original — edit was not applied"
        )

        # The new green must appear as a fill operator. Metadata with
        # color_mode="CMYK" causes the writer to convert RGB → CMYK
        # (#00ff00 = c=1, m=0, y=1, k=0 via naive conversion).
        # Previous test used a bare ``!=`` which would pass on any trivial
        # whitespace difference — presence of the exact new operator bytes
        # proves the edit actually propagated through import+write.
        assert "1 0 1 0 k" in rebuilt_pgf, (
            "new green CMYK fill operator '1 0 1 0 k' not in rebuilt PGF"
        )
        # Original CMYK red must be gone.
        assert "0 0.5 0.8 0 k" not in rebuilt_pgf, (
            "original CMYK red still present — edit was not applied"
        )
