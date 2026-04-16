"""Lossless round-trip tests: PGF → model → metadata → PGF.

Verifies that parsing a PGF source, extracting metadata (with raw
layer bodies), and writing PGF back via the lossless sidecar path
produces output that re-parses into an identical document model.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser
from ai_exporter.export.metadata import (
    AIMetadata, extract_metadata, save_metadata, load_metadata,
    _extract_layer_pgf,
)
from ai_exporter.writer.pgf_writer import write_pgf
from ai_exporter.model.document import AIDocument
from ai_exporter.model.colors import CMYKColor, SpotColor

from ._doc_compare import assert_docs_equal  # noqa: F401 (re-exported for tests that import from here)


def parse_pgf(source: str) -> AIDocument:
    """Parse a PGF source string into an AIDocument."""
    parser = AIParser()
    return parser.parse(tokenize(source))


def round_trip_pgf(pgf_source: str) -> str:
    """Full lossless round-trip: PGF → model + metadata → PGF."""
    doc = parse_pgf(pgf_source)
    meta = extract_metadata(doc, "pdf", pgf_source)
    return write_pgf(doc, meta)


# ── Synthetic PGF test sources ──────────────────────────

# Minimal: one layer, one CMYK-filled closed rectangle
PGF_SIMPLE_RECT = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 200 200
%%HiResBoundingBox: 0 0 200 200
%AI5_FileFormat 14.0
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

# Two layers with visibility/lock, spot colors, strokes
PGF_TWO_LAYERS = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 612 792
%%HiResBoundingBox: 0 0 612 792
%%DocumentProcessColors: Cyan Magenta Yellow Black
%%DocumentCustomColors: (Scarlet)
%%CMYKCustomColor: 0 1 0.95 0 (Scarlet)
%AI5_FileFormat 14.0
%AI5_NumLayers: 2
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Foreground) Ln
0 1 0.95 0 (Scarlet) 0 x
0 0 m
200 0 L
200 200 L
0 200 L
H
f
LB
%AI5_EndLayer--
%AI5_BeginLayer
1 1 0 0 0 0 1 1 255 79 79 0 50 0 Lb
(Background) Ln
0 0 0 0.1 k
0 0 0 1 K
2 w
10 10 m
590 10 L
590 780 L
10 780 L
H
b
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# Groups, clipping, compound paths
PGF_GROUPS = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 400 400
%%HiResBoundingBox: 0 0 400 400
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Shapes) Ln
u
0 1 0 0 k
50 50 m
150 50 L
150 150 L
50 150 L
H
f
0 0 1 0 k
200 50 m
300 50 L
300 150 L
200 150 L
H
f
U
*u
1 0 0 0 k
10 10 m
50 10 L
50 50 L
10 50 L
H
f
60 10 m
90 10 L
90 50 L
60 50 L
H
f
*U
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# Text with font, size, transform
PGF_TEXT = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 400 400
%%HiResBoundingBox: 0 0 400 400
%%DocumentFonts: Helvetica
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Text Layer) Ln
0 To
(Helvetica) 24 Tf
1 0 0 1 100 200 Tp
TP
0 0 0 1 k
(Hello World) Tx
TO
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# Graphics state: stroke width, caps, joins, dashes
PGF_GRAPHICS_STATE = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 300 300
%%HiResBoundingBox: 0 0 300 300
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Styled) Ln
q
0 0 0 1 K
3 w
1 J
2 j
4 M
[5 3]0 d
10 10 m
290 10 L
S
Q
q
0.5 0 0 0 K
1 w
0 J
0 j
10 M
[]0 d
10 50 m
290 50 L
S
Q
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# Smooth vs corner curves
PGF_CURVES = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 500 500
%%HiResBoundingBox: 0 0 500 500
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Curves) Ln
0 0.5 1 0 k
100 100 m
150 200 200 200 250 100 c
300 0 350 0 400 100 C
H
f
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""

# Real-world-like PGF with appearance operators, extended paint styles
PGF_REAL_WORLD = """\
%!PS-Adobe-3.0
%%BoundingBox: -253 -669 827 104
%%HiResBoundingBox: -253 -669 827 103.1005859375
%%DocumentProcessColors: Cyan Magenta Yellow Black
%%DocumentFonts: MyriadPro-Regular
%AI5_FileFormat 14.0
%AI9_ColorModel: 2
%AI5_NumLayers: 2
%%EndComments
%%BeginProlog
%%EndProlog
%%BeginSetup
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 Xw
0.17 0.11 0.1 0.2 k
827 -669 m
-253 -669 L
-253 -93 L
827 -93 L
827 -669 L
f
LB
%AI5_EndLayer--
%AI5_BeginLayer
1 1 1 1 0 0 1 1 255 79 79 0 50 0 Lb
(Layer 2) Ln
0 Xw
0 0 0 1 k
100 -200 m
200 -200 L
200 -100 L
100 -100 L
H
f
LB
%AI5_EndLayer--
%%PageTrailer
gsave annotatepage grestore showpage
%%Trailer
%%EOF"""


# ── Test Classes ─────────────────────────────────────────


class TestLayerPGFExtraction:
    """Verify _extract_layer_pgf correctly captures layer bodies."""

    def test_single_layer(self):
        doc = parse_pgf(PGF_SIMPLE_RECT)
        layers = _extract_layer_pgf(PGF_SIMPLE_RECT, doc)
        assert len(layers) == 1
        assert layers[0]["name"] == "Layer 1"
        assert "%AI5_BeginLayer" in layers[0]["pgf"]
        assert "%AI5_EndLayer--" in layers[0]["pgf"]
        assert "(Layer 1) Ln" in layers[0]["pgf"]

    def test_two_layers(self):
        doc = parse_pgf(PGF_TWO_LAYERS)
        layers = _extract_layer_pgf(PGF_TWO_LAYERS, doc)
        assert len(layers) == 2
        assert layers[0]["name"] == "Foreground"
        assert layers[1]["name"] == "Background"
        assert "(Foreground) Ln" in layers[0]["pgf"]
        assert "(Background) Ln" in layers[1]["pgf"]

    def test_layer_pgf_contains_all_content(self):
        doc = parse_pgf(PGF_GROUPS)
        layers = _extract_layer_pgf(PGF_GROUPS, doc)
        assert len(layers) == 1
        pgf = layers[0]["pgf"]
        # Should contain all path and group operators
        assert " u\n" in pgf or "\nu\n" in pgf
        assert " U\n" in pgf or "\nU\n" in pgf
        assert "*u" in pgf
        assert "*U" in pgf


class TestMetadataExtraction:
    """Verify extract_metadata captures lossless round-trip data."""

    def test_pgf_hash_set(self):
        doc = parse_pgf(PGF_SIMPLE_RECT)
        meta = extract_metadata(doc, "pdf", PGF_SIMPLE_RECT)
        expected = hashlib.sha256(PGF_SIMPLE_RECT.encode("utf-8")).hexdigest()
        assert meta.pgf_hash == expected

    def test_trusted_flag_set(self):
        doc = parse_pgf(PGF_SIMPLE_RECT)
        meta = extract_metadata(doc, "pdf", PGF_SIMPLE_RECT)
        assert meta.trusted is True

    def test_layer_pgf_populated(self):
        doc = parse_pgf(PGF_TWO_LAYERS)
        meta = extract_metadata(doc, "pdf", PGF_TWO_LAYERS)
        assert len(meta.layer_pgf) == 2

    def test_trusted_persisted(self, tmp_path):
        doc = parse_pgf(PGF_SIMPLE_RECT)
        meta = extract_metadata(doc, "pdf", PGF_SIMPLE_RECT)
        assert meta.trusted is True

        path = tmp_path / "meta.json"
        save_metadata(meta, path)

        data = json.loads(path.read_text())
        assert data["trusted"] is True

    def test_load_metadata_restores_layer_pgf(self, tmp_path):
        doc = parse_pgf(PGF_SIMPLE_RECT)
        meta = extract_metadata(doc, "pdf", PGF_SIMPLE_RECT)

        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)

        assert len(loaded.layer_pgf) == 1
        assert loaded.pgf_hash == meta.pgf_hash
        # Trust is NEVER persisted — a sidecar loaded from disk is
        # inherently untrusted to prevent PostScript injection via
        # crafted sidecars. Callers must opt in explicitly.
        assert loaded.trusted is False


class TestLosslessRoundTrip:
    """Core round-trip tests: PGF → model + sidecar → PGF → re-parse.

    Each test verifies that:
    1. The raw layer PGF content is replayed exactly
    2. The re-parsed document has the same structure as the original
    """

    def _round_trip_and_compare(self, pgf_source: str) -> tuple[str, AIDocument, AIDocument]:
        """Run a round-trip and return (rebuilt_pgf, original_doc, rebuilt_doc)."""
        original_doc = parse_pgf(pgf_source)
        meta = extract_metadata(original_doc, "pdf", pgf_source)

        rebuilt_pgf = write_pgf(original_doc, meta)
        rebuilt_doc = parse_pgf(rebuilt_pgf)

        return rebuilt_pgf, original_doc, rebuilt_doc

    def test_simple_rect(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_SIMPLE_RECT)
        assert_docs_equal(orig, reparsed, "simple rect")
        assert len(reparsed.layers) == 1
        assert len(reparsed.layers[0].children) == 1

    def test_two_layers_structure(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_TWO_LAYERS)
        assert_docs_equal(orig, reparsed, "two layers")
        assert reparsed.layers[0].name == "Foreground"
        assert reparsed.layers[1].name == "Background"

    def test_two_layers_colors_preserved(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_TWO_LAYERS)
        # Spot color fill on first layer's first object
        fg_obj = reparsed.layers[0].children[0]
        assert isinstance(fg_obj.fill, SpotColor)
        assert fg_obj.fill.name == "Scarlet"

        # CMYK fill on second layer
        bg_obj = reparsed.layers[1].children[0]
        assert isinstance(bg_obj.fill, CMYKColor)

    def test_groups_and_compounds(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_GROUPS)
        assert_docs_equal(orig, reparsed, "groups")

    def test_text(self):
        from ai_exporter.model.objects import AIText

        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_TEXT)
        assert_docs_equal(orig, reparsed, "text")
        # Text content should survive; use isinstance so a path that
        # happens to have a ``content`` attribute wouldn't satisfy the
        # check (tightens the previous duck-typing filter).
        layer = reparsed.layers[0]
        text_objs = [o for o in layer.children if isinstance(o, AIText)]
        assert len(text_objs) >= 1
        assert text_objs[0].content == "Hello World"

    def test_graphics_state(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_GRAPHICS_STATE)
        assert_docs_equal(orig, reparsed, "graphics state")

    def test_curves_smooth_flag(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_CURVES)
        assert_docs_equal(orig, reparsed, "curves")
        # The raw PGF should contain both lowercase 'c' (smooth) and uppercase 'C' (corner)
        assert " c\n" in rebuilt or " c\r" in rebuilt
        assert " C\n" in rebuilt or " C\r" in rebuilt

    def test_real_world(self):
        rebuilt, orig, reparsed = self._round_trip_and_compare(PGF_REAL_WORLD)
        assert_docs_equal(orig, reparsed, "real world")
        assert len(reparsed.layers) == 2

    def test_layer_pgf_replayed_verbatim(self):
        """The layer body in the rebuilt PGF must exactly match the original."""
        doc = parse_pgf(PGF_SIMPLE_RECT)
        meta = extract_metadata(doc, "pdf", PGF_SIMPLE_RECT)
        original_layer_pgf = meta.layer_pgf[0]["pgf"]

        rebuilt = write_pgf(doc, meta)

        # The rebuilt PGF must contain the original layer body exactly
        assert original_layer_pgf in rebuilt

    def test_all_layers_replayed_verbatim(self):
        """Every layer body must be replayed exactly."""
        doc = parse_pgf(PGF_TWO_LAYERS)
        meta = extract_metadata(doc, "pdf", PGF_TWO_LAYERS)

        rebuilt = write_pgf(doc, meta)
        for entry in meta.layer_pgf:
            assert entry["pgf"] in rebuilt, (
                f"Layer {entry['name']!r} PGF not found verbatim in rebuilt output"
            )

    def test_prolog_replayed_verbatim_when_trusted(self):
        """Trusted prolog data (from our own extraction) must be replayed verbatim."""
        doc = parse_pgf(PGF_REAL_WORLD)
        meta = extract_metadata(doc, "pdf", PGF_REAL_WORLD)
        assert meta.trusted is True
        assert meta.prolog_data is not None

        rebuilt = write_pgf(doc, meta)
        # Prolog appears before first layer
        first_layer_pos = rebuilt.find("%AI5_BeginLayer")
        prolog_section = rebuilt[:first_layer_pos]
        # Must contain the original prolog content
        assert "%%BeginProlog" in prolog_section
        assert "%%EndSetup" in prolog_section


class TestRoundTripSizeConsistency:
    """Verify that round-tripped PGF doesn't grow or shrink unexpectedly."""

    @pytest.mark.parametrize("pgf_source,name", [
        (PGF_SIMPLE_RECT, "simple_rect"),
        (PGF_TWO_LAYERS, "two_layers"),
        (PGF_GROUPS, "groups"),
        (PGF_TEXT, "text"),
        (PGF_GRAPHICS_STATE, "graphics_state"),
        (PGF_CURVES, "curves"),
        (PGF_REAL_WORLD, "real_world"),
    ])
    def test_pgf_size_stable(self, pgf_source: str, name: str):
        """PGF output size should be within 2% of original after round-trip.

        Tight tolerance catches regressions where whole operator blocks are
        silently dropped (e.g. a missing CMYK fill is ~20 bytes).
        """
        rebuilt = round_trip_pgf(pgf_source)
        original_size = len(pgf_source)
        rebuilt_size = len(rebuilt)

        # Floor of 15 bytes allows tiny whitespace drift on very small fixtures
        # without hiding a dropped single-line operator (~8-15 bytes).
        tolerance = max(15, int(original_size * 0.02))
        assert abs(rebuilt_size - original_size) <= tolerance, (
            f"{name}: size changed from {original_size} to {rebuilt_size} "
            f"(delta={rebuilt_size - original_size}, tolerance={tolerance})"
        )

    @pytest.mark.parametrize("pgf_source,name", [
        (PGF_SIMPLE_RECT, "simple_rect"),
        (PGF_TWO_LAYERS, "two_layers"),
        (PGF_GROUPS, "groups"),
        (PGF_TEXT, "text"),
        (PGF_GRAPHICS_STATE, "graphics_state"),
        (PGF_CURVES, "curves"),
        (PGF_REAL_WORLD, "real_world"),
    ])
    def test_double_round_trip_stable(self, pgf_source: str, name: str):
        """Two consecutive round-trips should produce identical PGF."""
        first = round_trip_pgf(pgf_source)
        second = round_trip_pgf(first)
        assert first == second, f"{name}: double round-trip not stable"


class TestMetadataSaveLoadRoundTrip:
    """Verify metadata survives JSON serialization/deserialization."""

    def test_full_metadata_round_trip(self, tmp_path):
        doc = parse_pgf(PGF_TWO_LAYERS)
        meta = extract_metadata(doc, "pdf", PGF_TWO_LAYERS)

        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)

        # Use loaded metadata (not trusted) to rebuild
        rebuilt = write_pgf(doc, loaded)
        reparsed = parse_pgf(rebuilt)

        # Loaded metadata has layer_pgf but trusted=False
        # It should still work for lossless replay because
        # the writer checks for layer_pgf presence, not trusted flag
        assert_docs_equal(doc, reparsed, "metadata save/load round-trip")

    def test_layer_pgf_survives_json(self, tmp_path):
        doc = parse_pgf(PGF_GROUPS)
        meta = extract_metadata(doc, "pdf", PGF_GROUPS)
        original_layer_pgf = meta.layer_pgf[0]["pgf"]

        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)

        assert loaded.layer_pgf[0]["pgf"] == original_layer_pgf


class TestLossyFallback:
    """Verify lossy (no-sidecar) path still works."""

    def test_write_without_metadata(self):
        """Writing without metadata uses the synthesized path."""
        doc = parse_pgf(PGF_SIMPLE_RECT)
        pgf = write_pgf(doc, metadata=None)
        reparsed = parse_pgf(pgf)
        assert len(reparsed.layers) == len(doc.layers)

    def test_write_with_empty_layer_pgf(self):
        """Metadata with empty layer_pgf falls back to synthesized layers."""
        doc = parse_pgf(PGF_SIMPLE_RECT)
        meta = AIMetadata()  # empty, no layer_pgf
        pgf = write_pgf(doc, meta)
        reparsed = parse_pgf(pgf)
        assert len(reparsed.layers) == len(doc.layers)


# ── Prolog survival tests ─────────────────────────────────

# PGF with a non-trivial prolog containing PostScript operators,
# not just DSC comments. This catches the bug where _validate_ps_section
# strips essential setup code.
PGF_WITH_REAL_PROLOG = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 612 792
%%HiResBoundingBox: 0 0 612 792
%%DocumentProcessColors: Cyan Magenta Yellow Black
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%%BeginProlog
/Adobe_level2_AI5 62 dict dup begin
/setcmykcolor where{pop}{
  /setcmykcolor{4 copy 0 0 0 1 6 -1 roll pop 5 -1 roll
  pop 4 -1 roll pop 3 -1 roll pop setrgbcolor}def
}ifelse
[/quotesingle 96/grave 128/Euro 0 0 0 0 0 0 0 0 0 0 0 0 0
/dotlessi/caron 0 0 0 0 0 0 0 0 0 0 0 0 0
/space/exclam/quotedbl] 0 TE
end
%%EndProlog
%%BeginSetup
Adobe_level2_AI5 /initialize get exec
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
0 0 m
100 0 L
100 100 L
0 100 L
H
f
LB
%AI5_EndLayer--
%%PageTrailer
gsave annotatepage grestore showpage
%%Trailer
%%EOF"""


class TestPrologSurvival:
    """Verify prolog/trailer survive the metadata save → load → write cycle.

    This is a regression test for the bug where _validate_ps_section stripped
    all non-comment lines from the prolog, destroying 10,000+ lines of
    essential PostScript setup code in real .ai files.
    """

    def test_prolog_survives_trusted_round_trip(self, tmp_path):
        """Prolog with PS operators survives when caller opts in to trust."""
        doc = parse_pgf(PGF_WITH_REAL_PROLOG)
        meta = extract_metadata(doc, "pdf", PGF_WITH_REAL_PROLOG)
        assert meta.trusted is True

        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)

        # Disk-loaded sidecars are never trusted by default (security).
        assert loaded.trusted is False
        assert loaded.prolog_data == meta.prolog_data

        # Caller explicitly opts in after verifying the sidecar's origin.
        loaded.trusted = True

        rebuilt = write_pgf(doc, loaded)
        # With trust granted, PostScript operator lines must survive.
        assert "/setcmykcolor" in rebuilt
        assert "/Adobe_level2_AI5" in rebuilt
        assert "[/quotesingle" in rebuilt

    def test_untrusted_sidecar_strips_prolog_ps_operators(self, tmp_path):
        """When the sidecar is untrusted, PS operator lines are stripped.

        This is the security property — a crafted sidecar cannot inject
        arbitrary PostScript via prolog_data when loaded from disk.
        """
        doc = parse_pgf(PGF_WITH_REAL_PROLOG)
        meta = extract_metadata(doc, "pdf", PGF_WITH_REAL_PROLOG)

        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)

        # No explicit opt-in → treated as untrusted.
        assert loaded.trusted is False
        assert loaded.layer_pgf  # layer_pgf is still present

        rebuilt = write_pgf(doc, loaded)
        # Non-comment PS operator lines must be stripped from the prolog.
        assert "/setcmykcolor" not in rebuilt
        assert "/Adobe_level2_AI5" not in rebuilt

    def test_prolog_size_preserved_when_trusted(self, tmp_path):
        """Rebuilt PGF is within 5% of original size when trust is granted."""
        doc = parse_pgf(PGF_WITH_REAL_PROLOG)
        meta = extract_metadata(doc, "pdf", PGF_WITH_REAL_PROLOG)

        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)
        loaded.trusted = True  # explicit in-process trust decision

        rebuilt = write_pgf(doc, loaded)
        original_size = len(PGF_WITH_REAL_PROLOG)
        rebuilt_size = len(rebuilt)

        tolerance = max(50, int(original_size * 0.05))
        assert abs(rebuilt_size - original_size) <= tolerance, (
            f"size changed from {original_size} to {rebuilt_size} "
            f"(delta={rebuilt_size - original_size}, tolerance={tolerance})"
        )


# ── Real .ai file tests ───────────────────────────────────

import os

_TEST_DIR = os.environ.get("AI_EXPORTER_TEST_DIR", "")
_TEST_DIR_PATH = Path(_TEST_DIR) if _TEST_DIR else None


def _find_test_ai_files() -> list[Path]:
    """Find all real .ai files in the test directory."""
    if not _TEST_DIR_PATH or not _TEST_DIR_PATH.exists():
        return []
    return sorted(_TEST_DIR_PATH.rglob("*.ai"))


_REAL_AI_FILES = _find_test_ai_files()


@pytest.mark.skipif(
    not _REAL_AI_FILES,
    reason="AI_EXPORTER_TEST_DIR not set or empty — set it to a directory with .ai files",
)
class TestRealFileRoundTrip:
    """Round-trip tests against real .ai files.

    These tests MUST FAIL if the round-trip loses data.
    Set AI_EXPORTER_TEST_DIR to a directory containing .ai files to run them.
    """

    @pytest.fixture(params=_REAL_AI_FILES, ids=[p.name for p in _REAL_AI_FILES])
    def ai_file(self, request) -> Path:
        return request.param

    def test_extract_rebuild_identical(self, ai_file, tmp_path):
        """Rebuilt PGF must be byte-identical to original."""
        from ai_exporter.parser.container import AIContainer

        container = AIContainer(ai_file)
        pgf_source = container.extract()
        doc = parse_pgf(pgf_source)

        meta = extract_metadata(doc, container.format, pgf_source)
        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded = load_metadata(meta_path)

        rebuilt = write_pgf(doc, loaded)

        assert len(rebuilt) == len(pgf_source), (
            f"{ai_file.name}: size {len(pgf_source)} → {len(rebuilt)} "
            f"(delta={len(rebuilt) - len(pgf_source)})"
        )
        assert rebuilt == pgf_source, (
            f"{ai_file.name}: PGF content differs after round-trip"
        )

    def test_prolog_not_stripped(self, ai_file, tmp_path, caplog):
        """Zero 'Stripped N non-comment lines' warnings during rebuild."""
        import logging
        from ai_exporter.parser.container import AIContainer

        container = AIContainer(ai_file)
        pgf_source = container.extract()
        doc = parse_pgf(pgf_source)

        meta = extract_metadata(doc, container.format, pgf_source)
        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded = load_metadata(meta_path)

        with caplog.at_level(logging.WARNING, logger="ai_exporter.writer.pgf_writer"):
            write_pgf(doc, loaded)

        stripped_warnings = [r for r in caplog.records if "Stripped" in r.message]
        assert not stripped_warnings, (
            f"{ai_file.name}: prolog/trailer data was stripped: "
            + "; ".join(r.message for r in stripped_warnings)
        )

    def test_prolog_survives_save_load(self, ai_file, tmp_path):
        """Prolog data must be byte-identical after save → load.

        Note: ``loaded.trusted`` is always False by design (security property —
        see ``load_metadata`` docstring). This test verifies byte-level
        preservation of prolog_data across JSON persistence, separate from
        the trust mechanism.
        """
        from ai_exporter.parser.container import AIContainer

        container = AIContainer(ai_file)
        pgf_source = container.extract()
        doc = parse_pgf(pgf_source)

        meta = extract_metadata(doc, container.format, pgf_source)
        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded = load_metadata(meta_path)

        assert loaded.trusted is False
        if meta.prolog_data:
            assert loaded.prolog_data == meta.prolog_data, (
                f"{ai_file.name}: prolog_data changed after save/load"
            )

    def test_layer_count_preserved(self, ai_file, tmp_path):
        """Rebuilt document must have same number of layers and objects."""
        from ai_exporter.parser.container import AIContainer

        container = AIContainer(ai_file)
        pgf_source = container.extract()
        doc = parse_pgf(pgf_source)

        meta = extract_metadata(doc, container.format, pgf_source)
        rebuilt = write_pgf(doc, meta)
        reparsed = parse_pgf(rebuilt)

        assert len(reparsed.layers) == len(doc.layers), (
            f"{ai_file.name}: layer count {len(doc.layers)} → {len(reparsed.layers)}"
        )
        for i, (orig, rebuilt_layer) in enumerate(zip(doc.layers, reparsed.layers)):
            assert orig.name == rebuilt_layer.name
            assert len(orig.children) == len(rebuilt_layer.children), (
                f"{ai_file.name}: layer {orig.name!r} objects "
                f"{len(orig.children)} → {len(rebuilt_layer.children)}"
            )

    def _rebuild_ai_file(self, ai_file: Path, tmp_path: Path) -> Path:
        """Full pipeline: .ai → extract → metadata → rebuild → .ai file."""
        from ai_exporter.parser.container import AIContainer
        from ai_exporter.writer.container_builder import build_ai

        container = AIContainer(ai_file)
        pgf_source = container.extract()
        doc = parse_pgf(pgf_source)

        meta = extract_metadata(doc, container.format, pgf_source)
        meta_path = tmp_path / "meta.json"
        save_metadata(meta, meta_path)
        loaded = load_metadata(meta_path)

        rebuilt_pgf = write_pgf(doc, loaded)
        rebuilt_path = tmp_path / "rebuilt.ai"
        build_ai(rebuilt_pgf, rebuilt_path, ai_file, loaded)
        return rebuilt_path

    def test_rebuilt_ai_file_identical(self, ai_file, tmp_path):
        """Rebuilt .ai file must be byte-identical to the original."""
        rebuilt_path = self._rebuild_ai_file(ai_file, tmp_path)

        original_bytes = ai_file.read_bytes()
        rebuilt_bytes = rebuilt_path.read_bytes()

        assert original_bytes == rebuilt_bytes, (
            f"{ai_file.name}: .ai files differ — "
            f"original {len(original_bytes):,} bytes, "
            f"rebuilt {len(rebuilt_bytes):,} bytes "
            f"(delta={len(rebuilt_bytes) - len(original_bytes):,})"
        )

    def test_rebuilt_ai_file_size(self, ai_file, tmp_path):
        """Rebuilt .ai file size must exactly match original."""
        rebuilt_path = self._rebuild_ai_file(ai_file, tmp_path)

        original_size = ai_file.stat().st_size
        rebuilt_size = rebuilt_path.stat().st_size

        assert original_size == rebuilt_size, (
            f"{ai_file.name}: size mismatch — "
            f"original {original_size:,} bytes, "
            f"rebuilt {rebuilt_size:,} bytes "
            f"(delta={rebuilt_size - original_size:+,})"
        )

    def test_container_chunk_structure(self, ai_file, tmp_path):
        """Rebuilt .ai must have same AIPrivateData chunk count and sizes."""
        import pikepdf

        rebuilt_path = self._rebuild_ai_file(ai_file, tmp_path)

        def _read_chunks(path: Path) -> list[int]:
            sizes = []
            with pikepdf.open(path) as pdf:
                for page in pdf.pages:
                    pi = page.get("/PieceInfo")
                    if pi is None:
                        continue
                    ill = pi.get("/Illustrator")
                    if ill is None:
                        continue
                    priv = ill.get("/Private")
                    if priv is None:
                        continue
                    idx = 1
                    while True:
                        stream = priv.get(f"/AIPrivateData{idx}")
                        if stream is None:
                            break
                        sizes.append(len(bytes(stream.read_raw_bytes())))
                        idx += 1
                    if sizes:
                        break
            return sizes

        original_chunks = _read_chunks(ai_file)
        rebuilt_chunks = _read_chunks(rebuilt_path)

        assert len(original_chunks) == len(rebuilt_chunks), (
            f"{ai_file.name}: chunk count — "
            f"original {len(original_chunks)}, rebuilt {len(rebuilt_chunks)}"
        )
        assert original_chunks == rebuilt_chunks, (
            f"{ai_file.name}: chunk sizes differ"
        )

    def test_container_stream_filters(self, ai_file, tmp_path):
        """Rebuilt .ai must have same stream filters as original."""
        import pikepdf

        rebuilt_path = self._rebuild_ai_file(ai_file, tmp_path)

        def _read_filters(path: Path) -> list[str]:
            filters = []
            with pikepdf.open(path) as pdf:
                for page in pdf.pages:
                    pi = page.get("/PieceInfo")
                    if pi is None:
                        continue
                    ill = pi.get("/Illustrator")
                    if ill is None:
                        continue
                    priv = ill.get("/Private")
                    if priv is None:
                        continue
                    idx = 1
                    while True:
                        stream = priv.get(f"/AIPrivateData{idx}")
                        if stream is None:
                            break
                        filt = stream.stream_dict.get("/Filter")
                        filters.append(str(filt) if filt else "none")
                        idx += 1
                    if filters:
                        break
            return filters

        original_filters = _read_filters(ai_file)
        rebuilt_filters = _read_filters(rebuilt_path)

        assert original_filters == rebuilt_filters, (
            f"{ai_file.name}: stream filters differ — "
            f"original {original_filters[:3]}..., "
            f"rebuilt {rebuilt_filters[:3]}..."
        )


