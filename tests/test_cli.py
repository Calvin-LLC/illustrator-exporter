"""CLI integration tests using Click's CliRunner."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from ai_exporter.cli import cli, _safe_output, _safe_stem


# ── _safe_stem / _safe_output helpers ────────────────────


class TestSafeStem:
    def test_replaces_special_chars(self):
        assert _safe_stem("hello world!") == "hello_world_"

    def test_strips_leading_dots_and_underscores(self):
        assert _safe_stem("...secret") == "secret"
        assert _safe_stem("___leading") == "leading"

    def test_falls_back_for_empty_input(self):
        assert _safe_stem("") == "unnamed"
        assert _safe_stem("___") == "unnamed"

    def test_caps_at_64_chars(self):
        assert len(_safe_stem("a" * 1000)) == 64


class TestSafeOutput:
    def test_sanitizes_traversal_stem(self, tmp_path):
        """_safe_stem replaces path chars → output stays in base."""
        result = _safe_output(tmp_path, "../../etc/passwd", ".svg")
        assert result.parent == tmp_path.resolve()
        # Dots/slashes must not survive in the final filename
        assert "/" not in result.name and "\\" not in result.name
        assert ".." not in result.name

    def test_returns_path_inside_base(self, tmp_path):
        result = _safe_output(tmp_path, "doc", ".svg")
        assert result.parent == tmp_path.resolve()
        assert result.suffix == ".svg"


# ── CLI commands via CliRunner ────────────────────────────


class TestCheckCommand:
    def test_check_succeeds(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["check"])
        assert result.exit_code == 0
        assert "OK" in result.output

    def test_check_lists_every_declared_dependency(self):
        """Each runtime dep from pyproject.toml must appear in ``check`` output.

        Previously the test only asserted ``"OK" in result.output`` which
        passed even when the CLI forgot to check ``defusedxml`` and
        ``zstandard`` (both are declared runtime deps).
        """
        runner = CliRunner()
        result = runner.invoke(cli, ["check"])
        assert result.exit_code == 0
        for dep in ("click", "pikepdf", "Pillow", "rich", "zstandard", "defusedxml"):
            assert dep in result.output, (
                f"dependency {dep!r} not mentioned in check output:\n{result.output}"
            )


class TestExtractCommand:
    """Round-trip extract on a synthetic minimal .ai file built in-process."""

    def _make_minimal_ai(self, tmp_path: Path) -> Path:
        """Build a minimal valid .ai file using ContainerBuilder."""
        from ai_exporter.writer.pgf_writer import PGFWriter
        from ai_exporter.writer.container_builder import build_ai
        from ai_exporter.model.document import AIDocument, AILayer
        from ai_exporter.model.objects import AIPath
        from ai_exporter.model.colors import CMYKColor
        from ai_exporter.model.geometry import (
            BoundingBox, PathSegment, Point, SegmentType,
        )

        path = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(100, 0)]),
                PathSegment(SegmentType.LINETO, [Point(100, 100)]),
                PathSegment(SegmentType.CLOSEPATH),
            ],
            fill=CMYKColor(0.5, 0.0, 0.5, 0.0),
            closed=True,
        )
        doc = AIDocument(
            layers=[AILayer(name="Layer 1", children=[path])],
            bounding_box=BoundingBox(0, 0, 200, 200),
            color_mode="CMYK",
        )
        pgf = PGFWriter(doc).write()
        ai_path = tmp_path / "input.ai"
        build_ai(pgf, ai_path)
        return ai_path

    def test_extract_writes_svg_and_json(self, tmp_path):
        ai_path = self._make_minimal_ai(tmp_path)
        out_dir = tmp_path / "out"

        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["extract", str(ai_path), "--output-dir", str(out_dir)],
        )

        assert result.exit_code == 0, result.output
        assert (out_dir / "input.svg").exists()
        assert (out_dir / "input.json").exists()
        assert (out_dir / "input.ai-meta.json").exists()

    def test_extract_no_metadata_flag(self, tmp_path):
        ai_path = self._make_minimal_ai(tmp_path)
        out_dir = tmp_path / "out"

        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["extract", str(ai_path), "--output-dir", str(out_dir),
             "--no-metadata"],
        )

        assert result.exit_code == 0
        assert (out_dir / "input.svg").exists()
        assert not (out_dir / "input.ai-meta.json").exists()


class TestInspectCommand:
    def test_inspect_runs_on_minimal_ai(self, tmp_path):
        from ai_exporter.writer.pgf_writer import PGFWriter
        from ai_exporter.writer.container_builder import build_ai
        from ai_exporter.model.document import AIDocument, AILayer
        from ai_exporter.model.geometry import BoundingBox

        doc = AIDocument(
            layers=[AILayer(name="L1")],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        pgf = PGFWriter(doc).write()
        ai_path = tmp_path / "tiny.ai"
        build_ai(pgf, ai_path)

        runner = CliRunner()
        result = runner.invoke(cli, ["inspect", str(ai_path)])
        assert result.exit_code == 0


class TestRebuildCommand:
    """Verify rebuild round-trip from extract → SVG edit → rebuild."""

    def test_rebuild_produces_ai_file(self, tmp_path):
        # Build a source .ai
        from ai_exporter.writer.pgf_writer import PGFWriter
        from ai_exporter.writer.container_builder import build_ai
        from ai_exporter.model.document import AIDocument, AILayer
        from ai_exporter.model.objects import AIPath
        from ai_exporter.model.colors import CMYKColor
        from ai_exporter.model.geometry import (
            BoundingBox, PathSegment, Point, SegmentType,
        )

        doc = AIDocument(
            layers=[AILayer(name="L1", children=[AIPath(
                segments=[
                    PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                    PathSegment(SegmentType.LINETO, [Point(50, 50)]),
                    PathSegment(SegmentType.CLOSEPATH),
                ],
                fill=CMYKColor(0.0, 1.0, 1.0, 0.0),
                closed=True,
            )])],
            bounding_box=BoundingBox(0, 0, 100, 100),
            color_mode="CMYK",
        )
        ai_path = tmp_path / "src.ai"
        build_ai(PGFWriter(doc).write(), ai_path)

        # Extract → produces SVG + sidecar
        out_dir = tmp_path / "out"
        runner = CliRunner()
        ext = runner.invoke(
            cli, ["extract", str(ai_path), "--output-dir", str(out_dir)],
        )
        assert ext.exit_code == 0, ext.output

        svg = out_dir / "src.svg"
        rebuilt = tmp_path / "rebuilt.ai"
        reb = runner.invoke(
            cli,
            ["rebuild", str(svg), "--output", str(rebuilt)],
        )
        assert reb.exit_code == 0, reb.output
        assert rebuilt.exists()
        assert rebuilt.stat().st_size > 0

    def test_rebuilt_ai_is_valid(self, tmp_path):
        """The rebuilt .ai must re-parse into a document with the same layers.

        Previously we only asserted ``st_size > 0``, so garbage output
        would pass. This re-parses the rebuilt file and asserts structural
        equivalence to the source.
        """
        from ai_exporter.writer.pgf_writer import PGFWriter
        from ai_exporter.writer.container_builder import build_ai
        from ai_exporter.parser.container import AIContainer
        from ai_exporter.parser.lexer import tokenize
        from ai_exporter.parser.parser import AIParser
        from ai_exporter.model.document import AIDocument, AILayer
        from ai_exporter.model.objects import AIPath
        from ai_exporter.model.colors import CMYKColor
        from ai_exporter.model.geometry import (
            BoundingBox, PathSegment, Point, SegmentType,
        )

        doc = AIDocument(
            layers=[AILayer(name="L1", children=[AIPath(
                segments=[
                    PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                    PathSegment(SegmentType.LINETO, [Point(50, 50)]),
                    PathSegment(SegmentType.CLOSEPATH),
                ],
                fill=CMYKColor(0.0, 1.0, 1.0, 0.0),
                closed=True,
            )])],
            bounding_box=BoundingBox(0, 0, 100, 100),
            color_mode="CMYK",
        )
        ai_path = tmp_path / "src.ai"
        build_ai(PGFWriter(doc).write(), ai_path)

        out_dir = tmp_path / "out"
        runner = CliRunner()
        runner.invoke(cli, ["extract", str(ai_path), "--output-dir", str(out_dir)])
        svg = out_dir / "src.svg"
        rebuilt = tmp_path / "rebuilt.ai"
        reb = runner.invoke(cli, ["rebuild", str(svg), "--output", str(rebuilt)])
        assert reb.exit_code == 0, reb.output

        pgf = AIContainer(rebuilt).extract()
        rebuilt_doc = AIParser().parse(tokenize(pgf))
        assert len(rebuilt_doc.layers) == 1
        assert rebuilt_doc.layers[0].name == "L1"


# ── Error-path and invocation-surface coverage ──────────────


class TestCLIErrorPaths:
    """Cover CLI surfaces that the happy-path tests miss."""

    def test_extract_missing_file_rejected_by_click(self, tmp_path):
        """``type=click.Path(exists=True)`` rejects non-existent inputs."""
        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["extract", str(tmp_path / "does_not_exist.ai"),
             "--output-dir", str(tmp_path / "out")],
        )
        assert result.exit_code == 2  # Click usage error

    def test_extract_invalid_format_rejected(self, tmp_path):
        """``--format bogus`` must be rejected by Click's Choice type."""
        # Create any readable file — the choice check fires before reading
        src = tmp_path / "x.bin"
        src.write_bytes(b"not-an-ai")
        runner = CliRunner()
        result = runner.invoke(
            cli, ["extract", str(src), "--format", "bogus"],
        )
        assert result.exit_code == 2
        assert "bogus" in result.output or "Invalid value" in result.output

    def test_extract_corrupt_file_exits_nonzero(self, tmp_path):
        """A file that isn't a valid .ai must yield a non-zero exit."""
        bad = tmp_path / "junk.ai"
        bad.write_bytes(b"this is not a real .ai file at all")
        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["extract", str(bad), "--output-dir", str(tmp_path / "out")],
        )
        assert result.exit_code != 0

    def test_help_lists_all_subcommands(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        for sub in ("extract", "inspect", "rebuild", "check"):
            assert sub in result.output

    def test_subcommand_help_nonempty(self):
        runner = CliRunner()
        for sub in ("extract", "inspect", "rebuild", "check"):
            result = runner.invoke(cli, [sub, "--help"])
            assert result.exit_code == 0, (
                f"{sub} --help failed: {result.output}"
            )
            assert sub in result.output.lower() or "Usage" in result.output


class TestExtractPerLayerPerObject:
    """Exercise ``--per-layer`` and ``--per-object`` output modes."""

    def _build_two_layer_ai(self, tmp_path: Path) -> Path:
        from ai_exporter.writer.pgf_writer import PGFWriter
        from ai_exporter.writer.container_builder import build_ai
        from ai_exporter.model.document import AIDocument, AILayer
        from ai_exporter.model.objects import AIPath
        from ai_exporter.model.colors import CMYKColor
        from ai_exporter.model.geometry import (
            BoundingBox, PathSegment, Point, SegmentType,
        )

        def _rect(x, y, w, h, color):
            return AIPath(
                segments=[
                    PathSegment(SegmentType.MOVETO, [Point(x, y)]),
                    PathSegment(SegmentType.LINETO, [Point(x + w, y)]),
                    PathSegment(SegmentType.LINETO, [Point(x + w, y + h)]),
                    PathSegment(SegmentType.LINETO, [Point(x, y + h)]),
                    PathSegment(SegmentType.CLOSEPATH),
                ],
                fill=color,
                closed=True,
            )

        doc = AIDocument(
            layers=[
                AILayer(name="Front", children=[_rect(0, 0, 50, 50, CMYKColor(1, 0, 0, 0))]),
                AILayer(name="Back",  children=[_rect(10, 10, 30, 30, CMYKColor(0, 1, 0, 0))]),
            ],
            bounding_box=BoundingBox(0, 0, 100, 100),
            color_mode="CMYK",
        )
        ai_path = tmp_path / "two.ai"
        build_ai(PGFWriter(doc).write(), ai_path)
        return ai_path

    def test_per_layer_writes_one_svg_per_layer(self, tmp_path):
        ai_path = self._build_two_layer_ai(tmp_path)
        out_dir = tmp_path / "out"
        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["extract", str(ai_path),
             "--output-dir", str(out_dir),
             "--format", "svg",
             "--per-layer"],
        )
        assert result.exit_code == 0, result.output
        svgs = sorted(out_dir.glob("*.svg"))
        # Two layers → at least two SVG outputs (one per layer).
        assert len(svgs) >= 2, f"expected ≥2 per-layer SVGs, got {svgs}"

    def test_per_object_writes_multiple_outputs(self, tmp_path):
        ai_path = self._build_two_layer_ai(tmp_path)
        out_dir = tmp_path / "out"
        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["extract", str(ai_path),
             "--output-dir", str(out_dir),
             "--format", "svg",
             "--per-object"],
        )
        assert result.exit_code == 0, result.output
        svgs = sorted(out_dir.glob("*.svg"))
        # Two rectangles across two layers → at least two SVG files.
        assert len(svgs) >= 2, f"expected ≥2 per-object SVGs, got {svgs}"


class TestInspectOutput:
    def test_inspect_prints_layer_and_object_counts(self, tmp_path):
        """``inspect`` must print usable fields (layers + objects), not just exit 0."""
        from ai_exporter.writer.pgf_writer import PGFWriter
        from ai_exporter.writer.container_builder import build_ai
        from ai_exporter.model.document import AIDocument, AILayer
        from ai_exporter.model.objects import AIPath
        from ai_exporter.model.colors import CMYKColor
        from ai_exporter.model.geometry import (
            BoundingBox, PathSegment, Point, SegmentType,
        )

        doc = AIDocument(
            layers=[AILayer(name="OnlyLayer", children=[AIPath(
                segments=[
                    PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                    PathSegment(SegmentType.LINETO, [Point(10, 10)]),
                    PathSegment(SegmentType.CLOSEPATH),
                ],
                fill=CMYKColor(0, 0, 0, 1),
                closed=True,
            )])],
            bounding_box=BoundingBox(0, 0, 100, 100),
        )
        ai_path = tmp_path / "x.ai"
        build_ai(PGFWriter(doc).write(), ai_path)

        runner = CliRunner()
        result = runner.invoke(cli, ["inspect", str(ai_path)])
        assert result.exit_code == 0
        # Must mention layer count and object count (labels from _parse_file)
        assert "Layers" in result.output or "layers" in result.output.lower()
        assert "Objects" in result.output or "objects" in result.output.lower()
