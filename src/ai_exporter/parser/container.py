"""Detect .ai file format and extract PGF PostScript data.

Supports:
- AI9+ PDF wrapper: Extract AIPrivateData streams from PieceInfo dictionary
- AI9+ EPS variant: Find %AI9_PrivateDataBegin marker, decode ASCII85, decompress
- Pre-AI9: Read PostScript directly from file
"""

from __future__ import annotations

import logging
import re
import zlib
from pathlib import Path

logger = logging.getLogger(__name__)

# Safety limits for untrusted input
MAX_FILE_BYTES = 512 * 1024 * 1024  # 512 MB
MAX_DECOMPRESS_BYTES = 256 * 1024 * 1024  # 256 MB
MAX_PRIVATE_DATA_CHUNKS = 10_000


def _safe_zlib_decompress(data: bytes, max_size: int = MAX_DECOMPRESS_BYTES) -> bytes:
    """Decompress zlib data with a size cap to prevent decompression bombs."""
    dobj = zlib.decompressobj()
    result = dobj.decompress(data, max_size)
    if dobj.unconsumed_tail:
        raise ContainerError(
            f"Decompressed data exceeds safety limit of {max_size:,} bytes"
        )
    return result


class ContainerError(Exception):
    """Raised when the container format cannot be parsed."""


class AIContainer:
    """Detects format of an .ai file and extracts the PGF PostScript source."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.format: str = "unknown"  # "pdf", "eps", "postscript"
        self._raw: bytes = b""

    def extract(self) -> str:
        """Extract PGF PostScript source from the .ai file.

        Returns the raw PostScript text ready for lexing.
        """
        file_size = self.path.stat().st_size
        if file_size > MAX_FILE_BYTES:
            raise ContainerError(
                f"File too large: {file_size:,} bytes "
                f"(limit {MAX_FILE_BYTES:,})"
            )
        self._raw = self.path.read_bytes()
        self.format = self._detect_format()

        if self.format == "pdf":
            return self._extract_from_pdf()
        elif self.format == "eps":
            return self._extract_from_eps()
        elif self.format == "postscript":
            return self._extract_from_postscript()
        else:
            raise ContainerError(f"Unknown file format for {self.path}")

    def _detect_format(self) -> str:
        """Detect whether the file is PDF-wrapped, EPS, or raw PostScript."""
        header = self._raw[:32]

        if header.startswith(b"%PDF-"):
            return "pdf"
        elif header.startswith(b"\xc5\xd0\xd3\xc6"):
            # DOS EPS binary header — skip to PS section
            return "eps"
        elif header.startswith(b"%!PS-Adobe"):
            # Could be EPS or plain PostScript
            if b"%%BoundingBox" in self._raw[:2048]:
                return "eps"
            return "postscript"
        else:
            raise ContainerError(
                f"Unrecognized file format. Expected %PDF- or %!PS-Adobe header, "
                f"got: {header[:16]!r}"
            )

    def _extract_from_pdf(self) -> str:
        """Extract AIPrivateData streams from PDF wrapper using pikepdf."""
        try:
            import pikepdf
        except ImportError as e:
            raise ContainerError(
                "pikepdf is required for PDF-wrapped .ai files. "
                "Install it with: pip install pikepdf"
            ) from e

        chunks: list[bytes] = []

        try:
            with pikepdf.open(self.path) as pdf:
                # Strategy 1: Look for AIPrivateData in page PieceInfo
                for page in pdf.pages:
                    chunks.extend(self._extract_private_data_from_page(pdf, page))

                # Strategy 2: Search all objects for AIPrivateData streams
                if not chunks:
                    chunks = self._search_all_objects_for_private_data(pdf)

                # Strategy 3: Look for AIPDFPrivateData in the catalog
                if not chunks:
                    chunks = self._extract_from_catalog(pdf)

        except pikepdf.PdfError as e:
            raise ContainerError(f"Failed to open PDF: {e}") from e

        if not chunks:
            raise ContainerError(
                "No AIPrivateData found in PDF. The file may have been saved "
                "without 'Create PDF Compatible File' and contains no embedded AI data."
            )

        # Concatenate and decode
        raw_pgf = b"".join(chunks)
        return self._decode_pgf(raw_pgf)

    def _extract_private_data_from_page(self, pdf, page) -> list[bytes]:
        """Extract AIPrivateData from a page's PieceInfo dictionary."""
        chunks = []

        try:
            piece_info = page.get("/PieceInfo")
            if piece_info is None:
                return chunks

            illustrator = piece_info.get("/Illustrator")
            if illustrator is None:
                return chunks

            private = illustrator.get("/Private")
            if private is None:
                return chunks

            # Collect AIPrivateData1, AIPrivateData2, ...
            idx = 1
            while idx <= MAX_PRIVATE_DATA_CHUNKS:
                key = f"/AIPrivateData{idx}"
                stream_ref = private.get(key)
                if stream_ref is None:
                    break
                try:
                    data = bytes(stream_ref.read_bytes())
                    chunks.append(data)
                    logger.debug(f"Extracted {key}: {len(data)} bytes")
                except Exception as e:
                    logger.warning(f"Failed to read {key}: {e}")
                idx += 1

        except Exception as e:
            logger.debug(f"PieceInfo extraction failed: {e}")

        return chunks

    def _search_all_objects_for_private_data(self, pdf) -> list[bytes]:
        """Search all PDF objects for AIPrivateData streams."""
        import pikepdf

        chunks = []
        private_data_streams: dict[int, bytes] = {}

        for objnum in pdf.objects:
            try:
                obj = pdf.get_object(objnum)
                if not isinstance(obj, pikepdf.Stream):
                    continue

                # Check stream dictionary for AI markers
                stream_dict = obj.stream_dict
                name_val = stream_dict.get("/AIPrivateData")
                if name_val is not None:
                    data = bytes(obj.read_bytes())
                    # Try to determine order from name
                    idx_match = re.search(r"(\d+)", str(name_val))
                    idx = int(idx_match.group(1)) if idx_match else objnum
                    private_data_streams[idx] = data
            except Exception as e:
                logger.debug(f"Skipping PDF object {objnum} during scan: {e}")
                continue

        if private_data_streams:
            for key in sorted(private_data_streams.keys()):
                chunks.append(private_data_streams[key])

        return chunks

    def _extract_from_catalog(self, pdf) -> list[bytes]:
        """Try extracting from document catalog's AIPDFPrivateData."""
        chunks = []
        try:
            root = pdf.Root
            names = root.get("/Names")
            if names is None:
                return chunks

            # Look for AIPDFPrivateData in various locations
            for key in ("/AIPDFPrivateData", "/AIPrivateData"):
                data_ref = names.get(key)
                if data_ref is not None:
                    try:
                        chunks.append(bytes(data_ref.read_bytes()))
                    except Exception as e:
                        logger.debug(f"Could not read {key} from catalog: {e}")
        except Exception as e:
            logger.debug(f"Catalog extraction failed: {e}")

        return chunks

    def _extract_from_eps(self) -> str:
        """Extract PGF data from an EPS file.

        For AI9+ EPS files, the private data is after %%EOF,
        marked by %AI9_PrivateDataBegin.
        """
        text = self._raw

        # Handle DOS EPS binary header
        if text[:4] == b"\xc5\xd0\xd3\xc6":
            import struct
            ps_offset = struct.unpack("<I", text[4:8])[0]
            ps_length = struct.unpack("<I", text[8:12])[0]
            text = text[ps_offset:ps_offset + ps_length]

        text_str = text.decode("latin-1", errors="replace")

        # Look for AI9+ private data section
        marker = "%AI9_PrivateDataBegin"
        marker_pos = text_str.find(marker)

        if marker_pos >= 0:
            private_section = text_str[marker_pos + len(marker):]
            end_marker = "%AI9_PrivateDataEnd"
            end_pos = private_section.find(end_marker)
            if end_pos >= 0:
                private_section = private_section[:end_pos]
            return self._decode_eps_private_data(private_section)

        # No AI9 private data — treat as plain PostScript
        return self._extract_script_section(text_str)

    def _decode_eps_private_data(self, data: str) -> str:
        """Decode AI9 EPS private data.

        Lines are prefixed with %, which must be stripped.
        Then the data may be ASCII85-encoded and zlib-compressed.
        """
        lines = data.strip().split("\n")
        stripped_lines = []
        for line in lines:
            # Strip single % prefix (but not %% which is a DSC comment)
            if line.startswith("%%"):
                continue
            elif line.startswith("%"):
                stripped_lines.append(line[1:])
            else:
                stripped_lines.append(line)

        result = "\n".join(stripped_lines)

        # Check if the result is ASCII85-encoded
        if result.strip().startswith("<~"):
            try:
                import base64
                # Strip <~ and ~> markers
                a85_data = result.strip()
                if a85_data.startswith("<~"):
                    a85_data = a85_data[2:]
                if a85_data.endswith("~>"):
                    a85_data = a85_data[:-2]
                decoded = base64.a85decode(a85_data)
                # Try zlib decompression
                try:
                    result = _safe_zlib_decompress(decoded).decode("latin-1", errors="replace")
                except zlib.error:
                    result = decoded.decode("latin-1", errors="replace")
            except Exception as e:
                logger.warning(f"ASCII85 decode failed, using raw data: {e}")

        return result

    def _extract_from_postscript(self) -> str:
        """Extract script section from pre-AI9 PostScript files."""
        text = self._raw.decode("latin-1", errors="replace")
        return self._extract_script_section(text)

    def _extract_script_section(self, text: str) -> str:
        """Extract the AI script section from raw PostScript.

        Skip prolog/procset definitions, extract from %%BeginSetup
        or the first drawing command.
        """
        # Look for the script section markers
        markers = [
            "%%EndSetup",
            "%AI5_BeginLayer",
            "%%BeginScript",
        ]

        best_pos = None
        for marker in markers:
            pos = text.find(marker)
            if pos >= 0:
                # Start from the marker line
                best_pos = pos
                break

        if best_pos is not None:
            return text[best_pos:]

        # Fallback: return everything after the prolog
        end_prolog = text.find("%%EndProlog")
        if end_prolog >= 0:
            return text[end_prolog:]

        return text

    def _decode_pgf(self, raw: bytes) -> str:
        """Decode raw PGF bytes to string.

        pikepdf handles PDF-level decompression (FlateDecode), but AI24+
        adds an additional Zstandard compression layer inside the stream.
        The data starts with ``%AI24_ZStandard_Data`` followed by raw zstd bytes.

        AI12–AI23 files may contain ``%AI12_CompressedData`` followed by
        inline zlib-compressed PostScript. This is decompressed and spliced
        back into the text.
        """
        # Check for AI24 Zstandard-compressed data
        zstd_marker = b"%AI24_ZStandard_Data"
        if raw.startswith(zstd_marker):
            return self._decode_zstandard(raw[len(zstd_marker):])

        # Check for raw zstd magic number (0xFD2FB528) anywhere in first bytes
        zstd_magic = b"\x28\xb5\x2f\xfd"
        magic_pos = raw.find(zstd_magic, 0, 64)
        if magic_pos >= 0:
            return self._decode_zstandard(raw[magic_pos:])

        # Check for zlib-compressed data
        if raw[:2] == b"\x78\x9c" or raw[:2] == b"\x78\x01" or raw[:2] == b"\x78\xda":
            try:
                decompressed = _safe_zlib_decompress(raw)
                return decompressed.decode("latin-1", errors="replace")
            except zlib.error:
                pass

        # Plain text — pikepdf already decompressed
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1", errors="replace")

        # Handle AI12 inline compressed data blocks
        return self._expand_ai12_compressed(text)

    def _expand_ai12_compressed(self, text: str) -> str:
        """Expand %AI12_CompressedData blocks inline.

        AI12–AI23 files embed zlib-compressed PostScript directly in the
        PGF stream.  The marker ``%AI12_CompressedData`` is immediately
        followed by raw zlib bytes (no newline separator).  The
        decompressed content replaces the marker + compressed bytes, and
        the ``%AI12_EndCompressedData`` trailer (if present) is removed.
        """
        marker = "%AI12_CompressedData"
        end_marker = "%AI12_EndCompressedData"

        pos = text.find(marker)
        if pos < 0:
            return text

        prefix = text[:pos]
        compressed_start = pos + len(marker)
        compressed_bytes = text[compressed_start:].encode("latin-1")

        try:
            decompressed = _safe_zlib_decompress(compressed_bytes)
            expanded = decompressed.decode("latin-1", errors="replace")
            logger.debug(
                f"AI12 compressed block: {len(compressed_bytes)} -> "
                f"{len(decompressed)} bytes"
            )
        except zlib.error as e:
            logger.warning(f"AI12 compressed data decompression failed: {e}")
            return text

        # Strip trailing end marker if present
        end_pos = expanded.find(end_marker)
        if end_pos >= 0:
            expanded = expanded[:end_pos]

        return prefix + expanded

    def _decode_zstandard(self, data: bytes) -> str:
        """Decompress Zstandard-compressed PGF data."""
        try:
            import zstandard as zstd
        except ImportError as e:
            raise ContainerError(
                "zstandard is required for AI24+ files. "
                "Install it with: pip install zstandard"
            ) from e

        try:
            dctx = zstd.ZstdDecompressor()
            decompressed = dctx.decompress(data, max_output_size=MAX_DECOMPRESS_BYTES)
            logger.debug(f"Zstandard decompressed: {len(data)} -> {len(decompressed)} bytes")
            return decompressed.decode("latin-1", errors="replace")
        except zstd.ZstdError as e:
            raise ContainerError(f"Zstandard decompression failed: {e}") from e
        except Exception as e:
            raise ContainerError(f"Failed to decode Zstandard data: {e}") from e


def extract_pgf(path: Path | str) -> str:
    """Convenience function to extract PGF source from an .ai file."""
    container = AIContainer(path)
    return container.extract()
