"""Unit tests for export/metadata.py — the sidecar module.

Previously this module had zero direct coverage and was only exercised
incidentally via round-trip tests. The sidecar is the linchpin of the
SVG→AI rebuild story, and its security invariants (trusted=False on load,
MAX_SIDECAR_BYTES guard, prolog validation) demand their own tests.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from ai_exporter.export.metadata import (
    MAX_SIDECAR_BYTES,
    AIMetadata,
    _extract_layer_pgf,
    extract_metadata,
    load_metadata,
    save_metadata,
)
from ai_exporter.model.colors import CMYKColor, GrayColor, SpotColor
from ai_exporter.model.document import AIDocument
from ai_exporter.model.geometry import BoundingBox, PathSegment, Point, SegmentType
from ai_exporter.model.objects import AIPath
from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser


# ── Fixtures ──────────────────────────────────────────────

PGF_SPOT_AND_CMYK = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 200 200
%%HiResBoundingBox: 0 0 200 200
%%DocumentProcessColors: Cyan Magenta Yellow Black
%%DocumentCustomColors: (Scarlet)
%%CMYKCustomColor: 0 1 0.95 0 (Scarlet)
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 1 0.95 0 (Scarlet) 0 x
0 0 m
100 0 L
H
f
0 0.5 0.8 0 k
10 10 m
90 10 L
H
f
LB
%AI5_EndLayer--
%%PageTrailer
%%EOF"""


PGF_WITH_PROLOG = """\
%!PS-Adobe-3.0
%%BoundingBox: 0 0 100 100
%%HiResBoundingBox: 0 0 100 100
%AI5_FileFormat 14.0
%AI5_NumLayers: 1
%%EndComments
%%BeginProlog
/some-setup-proc { pop } def
%%EndProlog
%%BeginSetup
%%EndSetup
%AI5_BeginLayer
1 1 1 1 0 0 1 0 79 128 255 0 50 0 Lb
(Layer 1) Ln
0 0 0 1 k
0 0 m
10 0 L
H
f
LB
%AI5_EndLayer--
%%PageTrailer
extra-trailer-stuff
%%EOF"""


def _parse(pgf: str) -> AIDocument:
    return AIParser().parse(tokenize(pgf))


# ── extract_metadata ──────────────────────────────────────


class TestExtractMetadata:
    def test_marks_trusted(self):
        """Freshly extracted metadata is trusted (origin: in-process)."""
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        assert meta.trusted is True

    def test_stores_pgf_hash(self):
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        expected = hashlib.sha256(PGF_SPOT_AND_CMYK.encode("utf-8")).hexdigest()
        assert meta.pgf_hash == expected

    def test_captures_spot_colors(self):
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)

        assert len(meta.spot_colors) == 1
        entry = meta.spot_colors[0]
        assert entry["name"] == "Scarlet"
        assert entry["cyan"] == 0
        assert entry["magenta"] == 1.0
        assert entry["yellow"] == 0.95
        assert entry["black"] == 0

    def test_spot_color_indexed_in_hex_map(self):
        """Each spot color must be reachable via its computed hex key."""
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        scarlet_hex = SpotColor("Scarlet", 0, 1, 0.95, 0).to_hex()
        assert scarlet_hex in meta.color_hex_map
        assert meta.color_hex_map[scarlet_hex]["name"] == "Scarlet"

    def test_cmyk_colors_in_hex_map(self):
        """Non-spot CMYK colors used in the document are indexed by hex."""
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)

        # CMYK(0, 0.5, 0.8, 0) → hex #ff8033
        cmyk_hex = CMYKColor(0, 0.5, 0.8, 0).to_hex()
        assert cmyk_hex in meta.color_hex_map
        entry = meta.color_hex_map[cmyk_hex]
        assert entry["type"] == "cmyk"
        assert entry["cyan"] == 0
        assert entry["magenta"] == 0.5
        assert entry["yellow"] == 0.8
        assert entry["black"] == 0

    def test_captures_prolog(self):
        doc = _parse(PGF_WITH_PROLOG)
        meta = extract_metadata(doc, "pdf", PGF_WITH_PROLOG)
        assert meta.prolog_data is not None
        assert "%%BeginProlog" in meta.prolog_data
        assert "/some-setup-proc" in meta.prolog_data
        # Prolog must end before the first layer marker
        assert "%AI5_BeginLayer" not in meta.prolog_data

    def test_captures_trailer(self):
        doc = _parse(PGF_WITH_PROLOG)
        meta = extract_metadata(doc, "pdf", PGF_WITH_PROLOG)
        assert meta.trailer_data is not None
        assert "%%PageTrailer" in meta.trailer_data
        assert "extra-trailer-stuff" in meta.trailer_data

    def test_layer_pgf_populated(self):
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        assert len(meta.layer_pgf) == 1
        assert meta.layer_pgf[0]["name"] == "Layer 1"
        assert "%AI5_BeginLayer" in meta.layer_pgf[0]["pgf"]
        assert "%AI5_EndLayer--" in meta.layer_pgf[0]["pgf"]


# ── _extract_layer_pgf ────────────────────────────────────


class TestExtractLayerPGF:
    def test_layer_pgf_range_includes_markers(self):
        """Extracted layer body must include both Begin and End markers."""
        doc = _parse(PGF_SPOT_AND_CMYK)
        layers = _extract_layer_pgf(PGF_SPOT_AND_CMYK, doc)
        assert len(layers) == 1
        body = layers[0]["pgf"]
        assert body.startswith("%AI5_BeginLayer")
        assert body.rstrip().endswith("%AI5_EndLayer--")

    def test_layer_pgf_contains_all_operators(self):
        """No content between markers should be lost."""
        doc = _parse(PGF_SPOT_AND_CMYK)
        layers = _extract_layer_pgf(PGF_SPOT_AND_CMYK, doc)
        body = layers[0]["pgf"]
        # Both the spot-fill and CMYK-fill operators must appear
        assert "(Scarlet)" in body
        assert "0 0.5 0.8 0 k" in body


# ── save_metadata / load_metadata ─────────────────────────


class TestSaveLoadMetadata:
    def test_save_produces_valid_json(self, tmp_path):
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        path = tmp_path / "meta.json"
        save_metadata(meta, path)

        data = json.loads(path.read_text(encoding="utf-8"))
        # Schema-level check on a few key fields
        assert data["format"] == "pdf"
        assert data["pgf_hash"] == meta.pgf_hash
        assert isinstance(data["layer_pgf"], list)
        assert isinstance(data["color_hex_map"], dict)

    def test_load_round_trips_data(self, tmp_path):
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        path = tmp_path / "meta.json"
        save_metadata(meta, path)
        loaded = load_metadata(path)

        assert loaded.pgf_hash == meta.pgf_hash
        assert loaded.prolog_data == meta.prolog_data
        assert loaded.trailer_data == meta.trailer_data
        assert loaded.layer_pgf == meta.layer_pgf
        assert loaded.color_hex_map == meta.color_hex_map
        assert loaded.spot_colors == meta.spot_colors

    def test_load_always_untrusted(self, tmp_path):
        """SECURITY INVARIANT: disk-loaded sidecars are never trusted.

        This prevents PostScript injection via a crafted .ai-meta.json.
        Callers must set ``meta.trusted = True`` explicitly only when the
        sidecar's provenance is verified in-process.
        """
        doc = _parse(PGF_SPOT_AND_CMYK)
        meta = extract_metadata(doc, "pdf", PGF_SPOT_AND_CMYK)
        assert meta.trusted is True

        path = tmp_path / "meta.json"
        save_metadata(meta, path)

        # The on-disk JSON may claim trusted=True, but load_metadata
        # unconditionally forces it to False.
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["trusted"] is True  # saved as-is

        loaded = load_metadata(path)
        assert loaded.trusted is False

    def test_load_ignores_trusted_true_in_json(self, tmp_path):
        """Even if an attacker sets trusted=true in the JSON, load rejects it."""
        path = tmp_path / "evil.json"
        path.write_text(
            json.dumps({
                "format": "pdf",
                "trusted": True,
                "prolog_data": "/evil { exec } def",
                "pgf_hash": "x" * 64,
                "layer_pgf": [],
                "color_hex_map": {},
                "spot_colors": [],
            }),
            encoding="utf-8",
        )
        loaded = load_metadata(path)
        assert loaded.trusted is False

    def test_oversize_sidecar_rejected(self, tmp_path):
        """A sidecar exceeding MAX_SIDECAR_BYTES must raise, not be parsed."""
        path = tmp_path / "huge.json"
        # Write one byte over the limit — use seek-truncate to avoid
        # materializing the full buffer in memory.
        with path.open("wb") as f:
            f.seek(MAX_SIDECAR_BYTES + 1)
            f.write(b"\0")

        with pytest.raises(ValueError, match="too large"):
            load_metadata(path)

    def test_sidecar_exactly_at_limit_parses(self, tmp_path):
        """A sidecar at exactly the limit parses normally (off-by-one guard)."""
        path = tmp_path / "ok.json"
        # Craft a valid JSON document, then pad with whitespace-safe bytes
        # up to exactly MAX_SIDECAR_BYTES. JSON tolerates trailing whitespace.
        core = b'{"format":"pdf","layer_pgf":[],"color_hex_map":{},"spot_colors":[]}'
        padding = b" " * (MAX_SIDECAR_BYTES - len(core))
        path.write_bytes(core + padding)
        assert path.stat().st_size == MAX_SIDECAR_BYTES

        loaded = load_metadata(path)
        assert loaded.format == "pdf"
        assert loaded.trusted is False

    def test_malformed_json_raises(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_bytes(b"{ not valid json ")
        with pytest.raises(json.JSONDecodeError):
            load_metadata(path)

    def test_extra_unknown_fields_ignored(self, tmp_path):
        """Unknown JSON fields do not break load (forward-compatible)."""
        path = tmp_path / "extra.json"
        path.write_text(
            json.dumps({
                "format": "pdf",
                "layer_pgf": [],
                "color_hex_map": {},
                "spot_colors": [],
                "future_field": 42,
            }),
            encoding="utf-8",
        )
        loaded = load_metadata(path)
        assert loaded.format == "pdf"
        assert not hasattr(loaded, "future_field")
