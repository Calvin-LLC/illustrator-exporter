"""Generate PGF PostScript from AIDocument model.

Inverse of parser.py — converts the document object model back into
PostScript operators that Adobe Illustrator can read.
"""

from __future__ import annotations

import logging
import re

from ..export.metadata import AIMetadata
from ..model.colors import (
    AIColor, CMYKColor, GradientColor, GrayColor, RGBColor, SpotColor,
)
from ..model.document import AIDocument, AILayer
from ..model.geometry import BoundingBox, PathSegment, SegmentType
from ..model.objects import (
    AICompoundPath, AIGroup, AIImage, AIObject, AIPath, AIText,
)

logger = logging.getLogger(__name__)


class PGFWriter:
    """Generate PGF PostScript from an AIDocument."""

    def __init__(
        self,
        document: AIDocument,
        metadata: AIMetadata | None = None,
    ):
        self._doc = document
        self._meta = metadata
        self._lines: list[str] = []
        self._gradient_defs_written: set[str] = set()

    def write(self) -> str:
        """Generate complete PGF PostScript string."""
        self._lines = []

        # Lossless mode: if sidecar has raw layer PGF, replay verbatim.
        # Trust is determined ONLY by the in-process `trusted` flag, which
        # is set by extract_metadata() on the sidecar it just produced.
        # load_metadata() discards the on-disk value, so a sidecar read
        # from the filesystem is never trusted (prevents PS injection via
        # crafted .ai-meta.json files).
        lossless = self._meta and self._meta.layer_pgf and self._meta.trusted
        trust_sidecar = bool(self._meta and self._meta.trusted)

        if self._meta and self._meta.prolog_data:
            if trust_sidecar:
                # Sidecar from our own extraction — replay verbatim
                self._lines.append(self._meta.prolog_data.rstrip())
            else:
                # Untrusted sidecar — validate to prevent PS injection
                self._lines.append(self._validate_ps_section(self._meta.prolog_data).rstrip())
        else:
            self._write_header()
            self._write_prolog()
            self._write_setup()

        if lossless:
            self._write_layers_raw()
        else:
            # Collect and write gradient definitions before layers
            self._collect_and_write_gradients()
            self._write_layers()

        self._write_trailer()

        # In lossless mode, raw sections already have their own line endings
        # (\r\n from the original file). Use the original line ending style
        # to avoid introducing mismatches at section boundaries.
        if lossless and self._meta and self._meta.prolog_data:
            # Detect the line ending used in the original PGF
            le = "\r\n" if "\r\n" in self._meta.prolog_data else "\n"
            return le.join(self._lines) + le
        return "\n".join(self._lines) + "\n"

    def _emit(self, line: str = ""):
        self._lines.append(line)

    @staticmethod
    def _ps_escape(s: str) -> str:
        """Escape a string for use in a PostScript parenthesized string literal.

        Escapes the PS reference-manual special chars: backslash, parens,
        and the non-printing controls ``\\n``, ``\\r``, ``\\t``, ``\\b``,
        ``\\f``. Null bytes (and other low control chars that could confuse
        line-oriented parsers) are emitted as 3-digit octal escapes.

        Without the whitespace/null escapes, a user-controlled spot color
        name or layer name containing a newline would split a PGF string
        literal across lines and let subsequent tokens be parsed as
        top-level operators.
        """
        # Order matters: escape backslash first so we don't double-escape
        # escapes we just added.
        s = s.replace("\\", "\\\\")
        s = s.replace("(", "\\(").replace(")", "\\)")
        s = s.replace("\n", "\\n").replace("\r", "\\r")
        s = s.replace("\t", "\\t").replace("\b", "\\b").replace("\f", "\\f")
        # Any remaining C0 control chars (including \x00) become octal escapes.
        out_chars: list[str] = []
        for ch in s:
            code = ord(ch)
            if code < 0x20:
                out_chars.append(f"\\{code:03o}")
            else:
                out_chars.append(ch)
        return "".join(out_chars)

    @staticmethod
    def _validate_ps_section(data: str) -> str:
        """Validate a PostScript section from a metadata sidecar.

        Only allows DSC comment lines (starting with %), empty lines,
        and known safe PGF setup directives. Strips anything else to
        prevent PostScript injection via crafted sidecar files.
        """
        safe_lines = []
        stripped_count = 0
        for line in data.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("%"):
                safe_lines.append(line)
            else:
                stripped_count += 1
        if stripped_count:
            logger.warning(
                "Stripped %d non-comment lines from sidecar prolog/trailer data",
                stripped_count,
            )
        return "\n".join(safe_lines)

    def _write_header(self):
        bbox = self._doc.bounding_box or BoundingBox(0, 0, 612, 792)
        llx = int(bbox.x)
        lly = int(bbox.y)
        urx = int(bbox.x + bbox.width)
        ury = int(bbox.y + bbox.height)

        self._emit("%!PS-Adobe-3.0")
        if self._doc.title:
            self._emit(f"%%Title: ({self._ps_escape(self._doc.title)})")
        self._emit(f"%%Creator: {self._doc.creator or 'ai-exporter'}")
        self._emit(f"%%BoundingBox: {llx} {lly} {urx} {ury}")
        self._emit(f"%%HiResBoundingBox: {bbox.x:.4f} {bbox.y:.4f} {bbox.x + bbox.width:.4f} {bbox.y + bbox.height:.4f}")

        # Document process colors
        if self._doc.color_mode == "CMYK":
            self._emit("%%DocumentProcessColors: Cyan Magenta Yellow Black")
        else:
            self._emit("%%DocumentProcessColors: Red Green Blue")

        # Custom colors
        if self._doc.spot_colors:
            names = " ".join(f"({self._ps_escape(sc.name)})" for sc in self._doc.spot_colors)
            self._emit(f"%%DocumentCustomColors: {names}")
            for sc in self._doc.spot_colors:
                self._emit(
                    f"%%CMYKCustomColor: {self._fmt(sc.cyan)} {self._fmt(sc.magenta)} "
                    f"{self._fmt(sc.yellow)} {self._fmt(sc.black)} ({self._ps_escape(sc.name)})"
                )

        # Fonts
        if self._doc.fonts_used:
            safe_fonts = [re.sub(r"[^\w\-+.]", "", f) for f in self._doc.fonts_used]
            self._emit(f"%%DocumentFonts: {' '.join(safe_fonts)}")

        # AI version info
        version = self._doc.version or "AI 14.0"
        version_num = "14.0"
        import re
        m = re.search(r"(\d+\.?\d*)", version)
        if m:
            version_num = m.group(1)
        self._emit(f"%AI5_FileFormat {version_num}")

        # Color model
        if self._doc.color_mode == "CMYK":
            self._emit("%AI9_ColorModel: 2")
        else:
            self._emit("%AI9_ColorModel: 1")

        self._emit(f"%AI5_NumLayers: {len(self._doc.layers)}")
        self._emit("%%EndComments")

    def _write_prolog(self):
        self._emit("%%BeginProlog")
        self._emit("%%EndProlog")

    def _write_setup(self):
        self._emit("%%BeginSetup")
        self._emit("%%EndSetup")

    def _collect_and_write_gradients(self):
        """Collect all gradient colors used in the document and emit definitions."""
        gradients: list[GradientColor] = []
        self._collect_gradients(self._doc, gradients)

        for grad in gradients:
            if grad.name in self._gradient_defs_written:
                continue
            self._write_gradient_def(grad)
            self._gradient_defs_written.add(grad.name)

    def _collect_gradients(self, doc: AIDocument, out: list[GradientColor]):
        """Recursively collect all GradientColor instances."""
        for layer in doc.layers:
            for obj in layer.children:
                self._collect_gradients_from_object(obj, out)

    def _collect_gradients_from_object(self, obj: AIObject, out: list[GradientColor]):
        for attr in ("fill", "stroke"):
            color = getattr(obj, attr, None)
            if isinstance(color, GradientColor):
                out.append(color)
        for attr in ("children", "subpaths"):
            for child in getattr(obj, attr, []):
                self._collect_gradients_from_object(child, out)

    def _write_gradient_def(self, grad: GradientColor):
        """Write a gradient definition block."""
        self._emit(f"%_Bd ({self._ps_escape(grad.name)}) {grad.gradient_type}")
        for stop in grad.stops:
            color = stop.color
            if isinstance(color, CMYKColor):
                self._emit(
                    f"%_{self._fmt(stop.offset * 100)} 0 "
                    f"{self._fmt(color.cyan)} {self._fmt(color.magenta)} "
                    f"{self._fmt(color.yellow)} {self._fmt(color.black)} 1 Bs"
                )
            elif isinstance(color, RGBColor):
                self._emit(
                    f"%_{self._fmt(stop.offset * 100)} 0 "
                    f"{self._fmt(color.red)} {self._fmt(color.green)} "
                    f"{self._fmt(color.blue)} 2 Bs"
                )
            elif isinstance(color, GrayColor):
                self._emit(
                    f"%_{self._fmt(stop.offset * 100)} 0 "
                    f"{self._fmt(color.gray)} 3 Bs"
                )
        self._emit("%_BD")

    def _write_layers_raw(self):
        """Replay raw PGF layer bodies from metadata sidecar (lossless mode)."""
        for entry in self._meta.layer_pgf:
            self._emit(entry["pgf"])

    def _write_layers(self):
        for i, layer in enumerate(self._doc.layers):
            self._write_layer(layer, i)

    def _write_layer(self, layer: AILayer, index: int):
        self._emit("%AI5_BeginLayer")

        visible = 1 if layer.visible else 0
        preview = 1
        enabled = 0 if layer.locked else 1
        printing = 1 if layer.printable else 0
        r, g, b = layer.color

        self._emit(
            f"{visible} {preview} {enabled} {printing} 0 0 1 0 "
            f"{r} {g} {b} 0 50 0 Lb"
        )
        self._emit(f"({self._ps_escape(layer.name)}) Ln")

        for obj in layer.children:
            self._write_object(obj)

        self._emit("LB")
        self._emit("%AI5_EndLayer--")

    def _write_object(self, obj: AIObject):
        if isinstance(obj, AIPath):
            self._write_path(obj)
        elif isinstance(obj, AIGroup):
            self._write_group(obj)
        elif isinstance(obj, AICompoundPath):
            self._write_compound_path(obj)
        elif isinstance(obj, AIText):
            self._write_text(obj)
        elif isinstance(obj, AIImage):
            self._write_image(obj)

    def _write_path(self, path: AIPath):
        # Emit color and paint style state
        self._write_color_state(
            path.fill, path.stroke, path.stroke_width,
            path.line_cap, path.line_join, path.miter_limit, path.dash,
        )

        # Emit path segments
        self._write_segments(path.segments)

        # Emit render operator
        self._write_render_op(path)

    def _write_color_state(
        self,
        fill: AIColor | None,
        stroke: AIColor | None,
        stroke_width: float,
        line_cap: int,
        line_join: int,
        miter_limit: float,
        dash: tuple[list[float], float] | None,
    ):
        # Paint style
        if stroke_width != 1.0:
            self._emit(f"{self._fmt(stroke_width)} w")
        if line_cap != 0:
            self._emit(f"{line_cap} J")
        if line_join != 0:
            self._emit(f"{line_join} j")
        if miter_limit != 10.0:
            self._emit(f"{self._fmt(miter_limit)} M")
        if dash:
            arr, offset = dash
            arr_str = " ".join(self._fmt(v) for v in arr)
            self._emit(f"[{arr_str}] {self._fmt(offset)} d")

        # Fill color
        if fill is not None:
            self._emit(self._format_color_fill(fill))

        # Stroke color
        if stroke is not None:
            self._emit(self._format_color_stroke(stroke))

    def _write_segments(self, segments: list[PathSegment]):
        for seg in segments:
            if seg.type == SegmentType.MOVETO and seg.points:
                p = seg.points[0]
                self._emit(f"{self._fmt(p.x)} {self._fmt(p.y)} m")
            elif seg.type == SegmentType.LINETO and seg.points:
                p = seg.points[0]
                op = "l" if seg.smooth else "L"
                self._emit(f"{self._fmt(p.x)} {self._fmt(p.y)} {op}")
            elif seg.type == SegmentType.CURVETO and len(seg.points) >= 3:
                p1, p2, p3 = seg.points[0], seg.points[1], seg.points[2]
                op = "c" if seg.smooth else "C"
                self._emit(
                    f"{self._fmt(p1.x)} {self._fmt(p1.y)} "
                    f"{self._fmt(p2.x)} {self._fmt(p2.y)} "
                    f"{self._fmt(p3.x)} {self._fmt(p3.y)} {op}"
                )
            elif seg.type == SegmentType.CLOSEPATH:
                # Closepath is implicit in the render op for closed paths
                pass

    def _write_render_op(self, path: AIPath):
        has_fill = path.fill is not None
        has_stroke = path.stroke is not None
        is_closed = path.closed

        if has_fill and has_stroke:
            self._emit("b" if is_closed else "B")
        elif has_fill:
            self._emit("f" if is_closed else "F")
        elif has_stroke:
            self._emit("s" if is_closed else "S")
        else:
            self._emit("n" if is_closed else "N")

    def _write_group(self, group: AIGroup):
        self._emit("u")
        if group.clipped and group.children:
            # First child is clip path
            first = group.children[0]
            if isinstance(first, AIPath) and first.clip:
                self._write_segments(first.segments)
                self._emit("W")
                self._emit("n")
                for child in group.children[1:]:
                    self._write_object(child)
            else:
                for child in group.children:
                    self._write_object(child)
        else:
            for child in group.children:
                self._write_object(child)
        self._emit("U")

    def _write_compound_path(self, compound: AICompoundPath):
        self._emit("*u")
        # Write color state once for the compound
        if compound.subpaths:
            self._write_color_state(
                compound.fill, compound.stroke, compound.stroke_width,
                0, 0, 10.0, None,
            )

        for subpath in compound.subpaths:
            self._write_segments(subpath.segments)
            # Each subpath gets its own render op
            has_fill = compound.fill is not None
            has_stroke = compound.stroke is not None
            is_closed = subpath.closed
            if has_fill and has_stroke:
                self._emit("b" if is_closed else "B")
            elif has_fill:
                self._emit("f" if is_closed else "F")
            elif has_stroke:
                self._emit("s" if is_closed else "S")
            else:
                self._emit("n" if is_closed else "N")

        self._emit("*U")

    def _write_text(self, text: AIText):
        self._emit(f"{text.text_type} To")

        # Font
        self._emit(f"({self._ps_escape(text.font)}) {self._fmt(text.size)} Tf")

        # Text path matrix
        t = text.transform
        self._emit(
            f"{self._fmt(t.a)} {self._fmt(t.b)} {self._fmt(t.c)} "
            f"{self._fmt(t.d)} {self._fmt(t.e)} {self._fmt(t.f)} Tp"
        )
        self._emit("TP")

        # Color
        if text.fill is not None:
            self._emit(self._format_color_fill(text.fill))
        if text.stroke is not None:
            self._emit(self._format_color_stroke(text.stroke))

        # Content
        self._emit(f"({self._ps_escape(text.content)}) Tx")
        self._emit("TO")

    def _write_image(self, image: AIImage):
        # Basic image placeholder — full image data encoding is complex
        self._emit(
            f"{image.width} {image.height} {image.bits_per_component} "
            f"{image.transform.a} {image.transform.b} {image.transform.c} "
            f"{image.transform.d} {image.transform.e} {image.transform.f} XI"
        )

    def _write_trailer(self):
        trust_sidecar = bool(self._meta and self._meta.trusted)
        if self._meta and self._meta.trailer_data:
            if trust_sidecar:
                self._emit(self._meta.trailer_data)
            else:
                self._emit(self._validate_ps_section(self._meta.trailer_data))
        else:
            self._emit("%%PageTrailer")
            self._emit("gsave annotatepage grestore showpage")
            self._emit("%%Trailer")
            self._emit("%%EOF")

    def _format_color_fill(self, color: AIColor) -> str:
        if isinstance(color, CMYKColor):
            return (
                f"{self._fmt(color.cyan)} {self._fmt(color.magenta)} "
                f"{self._fmt(color.yellow)} {self._fmt(color.black)} k"
            )
        elif isinstance(color, RGBColor):
            return (
                f"{self._fmt(color.red)} {self._fmt(color.green)} "
                f"{self._fmt(color.blue)} Xa"
            )
        elif isinstance(color, GrayColor):
            return f"{self._fmt(color.gray)} g"
        elif isinstance(color, SpotColor):
            return (
                f"{self._fmt(color.cyan)} {self._fmt(color.magenta)} "
                f"{self._fmt(color.yellow)} {self._fmt(color.black)} "
                f"({self._ps_escape(color.name)}) {self._fmt(1.0 - color.tint)} x"
            )
        elif isinstance(color, GradientColor):
            # Gradient fill — use first stop as fallback solid
            if color.stops:
                return self._format_color_fill(color.stops[0].color)
            return "0 0 0 1 k"
        return "0 0 0 1 k"

    def _format_color_stroke(self, color: AIColor) -> str:
        if isinstance(color, CMYKColor):
            return (
                f"{self._fmt(color.cyan)} {self._fmt(color.magenta)} "
                f"{self._fmt(color.yellow)} {self._fmt(color.black)} K"
            )
        elif isinstance(color, RGBColor):
            return (
                f"{self._fmt(color.red)} {self._fmt(color.green)} "
                f"{self._fmt(color.blue)} XA"
            )
        elif isinstance(color, GrayColor):
            return f"{self._fmt(color.gray)} G"
        elif isinstance(color, SpotColor):
            return (
                f"{self._fmt(color.cyan)} {self._fmt(color.magenta)} "
                f"{self._fmt(color.yellow)} {self._fmt(color.black)} "
                f"({self._ps_escape(color.name)}) {self._fmt(1.0 - color.tint)} X"
            )
        elif isinstance(color, GradientColor):
            if color.stops:
                return self._format_color_stroke(color.stops[0].color)
            return "0 0 0 1 K"
        return "0 0 0 1 K"

    @staticmethod
    def _fmt(value: float) -> str:
        if value == int(value):
            return str(int(value))
        return f"{value:.4f}".rstrip("0").rstrip(".")


def write_pgf(
    document: AIDocument,
    metadata: AIMetadata | None = None,
) -> str:
    """Convenience function to generate PGF PostScript from an AIDocument."""
    return PGFWriter(document, metadata).write()
