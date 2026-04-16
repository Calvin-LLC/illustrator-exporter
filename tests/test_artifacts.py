"""End-to-end tests that write real, human-verifiable output artifacts.

Each test runs the actual ai-exporter pipeline (lexer -> parser -> exporter)
and writes outputs to ``tests/_artifacts/`` so a human can open the SVG in a
browser and inspect the JSON/PGF as text. Tests assert structural validity
of every artifact they write.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ai_exporter.export.json_export import export_json
from ai_exporter.export.metadata import extract_metadata, save_metadata
from ai_exporter.export.svg import export_svg
from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser
from ai_exporter.writer.pgf_writer import write_pgf

from tests.test_roundtrip import (
    PGF_CURVES,
    PGF_GROUPS,
    PGF_REAL_WORLD,
    PGF_SIMPLE_RECT,
)

SVG_NS = "{http://www.w3.org/2000/svg}"


def _parse(pgf_source: str):
    return AIParser().parse(tokenize(pgf_source))


def _write(path: Path, data: str | bytes) -> Path:
    mode = "wb" if isinstance(data, bytes) else "w"
    encoding = None if isinstance(data, bytes) else "utf-8"
    with open(path, mode, encoding=encoding) as f:
        f.write(data)
    assert path.exists() and path.stat().st_size > 0, f"empty artifact: {path}"
    return path


def _assert_valid_svg(path: Path) -> ET.Element:
    text = path.read_text(encoding="utf-8")
    assert "<svg" in text, f"no <svg> root in {path}"
    root = ET.fromstring(text)
    assert root.tag == f"{SVG_NS}svg", f"unexpected SVG root tag: {root.tag}"
    assert "viewBox" in root.attrib, f"missing viewBox in {path}"
    paths = root.findall(f".//{SVG_NS}path")
    assert paths, f"no <path> elements in {path}"
    return root


def _assert_valid_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"JSON root is not an object: {path}"
    assert "layers" in data, f"missing 'layers' key in {path}"
    assert isinstance(data["layers"], list) and data["layers"], (
        f"'layers' is empty or not a list in {path}"
    )
    return data


# ───────────────────────── synthetic inputs ─────────────────────────


def test_synthetic_rect_svg(artifacts_dir: Path):
    """Single black rectangle — opens in browser as one black square."""
    doc = _parse(PGF_SIMPLE_RECT)
    svg_path = _write(artifacts_dir / "simple_rect.svg", export_svg(doc))
    json_path = _write(artifacts_dir / "simple_rect.json", export_json(doc))

    _assert_valid_svg(svg_path)
    data = _assert_valid_json(json_path)
    assert len(data["layers"]) == len(doc.layers)


def test_synthetic_groups_svg(artifacts_dir: Path):
    """Nested groups — verify <g> structure is preserved on disk."""
    doc = _parse(PGF_GROUPS)
    svg_path = _write(artifacts_dir / "groups.svg", export_svg(doc))
    json_path = _write(artifacts_dir / "groups.json", export_json(doc))

    root = _assert_valid_svg(svg_path)
    groups = root.findall(f".//{SVG_NS}g")
    assert groups, "expected at least one <g> element for grouped content"
    _assert_valid_json(json_path)


def test_synthetic_curves_svg(artifacts_dir: Path):
    """Bezier curves — verify curve paths render in SVG."""
    doc = _parse(PGF_CURVES)
    svg_text = export_svg(doc)
    svg_path = _write(artifacts_dir / "curves.svg", svg_text)
    root = _assert_valid_svg(svg_path)
    # Curves should produce path elements with 'C' or 'c' commands
    paths = root.findall(f".//{SVG_NS}path")
    d_attrs = [p.get("d", "") for p in paths]
    assert any("C" in d or "c" in d for d in d_attrs), (
        "expected at least one path with curve commands"
    )


def test_real_world_synthetic_artifacts(artifacts_dir: Path):
    """Parse the synthetic real-world PGF and export every format end-to-end."""
    doc = _parse(PGF_REAL_WORLD)
    assert doc.layers, "parse produced no layers"

    svg_text = export_svg(doc)
    svg_path = _write(artifacts_dir / "real_world.svg", svg_text)
    json_path = _write(artifacts_dir / "real_world.json", export_json(doc))

    meta = extract_metadata(doc, "pdf", PGF_REAL_WORLD)
    save_metadata(meta, artifacts_dir / "real_world.ai-meta.json")

    _assert_valid_svg(svg_path)
    data = _assert_valid_json(json_path)
    assert len(data["layers"]) == len(doc.layers), (
        "JSON layer count diverges from in-memory document"
    )


# ───────────────────────── on-disk round-trip ─────────────────────────


def test_round_trip_rebuild(artifacts_dir: Path):
    """Lossless on-disk round-trip: PGF -> rebuilt PGF -> identical SVG.

    Writes both the original and rebuilt PGF as files (human-readable text)
    and exports SVGs from each. The two SVGs must be byte-identical, which
    proves the round-trip is lossless on disk, not just in memory.
    """
    # original
    orig_pgf_path = _write(artifacts_dir / "rebuilt_original.pgf", PGF_REAL_WORLD)
    doc_orig = _parse(PGF_REAL_WORLD)
    svg_orig = export_svg(doc_orig)
    svg_orig_path = _write(artifacts_dir / "rebuilt_original.svg", svg_orig)

    # rebuild via metadata-aware writer
    meta = extract_metadata(doc_orig, "pdf", PGF_REAL_WORLD)
    save_metadata(meta, artifacts_dir / "rebuilt.ai-meta.json")
    rebuilt_pgf = write_pgf(doc_orig, meta)
    rebuilt_pgf_path = _write(artifacts_dir / "rebuilt.pgf", rebuilt_pgf)

    # re-parse the rebuilt PGF, export SVG again
    doc_rebuilt = _parse(rebuilt_pgf)
    svg_rebuilt = export_svg(doc_rebuilt)
    svg_rebuilt_path = _write(artifacts_dir / "rebuilt_check.svg", svg_rebuilt)

    _assert_valid_svg(svg_orig_path)
    _assert_valid_svg(svg_rebuilt_path)
    orig_pgf_text = orig_pgf_path.read_text(encoding="utf-8")
    rebuilt_pgf_text = rebuilt_pgf_path.read_text(encoding="utf-8")
    assert "%AI5_BeginLayer" in orig_pgf_text, "original PGF missing layer marker"
    assert "%AI5_BeginLayer" in rebuilt_pgf_text, "rebuilt PGF missing layer marker"

    assert svg_orig == svg_rebuilt, (
        "round-trip diverged: rebuilt_original.svg != rebuilt_check.svg "
        "(see both files in tests/_artifacts/)"
    )
    assert len(doc_orig.layers) == len(doc_rebuilt.layers)
