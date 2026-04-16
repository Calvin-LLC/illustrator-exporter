"""Export AI document model to SVG with full color accuracy.

Handles coordinate system conversion (AI bottom-left → SVG top-left),
gradient definitions, clip paths, and all object types.
"""

from __future__ import annotations

import logging
import re
from xml.etree.ElementTree import Element, SubElement, tostring
from defusedxml.minidom import parseString

from ..model.colors import (
    AIColor, GradientColor,
)
from ..model.document import AIDocument, AILayer
from ..model.geometry import BoundingBox
from ..model.objects import (
    AICompoundPath, AIGroup, AIImage, AIPath, AIText,
)

logger = logging.getLogger(__name__)

# Security limit for nested SVG element depth during export
MAX_SVG_DEPTH = 200


def _color_to_hex(color: AIColor | None) -> str | None:
    """Convert an AIColor to a CSS hex color string."""
    if color is None:
        return None
    return color.to_hex()


class SVGExporter:
    """Convert an AIDocument to SVG."""

    def __init__(self, document: AIDocument):
        self.document = document
        self._defs: list[Element] = []
        self._clip_counter = 0
        self._gradient_counter = 0
        self._id_counter = 0

    def export(self) -> str:
        """Export the document to an SVG string."""
        bbox = self.document.bounding_box
        if bbox is None:
            bbox = BoundingBox(0, 0, 612, 792)  # Default letter size

        svg = Element("svg")
        svg.set("xmlns", "http://www.w3.org/2000/svg")
        svg.set("xmlns:xlink", "http://www.w3.org/1999/xlink")
        svg.set("viewBox", f"{bbox.x} {bbox.y} {bbox.width} {bbox.height}")
        svg.set("width", f"{bbox.width}")
        svg.set("height", f"{bbox.height}")
        svg.set("version", "1.1")

        # Defs section for gradients, clip paths, etc.
        defs_el = SubElement(svg, "defs")

        # Root group with Y-axis flip (AI uses bottom-left origin)
        root_g = SubElement(svg, "g")
        root_g.set("transform", f"translate(0,{bbox.y + bbox.height + bbox.y}) scale(1,-1)")

        # Export layers
        for layer in self.document.layers:
            layer_el = self._export_layer(layer, defs_el)
            root_g.append(layer_el)

        # Add collected defs
        for d in self._defs:
            defs_el.append(d)

        # Remove empty defs
        if len(defs_el) == 0:
            svg.remove(defs_el)

        return self._serialize(svg)

    def _export_layer(self, layer: AILayer, defs_el: Element) -> Element:
        """Export a layer as an SVG <g> element."""
        g = Element("g")
        g.set("id", self._sanitize_id(layer.name))
        if not layer.visible:
            g.set("visibility", "hidden")

        for obj in layer.children:
            el = self._export_object(obj, defs_el)
            if el is not None:
                g.append(el)

        return g

    def _export_object(self, obj, defs_el: Element, depth: int = 0) -> Element | None:
        """Export any AI object to its SVG representation."""
        if depth > MAX_SVG_DEPTH:
            logger.warning("SVG export nesting depth limit (%d) exceeded; truncating", MAX_SVG_DEPTH)
            return None
        if isinstance(obj, AIPath):
            return self._export_path(obj, defs_el)
        elif isinstance(obj, AIGroup):
            return self._export_group(obj, defs_el, depth + 1)
        elif isinstance(obj, AICompoundPath):
            return self._export_compound_path(obj, defs_el)
        elif isinstance(obj, AIText):
            return self._export_text(obj)
        elif isinstance(obj, AIImage):
            return self._export_image(obj)
        return None

    def _export_path(self, path: AIPath, defs_el: Element) -> Element | None:
        """Export an AIPath to an SVG <path> element."""
        d = self._segments_to_d(path.segments)
        if not d:
            return None

        el = Element("path")
        el.set("d", d)

        # Fill
        fill_color = self._resolve_color(path.fill, defs_el)
        if path.fill is None:
            el.set("fill", "none")
        else:
            el.set("fill", fill_color)

        # Stroke
        if path.stroke is not None:
            stroke_color = self._resolve_color(path.stroke, defs_el)
            el.set("stroke", stroke_color)
            if path.stroke_width != 1.0:
                el.set("stroke-width", self._fmt(path.stroke_width))
            if path.line_cap != 0:
                el.set("stroke-linecap", ["butt", "round", "square"][path.line_cap])
            if path.line_join != 0:
                el.set("stroke-linejoin", ["miter", "round", "bevel"][path.line_join])
            if path.miter_limit != 10.0:
                el.set("stroke-miterlimit", self._fmt(path.miter_limit))
            if path.dash:
                arr, offset = path.dash
                el.set("stroke-dasharray", " ".join(self._fmt(v) for v in arr))
                if offset:
                    el.set("stroke-dashoffset", self._fmt(offset))
        else:
            el.set("stroke", "none")

        return el

    def _export_group(self, group: AIGroup, defs_el: Element, depth: int = 0) -> Element:
        """Export an AIGroup to an SVG <g> element."""
        g = Element("g")
        if group.name:
            g.set("id", self._sanitize_id(group.name))

        # Handle clipping
        if group.clipped and group.children:
            # First child is the clip path
            clip_id = f"clip-{self._clip_counter}"
            self._clip_counter += 1
            clip_el = Element("clipPath")
            clip_el.set("id", clip_id)

            first_child = group.children[0]
            if isinstance(first_child, AIPath):
                clip_path_el = Element("path")
                clip_path_el.set("d", self._segments_to_d(first_child.segments))
                clip_el.append(clip_path_el)
                self._defs.append(clip_el)
                g.set("clip-path", f"url(#{clip_id})")
                # Export remaining children
                for obj in group.children[1:]:
                    el = self._export_object(obj, defs_el, depth)
                    if el is not None:
                        g.append(el)
                return g

        for obj in group.children:
            el = self._export_object(obj, defs_el, depth)
            if el is not None:
                g.append(el)

        return g

    def _export_compound_path(self, compound: AICompoundPath, defs_el: Element) -> Element | None:
        """Export an AICompoundPath as a single <path> with multiple subpaths."""
        all_d = []
        for subpath in compound.subpaths:
            d = self._segments_to_d(subpath.segments)
            if d:
                all_d.append(d)

        if not all_d:
            return None

        el = Element("path")
        el.set("d", " ".join(all_d))
        el.set("fill-rule", "evenodd")

        fill_color = self._resolve_color(compound.fill, defs_el)
        if compound.fill is None:
            el.set("fill", "none")
        else:
            el.set("fill", fill_color)

        if compound.stroke is not None:
            el.set("stroke", self._resolve_color(compound.stroke, defs_el))
            if compound.stroke_width != 1.0:
                el.set("stroke-width", self._fmt(compound.stroke_width))
        else:
            el.set("stroke", "none")

        return el

    def _export_text(self, text: AIText) -> Element | None:
        """Export an AIText to an SVG <text> element."""
        if not text.content:
            return None

        el = Element("text")
        el.set("font-family", self._safe_font_name(text.font))
        el.set("font-size", self._fmt(text.size))

        # Apply transform (with Y-axis consideration)
        if not text.transform.is_identity():
            el.set("transform", text.transform.svg_transform())

        if text.fill is not None:
            el.set("fill", text.fill.to_hex())
        if text.stroke is not None:
            el.set("stroke", text.stroke.to_hex())

        el.text = text.content
        return el

    def _export_image(self, image: AIImage) -> Element | None:
        """Export an AIImage as an SVG <image> element."""
        if not image.data:
            # Placeholder for images without data
            el = Element("rect")
            el.set("x", self._fmt(image.transform.e))
            el.set("y", self._fmt(image.transform.f))
            el.set("width", str(image.width))
            el.set("height", str(image.height))
            el.set("fill", "#cccccc")
            el.set("stroke", "#999999")
            return el

        import base64
        el = Element("image")
        el.set("x", self._fmt(image.transform.e))
        el.set("y", self._fmt(image.transform.f))
        el.set("width", str(image.width))
        el.set("height", str(image.height))
        if not image.transform.is_identity():
            el.set("transform", image.transform.svg_transform())

        # Encode image data as base64 PNG
        encoded = base64.b64encode(image.data).decode("ascii")
        el.set("href", f"data:image/png;base64,{encoded}")

        return el

    def _segments_to_d(self, segments: list) -> str:
        """Convert path segments to SVG path data string."""
        parts = []
        for seg in segments:
            parts.append(seg.svg_command())
        return " ".join(parts)

    def _resolve_color(self, color: AIColor | None, defs_el: Element) -> str:
        """Resolve a color to a CSS value, creating gradient defs if needed."""
        if color is None:
            return "none"

        if isinstance(color, GradientColor):
            return self._create_gradient_def(color, defs_el)

        return color.to_hex()

    def _create_gradient_def(self, gradient: GradientColor, defs_el: Element) -> str:
        """Create an SVG gradient definition and return a url() reference."""
        grad_id = f"gradient-{self._gradient_counter}"
        self._gradient_counter += 1

        if gradient.gradient_type == 0:
            el = Element("linearGradient")
        else:
            el = Element("radialGradient")

        el.set("id", grad_id)

        if not gradient.transform.is_identity():
            el.set("gradientTransform", gradient.transform.svg_transform())

        for stop in gradient.stops:
            stop_el = SubElement(el, "stop")
            stop_el.set("offset", f"{stop.offset:.3f}")
            stop_el.set("stop-color", stop.color.to_hex())

        self._defs.append(el)
        return f"url(#{grad_id})"

    @staticmethod
    def _safe_font_name(font: str) -> str:
        """Strip non-printable and non-ASCII chars from font names.

        Defends against control-character / Unicode-look-alike injection
        in the font-family attribute, which is set from an untrusted
        PostScript token.
        """
        if not font:
            return "Helvetica"
        cleaned = re.sub(r"[^\x20-\x7E]", "", font)[:128]
        return cleaned or "Helvetica"

    @staticmethod
    def _sanitize_id(name: str) -> str:
        """Sanitize a name for use as an SVG id attribute."""
        # Replace spaces and special chars with hyphens
        sanitized = ""
        for ch in name:
            if ch.isalnum() or ch in "-_":
                sanitized += ch
            else:
                sanitized += "-"
        return sanitized or "unnamed"

    @staticmethod
    def _fmt(value: float) -> str:
        """Format a float for SVG output — remove trailing zeros."""
        if value == int(value):
            return str(int(value))
        return f"{value:.4f}".rstrip("0").rstrip(".")

    def _serialize(self, svg: Element) -> str:
        """Serialize SVG element to a formatted XML string."""
        raw = tostring(svg, encoding="unicode")
        try:
            dom = parseString(raw)
            return dom.toprettyxml(indent="  ", encoding=None)
        except Exception as e:
            logger.warning(f"SVG pretty-print failed, returning raw output: {e}")
            return f'<?xml version="1.0" encoding="UTF-8"?>\n{raw}'


def export_svg(document: AIDocument) -> str:
    """Convenience function to export an AIDocument to SVG."""
    return SVGExporter(document).export()
