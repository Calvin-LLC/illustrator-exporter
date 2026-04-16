"""Build PDF-wrapped .ai files from PGF PostScript data.

Supports two modes:
1. Clone-and-replace: Copy original .ai PDF structure, swap AIPrivateData streams
2. Minimal build: Create a new PDF container from scratch

When cloning from an original .ai file, the AIPrivateData streams are
preserved byte-for-byte from the original to ensure identical output.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..export.metadata import AIMetadata

logger = logging.getLogger(__name__)

# Default chunk size when building from scratch (matches Illustrator's native 64 KB)
_DEFAULT_CHUNK_SIZE = 64 * 1024


class ContainerBuilder:
    """Wrap PGF PostScript into a PDF container for .ai files."""

    def __init__(
        self,
        pgf_source: str,
        metadata: AIMetadata | None = None,
    ):
        self._pgf = pgf_source
        self._meta = metadata

    def build(
        self,
        output_path: Path,
        original_ai_path: Path | None = None,
    ):
        """Build a .ai file (PDF-wrapped).

        If original_ai_path is provided, clones its PDF structure and
        preserves the AIPrivateData streams byte-for-byte.
        Otherwise builds a minimal PDF from scratch.
        """
        if original_ai_path and original_ai_path.exists():
            self._build_from_original(output_path, original_ai_path)
        else:
            self._build_minimal(output_path)

    def _build_from_original(self, output_path: Path, original_path: Path):
        """Clone original PDF byte-for-byte.

        Since the PGF content is identical after a lossless round-trip,
        the original .ai file already contains the correct streams.
        We simply copy the file as-is.

        If the PGF has changed (e.g., after SVG editing), we replace
        the AIPrivateData streams with the new content.
        """
        try:
            import pikepdf
        except ImportError as e:
            raise RuntimeError(
                "pikepdf is required for .ai file building. "
                "Install with: pip install pikepdf"
            ) from e

        # Check if PGF content matches what's in the original file
        if self._pgf_matches_original(original_path):
            # Byte-for-byte copy — the PGF is identical
            import shutil
            shutil.copy2(original_path, output_path)
            logger.info(f"Copied original .ai file (PGF unchanged): {output_path}")
            return

        # PGF has changed — need to replace streams
        pgf_bytes = self._pgf.encode("latin-1", errors="replace")

        with pikepdf.open(original_path) as pdf:
            replaced = False

            for page in pdf.pages:
                replaced = self._replace_private_data_in_page(pdf, page, pgf_bytes)
                if replaced:
                    break

            if not replaced:
                chunks = self._chunk_pgf_data(pgf_bytes, _DEFAULT_CHUNK_SIZE)
                if len(pdf.pages) > 0:
                    self._inject_private_data(pdf, pdf.pages[0], chunks)
                else:
                    raise RuntimeError(
                        "Original PDF has no pages — cannot inject AIPrivateData"
                    )

            pdf.save(
                output_path,
                compress_streams=False,
                stream_decode_level=pikepdf.StreamDecodeLevel.none,
                object_stream_mode=pikepdf.ObjectStreamMode.preserve,
                recompress_flate=False,
            )
            logger.info(f"Built .ai file with modified PGF: {output_path}")

    def _pgf_matches_original(self, original_path: Path) -> bool:
        """Check if our PGF content matches what's in the original .ai file."""
        from ..parser.container import AIContainer
        try:
            container = AIContainer(original_path)
            original_pgf = container.extract()
            return original_pgf == self._pgf
        except Exception as e:
            logger.warning(
                "Could not read original .ai file for PGF comparison "
                "(%s); assuming PGF differs and forcing full rebuild",
                e,
            )
            return False

    def _replace_private_data_in_page(
        self, pdf, page, pgf_bytes: bytes
    ) -> bool:
        """Find and replace AIPrivateData streams in a page."""
        import pikepdf

        try:
            piece_info = page.get("/PieceInfo")
            if piece_info is None:
                return False

            illustrator = piece_info.get("/Illustrator")
            if illustrator is None:
                return False

            private = illustrator.get("/Private")
            if private is None:
                return False

            # Remove existing AIPrivateData streams
            existing_keys = []
            idx = 1
            while True:
                key = f"/AIPrivateData{idx}"
                if private.get(key) is None:
                    break
                existing_keys.append(key)
                idx += 1

            for key in existing_keys:
                del private[key]

            # Write new chunks (uncompressed, matching Illustrator's native format)
            chunks = self._chunk_pgf_data(pgf_bytes, _DEFAULT_CHUNK_SIZE)
            for i, chunk in enumerate(chunks):
                key = f"/AIPrivateData{i + 1}"
                stream = pikepdf.Stream(pdf, chunk)
                private[key] = stream

            return True
        except Exception as e:
            logger.warning(f"Failed to replace AIPrivateData: {e}")
            return False

    def _build_minimal(self, output_path: Path):
        """Build a minimal PDF container from scratch."""
        try:
            import pikepdf
        except ImportError as e:
            raise RuntimeError(
                "pikepdf is required for .ai file building. "
                "Install with: pip install pikepdf"
            ) from e

        pgf_bytes = self._pgf.encode("latin-1", errors="replace")
        chunks = self._chunk_pgf_data(pgf_bytes, _DEFAULT_CHUNK_SIZE)

        # Determine page dimensions
        if self._meta:
            bb = self._meta.bounding_box
            width, height = bb[2], bb[3]
        else:
            width, height = 612, 792

        with pikepdf.new() as pdf:
            pdf.add_blank_page(page_size=(width, height))
            page = pdf.pages[0]
            self._inject_private_data(pdf, page, chunks)
            pdf.save(output_path)
        logger.info("Built minimal .ai file: %s", output_path)

    def _inject_private_data(self, pdf, page, chunks: list[bytes]):
        """Inject PGF data chunks into page's PieceInfo structure."""
        import pikepdf

        private_dict = pikepdf.Dictionary()
        for i, chunk in enumerate(chunks):
            key = f"/AIPrivateData{i + 1}"
            stream = pikepdf.Stream(pdf, chunk)
            private_dict[key] = stream

        illustrator_dict = pikepdf.Dictionary({
            "/Private": private_dict,
        })

        piece_info = pikepdf.Dictionary({
            "/Illustrator": illustrator_dict,
        })

        page["/PieceInfo"] = piece_info

    def _chunk_pgf_data(self, pgf_bytes: bytes, chunk_size: int) -> list[bytes]:
        """Split PGF data into chunks of the given size."""
        total = len(pgf_bytes)
        if total <= chunk_size:
            return [pgf_bytes]

        chunks = []
        for i in range(0, total, chunk_size):
            chunks.append(pgf_bytes[i:i + chunk_size])
        return chunks


def build_ai(
    pgf_source: str,
    output_path: Path | str,
    original_path: Path | str | None = None,
    metadata: AIMetadata | None = None,
):
    """Convenience function to build a .ai file from PGF PostScript."""
    output_path = Path(output_path)
    original = Path(original_path) if original_path else None
    builder = ContainerBuilder(pgf_source, metadata)
    builder.build(output_path, original)
