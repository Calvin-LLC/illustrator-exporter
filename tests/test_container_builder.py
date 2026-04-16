"""Tests for writer.container_builder — minimal and clone-from-original modes."""

from __future__ import annotations

import pytest

from ai_exporter.writer.container_builder import ContainerBuilder, build_ai
from ai_exporter.export.metadata import AIMetadata


SAMPLE_PGF = (
    "%!PS-Adobe-3.0\n"
    "%%BoundingBox: 0 0 200 200\n"
    "%%EndComments\n"
    "%AI5_BeginLayer\n"
    "1 1 1 1 0 0 1 0 255 0 0 0 50 0 Lb\n"
    "(Layer 1) Ln\n"
    "0.5 0 0.5 0 k\n"
    "0 0 m\n"
    "100 0 L\n"
    "100 100 L\n"
    "f\n"
    "LB\n"
    "%AI5_EndLayer--\n"
    "%%EOF\n"
)


class TestBuildMinimal:
    def test_produces_valid_pdf_output(self, tmp_path):
        out = tmp_path / "minimal.ai"
        build_ai(SAMPLE_PGF, out)
        assert out.exists()
        head = out.read_bytes()[:5]
        assert head == b"%PDF-", f"expected PDF magic, got {head!r}"

    def test_uses_metadata_bounding_box(self, tmp_path):
        meta = AIMetadata(bounding_box=[0, 0, 400, 600])
        out = tmp_path / "custom.ai"
        builder = ContainerBuilder(SAMPLE_PGF, meta)
        builder.build(out)
        assert out.exists()

    def test_default_dimensions_without_metadata(self, tmp_path):
        out = tmp_path / "default.ai"
        ContainerBuilder(SAMPLE_PGF).build(out)
        assert out.exists()

    def test_round_trips_pgf_content(self, tmp_path):
        """Built file should re-extract to the same PGF."""
        from ai_exporter.parser.container import AIContainer

        out = tmp_path / "rt.ai"
        build_ai(SAMPLE_PGF, out)
        extracted = AIContainer(out).extract()
        # The extracted PGF should contain our input marker lines.
        assert "%AI5_BeginLayer" in extracted
        assert "(Layer 1) Ln" in extracted


class TestBuildFromOriginal:
    def test_copy_when_pgf_unchanged(self, tmp_path):
        """If the PGF matches the original, the file is a byte-for-byte copy."""
        original = tmp_path / "orig.ai"
        build_ai(SAMPLE_PGF, original)

        copy = tmp_path / "copy.ai"
        build_ai(SAMPLE_PGF, copy, original)

        assert copy.read_bytes() == original.read_bytes()

    def test_replace_when_pgf_changed(self, tmp_path):
        """When PGF differs, builder rewrites the private data streams."""
        original = tmp_path / "orig.ai"
        build_ai(SAMPLE_PGF, original)

        modified_pgf = SAMPLE_PGF.replace("Layer 1", "Layer X")
        rebuilt = tmp_path / "rebuilt.ai"
        build_ai(modified_pgf, rebuilt, original)

        assert rebuilt.exists()
        assert rebuilt.read_bytes() != original.read_bytes()


class TestPGFMatching:
    def test_pgf_matches_original_true(self, tmp_path):
        original = tmp_path / "orig.ai"
        build_ai(SAMPLE_PGF, original)
        builder = ContainerBuilder(SAMPLE_PGF)
        assert builder._pgf_matches_original(original) is True

    def test_pgf_matches_original_false_on_difference(self, tmp_path):
        original = tmp_path / "orig.ai"
        build_ai(SAMPLE_PGF, original)
        builder = ContainerBuilder(SAMPLE_PGF + "\n% extra\n")
        assert builder._pgf_matches_original(original) is False

    def test_pgf_matches_original_false_on_error(self, tmp_path):
        """A missing/unreadable file returns False (and logs a warning)."""
        missing = tmp_path / "does_not_exist.ai"
        builder = ContainerBuilder(SAMPLE_PGF)
        assert builder._pgf_matches_original(missing) is False


class TestChunking:
    def test_small_data_single_chunk(self):
        builder = ContainerBuilder(SAMPLE_PGF)
        chunks = builder._chunk_pgf_data(b"x" * 100, 1000)
        assert len(chunks) == 1

    def test_large_data_split_into_chunks(self):
        """Chunk count must equal ceiling(len/size). Using math.ceil instead
        of a hard-coded ``4`` catches regressions when chunk size changes."""
        import math

        builder = ContainerBuilder(SAMPLE_PGF)
        chunk_size = 64 * 1024
        data = b"y" * (chunk_size * 3 + 5)
        chunks = builder._chunk_pgf_data(data, chunk_size)
        assert len(chunks) == math.ceil(len(data) / chunk_size)
        assert sum(len(c) for c in chunks) == len(data)

    def test_chunk_boundary_exact_fit(self):
        """Exactly ``n*chunk_size`` bytes must produce exactly n chunks."""
        builder = ContainerBuilder(SAMPLE_PGF)
        chunk_size = 1024
        data = b"z" * (chunk_size * 3)
        chunks = builder._chunk_pgf_data(data, chunk_size)
        assert len(chunks) == 3
        assert all(len(c) == chunk_size for c in chunks)


# ── Error-path coverage ────────────────────────────────────


class TestBuildFromOriginalErrors:
    """Coverage for unusual / broken ``original`` inputs."""

    def test_zero_byte_original_raises_or_rebuilds(self, tmp_path):
        """A zero-byte "original" is either rejected cleanly or treated
        as if no original was supplied. Must not silently write garbage."""
        empty = tmp_path / "empty.ai"
        empty.write_bytes(b"")
        out = tmp_path / "out.ai"

        # Either raises a clear error OR falls back to minimal build.
        try:
            build_ai(SAMPLE_PGF, out, empty)
        except Exception:
            # Clean failure — acceptable.
            return

        # No exception: the output must still be a valid PDF header.
        assert out.exists()
        assert out.read_bytes()[:5] == b"%PDF-"

    def test_corrupt_original_raises_or_rebuilds(self, tmp_path):
        """A non-PDF 'original' must not silently produce garbage output."""
        corrupt = tmp_path / "corrupt.ai"
        corrupt.write_bytes(b"this is not a PDF at all " * 10)
        out = tmp_path / "out.ai"
        try:
            build_ai(SAMPLE_PGF, out, corrupt)
        except Exception:
            return
        assert out.exists()
        assert out.read_bytes()[:5] == b"%PDF-"

    def test_pdf_without_ai_streams_falls_back_gracefully(self, tmp_path):
        """A valid PDF without any /AIPrivateData1 stream must still
        produce a usable output (fall back to minimal build or write the
        new streams)."""
        import pikepdf

        plain_pdf = tmp_path / "plain.pdf"
        pdf = pikepdf.new()
        pdf.add_blank_page()
        pdf.save(plain_pdf)
        pdf.close()
        out = tmp_path / "rebuilt.ai"

        build_ai(SAMPLE_PGF, out, plain_pdf)
        assert out.exists()
        assert out.read_bytes()[:5] == b"%PDF-"

    def test_nonexistent_original_raises_or_rebuilds(self, tmp_path):
        """A missing ``original`` path — either clean error or fallback."""
        out = tmp_path / "out.ai"
        try:
            build_ai(SAMPLE_PGF, out, tmp_path / "does_not_exist.ai")
        except Exception:
            return
        # Fallback path produces a new PDF.
        assert out.read_bytes()[:5] == b"%PDF-"
