"""Tests for the container parser."""

from __future__ import annotations

import zlib

import pytest

from ai_exporter.parser import container as container_mod
from ai_exporter.parser.container import (
    AIContainer,
    ContainerError,
    MAX_DECOMPRESS_BYTES,
    _safe_zlib_decompress,
)


class TestFormatDetection:
    def test_detect_postscript(self, tmp_path):
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(b"%!PS-Adobe-3.0\n%%EndComments\n0 0 m 100 100 L S\n")
        container = AIContainer(ai_file)
        container._raw = ai_file.read_bytes()
        assert container._detect_format() == "postscript"

    def test_detect_eps(self, tmp_path):
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 100\n")
        container = AIContainer(ai_file)
        container._raw = ai_file.read_bytes()
        assert container._detect_format() == "eps"

    def test_detect_pdf(self, tmp_path):
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(b"%PDF-1.5\n")
        container = AIContainer(ai_file)
        container._raw = ai_file.read_bytes()
        assert container._detect_format() == "pdf"

    def test_unknown_format(self, tmp_path):
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(b"NOTAVALIDFORMAT\n")
        container = AIContainer(ai_file)
        container._raw = ai_file.read_bytes()
        with pytest.raises(ContainerError):
            container._detect_format()


class TestPostScriptExtraction:
    def test_extract_postscript(self, tmp_path):
        content = b"%!PS-Adobe-3.0\n%%EndProlog\n%%BeginSetup\n%%EndSetup\n0 0 m 100 100 L S\n"
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(content)
        container = AIContainer(ai_file)
        pgf = container.extract()
        assert "m" in pgf
        assert "100" in pgf

    def test_extract_with_layer_marker(self, tmp_path):
        content = b"%!PS-Adobe-3.0\n%%EndProlog\n%AI5_BeginLayer\n0 0 m 100 100 L S\n"
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(content)
        container = AIContainer(ai_file)
        pgf = container.extract()
        assert "%AI5_BeginLayer" in pgf


class TestEPSExtraction:
    def test_extract_eps_with_ai9_private_data(self, tmp_path):
        content = (
            b"%!PS-Adobe-3.0 EPSF-3.0\n"
            b"%%BoundingBox: 0 0 100 100\n"
            b"%%EndComments\n"
            b"showpage\n"
            b"%%EOF\n"
            b"%AI9_PrivateDataBegin\n"
            b"%0 0 m\n"
            b"%100 100 L\n"
            b"%S\n"
            b"%AI9_PrivateDataEnd\n"
        )
        ai_file = tmp_path / "test.ai"
        ai_file.write_bytes(content)
        container = AIContainer(ai_file)
        pgf = container.extract()
        assert "0 0 m" in pgf
        assert "100 100 L" in pgf


# ── End-to-end ``extract()`` via the public API ─────────────


class TestExtractPublicAPI:
    """The legacy format-detection tests mutated ``container._raw`` directly
    and called ``_detect_format``; the public ``extract()`` pipeline had no
    coverage. These tests exercise it end-to-end for plain PostScript and
    EPS inputs."""

    def test_extract_public_api_postscript(self, tmp_path):
        content = (
            b"%!PS-Adobe-3.0\n"
            b"%%EndComments\n"
            b"%%EndSetup\n"
            b"0 0 m 100 100 L S\n"
        )
        ai_file = tmp_path / "plain.ai"
        ai_file.write_bytes(content)
        container = AIContainer(ai_file)
        pgf = container.extract()
        assert container.format == "postscript"
        # Assert content is actually the script section after setup.
        assert "0 0 m" in pgf
        assert pgf.lstrip().startswith(("%%EndSetup", "%AI5_BeginLayer"))

    def test_extract_public_api_eps(self, tmp_path):
        content = (
            b"%!PS-Adobe-3.0 EPSF-3.0\n"
            b"%%BoundingBox: 0 0 100 100\n"
            b"%%EndComments\n"
            b"0 0 m 10 10 L S\n"
        )
        ai_file = tmp_path / "plain.eps"
        ai_file.write_bytes(content)
        container = AIContainer(ai_file)
        pgf = container.extract()
        assert container.format == "eps"
        assert "0 0 m" in pgf


# ── Safety guards: file size, decompression bomb ────────────


class TestSafetyGuards:
    def test_oversized_file_rejected(self, tmp_path, monkeypatch):
        """Files above ``MAX_FILE_BYTES`` must raise ``ContainerError``."""
        monkeypatch.setattr(container_mod, "MAX_FILE_BYTES", 16)
        # Any file larger than 16 bytes will trip the guard.
        ai_file = tmp_path / "too_big.ai"
        ai_file.write_bytes(b"%!PS-Adobe-3.0\n%%EndComments\n0 0 m\n")
        container = AIContainer(ai_file)
        with pytest.raises(ContainerError, match="too large"):
            container.extract()

    def test_safe_zlib_decompress_bomb_guard(self):
        """Decompressing past ``max_size`` must raise ``ContainerError``.

        A deflated payload that expands to more than the cap trips the
        guard via pending ``unconsumed_tail``.
        """
        big = b"A" * (1024 * 1024)  # 1 MB uncompressed
        compressed = zlib.compress(big)
        with pytest.raises(ContainerError, match="safety limit"):
            _safe_zlib_decompress(compressed, max_size=1024)  # 1 KB cap

    def test_safe_zlib_decompress_under_cap(self):
        """Decompression succeeds when output stays within the cap."""
        payload = b"hello world" * 10
        compressed = zlib.compress(payload)
        out = _safe_zlib_decompress(compressed, max_size=1024)
        assert out == payload


# ── ``_decode_pgf`` branch coverage ─────────────────────────


class TestDecodePGFBranches:
    def test_decode_pgf_plain_text(self, tmp_path):
        """Non-compressed input passes through to string decode."""
        container = AIContainer(tmp_path / "x.ai")  # path unused here
        raw = b"%!PS-Adobe-3.0\n0 0 m\n"
        assert "0 0 m" in container._decode_pgf(raw)

    def test_decode_pgf_zlib_compressed(self, tmp_path):
        """A zlib-magic-header payload is decompressed transparently."""
        container = AIContainer(tmp_path / "x.ai")
        payload = b"%!PS-Adobe-3.0\n0 0 m 100 100 L S\n"
        compressed = zlib.compress(payload)
        # zlib.compress produces the 0x78 0x9c header by default.
        assert compressed[:2] in (b"\x78\x9c", b"\x78\x01", b"\x78\xda")
        decoded = container._decode_pgf(compressed)
        assert "0 0 m 100 100 L S" in decoded

    def test_expand_ai12_compressed_block(self, tmp_path):
        """``%AI12_CompressedData`` marker → inline decompression."""
        container = AIContainer(tmp_path / "x.ai")
        inner = b"secret-ps-content"
        compressed = zlib.compress(inner)
        # The method takes a str; we decode compressed bytes as latin-1
        # just like ``_decode_pgf`` does.
        text = "prefix\n%AI12_CompressedData" + compressed.decode("latin-1")
        expanded = container._expand_ai12_compressed(text)
        assert "secret-ps-content" in expanded
        assert "%AI12_CompressedData" not in expanded
        assert expanded.startswith("prefix\n")


# ── Format-detection boundary ───────────────────────────────


class TestDetectFormatBoundary:
    def test_postscript_without_early_boundingbox_is_postscript(self, tmp_path):
        """``%%BoundingBox`` past the 2 KB scan window → classify as ps,
        not eps. Catches off-by-one regressions in the scan window size."""
        # Build a file where BoundingBox is far past byte 2048.
        header = b"%!PS-Adobe-3.0\n"
        padding = b"% " + b"x" * 2100 + b"\n"
        late_bbox = b"%%BoundingBox: 0 0 100 100\n"
        content = header + padding + late_bbox
        ai_file = tmp_path / "late_bbox.ai"
        ai_file.write_bytes(content)

        container = AIContainer(ai_file)
        container._raw = ai_file.read_bytes()
        assert container._detect_format() == "postscript"

    def test_postscript_with_early_boundingbox_is_eps(self, tmp_path):
        """Same header but BoundingBox inside the 2 KB scan window → eps."""
        content = (
            b"%!PS-Adobe-3.0\n"
            b"%%BoundingBox: 0 0 100 100\n"
            b"%%EndComments\n"
        )
        ai_file = tmp_path / "early_bbox.ai"
        ai_file.write_bytes(content)

        container = AIContainer(ai_file)
        container._raw = ai_file.read_bytes()
        assert container._detect_format() == "eps"
