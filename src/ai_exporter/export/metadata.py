"""Metadata sidecar for round-trip .ai editing.

Captures data lost in SVG conversion (CMYK colors, spot colors,
prolog/setup sections, font declarations) so it can be restored
when rebuilding the .ai file.

For lossless round-trip, also stores raw PGF layer content so the
rebuild path can replay it verbatim instead of re-synthesizing from
the lossy SVG-derived model.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..model.document import AIDocument

logger = logging.getLogger(__name__)


@dataclass
class AIMetadata:
    """Non-graphical data from the original .ai file."""

    format: str = "pdf"
    version: str = ""
    color_mode: str = "CMYK"
    bounding_box: list[float] = field(default_factory=lambda: [0, 0, 612, 792])
    title: str = ""
    creator: str = ""
    fonts_used: list[str] = field(default_factory=list)
    spot_colors: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    prolog_data: str | None = None
    trailer_data: str | None = None
    color_hex_map: dict[str, dict] = field(default_factory=dict)
    # Lossless round-trip: raw PGF layer bodies
    layer_pgf: list[dict] = field(default_factory=list)
    pgf_hash: str = ""
    trusted: bool = False


def extract_metadata(
    document: AIDocument,
    format_type: str,
    pgf_source: str,
) -> AIMetadata:
    """Extract metadata from a parsed document and its raw PGF source."""
    meta = AIMetadata(
        format=format_type,
        version=document.version,
        color_mode=document.color_mode,
        title=document.title,
        creator=document.creator,
        fonts_used=list(document.fonts_used),
        metadata=dict(document.metadata),
    )

    if document.bounding_box:
        bb = document.bounding_box
        meta.bounding_box = [bb.x, bb.y, bb.width, bb.height]

    # Spot colors with hex lookup keys
    for sc in document.spot_colors:
        entry = {
            "name": sc.name,
            "cyan": sc.cyan,
            "magenta": sc.magenta,
            "yellow": sc.yellow,
            "black": sc.black,
        }
        meta.spot_colors.append(entry)
        meta.color_hex_map[sc.to_hex()] = entry

    # Build hex map for all document colors
    for color in document.collect_colors():
        hex_val = color.to_hex()
        if hex_val not in meta.color_hex_map:
            from ..model.colors import CMYKColor, GrayColor, SpotColor

            if isinstance(color, CMYKColor):
                meta.color_hex_map[hex_val] = {
                    "type": "cmyk",
                    "cyan": color.cyan,
                    "magenta": color.magenta,
                    "yellow": color.yellow,
                    "black": color.black,
                }
            elif isinstance(color, GrayColor):
                meta.color_hex_map[hex_val] = {
                    "type": "gray",
                    "gray": color.gray,
                }
            elif isinstance(color, SpotColor):
                meta.color_hex_map[hex_val] = {
                    "type": "spot",
                    "name": color.name,
                    "cyan": color.cyan,
                    "magenta": color.magenta,
                    "yellow": color.yellow,
                    "black": color.black,
                    "tint": color.tint,
                }

    # Extract prolog (everything before first layer)
    layer_marker = "%AI5_BeginLayer"
    layer_pos = pgf_source.find(layer_marker)
    if layer_pos > 0:
        meta.prolog_data = pgf_source[:layer_pos]

    # Extract trailer (after last layer end)
    last_layer_end = pgf_source.rfind("%AI5_EndLayer--")
    if last_layer_end > 0:
        trailer_start = last_layer_end + len("%AI5_EndLayer--")
        meta.trailer_data = pgf_source[trailer_start:].strip()

    # Lossless round-trip: extract raw PGF body for each layer
    meta.layer_pgf = _extract_layer_pgf(pgf_source, document)

    # Hash of the complete PGF source for change detection
    meta.pgf_hash = hashlib.sha256(pgf_source.encode("utf-8")).hexdigest()

    # Mark as trusted since we just extracted it ourselves
    meta.trusted = True

    return meta


def _extract_layer_pgf(pgf_source: str, document: AIDocument) -> list[dict]:
    """Extract raw PGF body for each layer from the PGF source.

    Each layer in PGF is delimited by:
        %AI5_BeginLayer
        ... layer content (Lb, Ln, objects, LB) ...
        %AI5_EndLayer--

    We capture the full text between (and including) these markers.
    """
    layers: list[dict] = []
    begin_marker = "%AI5_BeginLayer"
    end_marker = "%AI5_EndLayer--"

    pos = 0
    layer_idx = 0
    while True:
        start = pgf_source.find(begin_marker, pos)
        if start < 0:
            break
        end = pgf_source.find(end_marker, start)
        if end < 0:
            break
        end += len(end_marker)

        # Get layer name from the parsed document if available
        name = ""
        if layer_idx < len(document.layers):
            name = document.layers[layer_idx].name

        layers.append({
            "name": name,
            "pgf": pgf_source[start:end],
        })

        pos = end
        layer_idx += 1

    return layers


def save_metadata(meta: AIMetadata, output_path: Path) -> Path:
    """Write metadata sidecar as JSON."""
    data = asdict(meta)
    output_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.debug(f"Metadata saved to {output_path}")
    return output_path


MAX_SIDECAR_BYTES = 100 * 1024 * 1024


def load_metadata(meta_path: Path) -> AIMetadata:
    """Load metadata sidecar from JSON.

    The `trusted` flag in the JSON is always discarded on load — trust is
    a property of the origin channel, not of the file contents. A sidecar
    deserialized from disk is never trusted; callers must set
    `meta.trusted = True` explicitly (and only) when the sidecar was
    produced in-process by `extract_metadata`.
    """
    size = meta_path.stat().st_size
    if size > MAX_SIDECAR_BYTES:
        raise ValueError(
            f"Metadata sidecar too large: {size:,} bytes "
            f"(limit {MAX_SIDECAR_BYTES:,})"
        )
    data = json.loads(meta_path.read_text(encoding="utf-8"))
    meta = AIMetadata(**{
        k: v for k, v in data.items()
        if k in AIMetadata.__dataclass_fields__ and k != "trusted"
    })
    meta.trusted = False
    return meta
