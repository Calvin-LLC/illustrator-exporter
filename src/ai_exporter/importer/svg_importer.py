"""Import SVG files back into AIDocument model.

Inverse of the SVGExporter — parses SVG elements and reconstructs
the AI document model, optionally using a metadata sidecar to
recover CMYK/spot colors and other lost data.
"""

from __future__ import annotations

import base64
import logging
import re
from pathlib import Path
from defusedxml.ElementTree import parse as parse_xml
from xml.etree.ElementTree import Element

from ..export.metadata import AIMetadata, load_metadata
from ..model.colors import (
    AIColor, CMYKColor, GradientColor, GradientStop,
    GrayColor, RGBColor, SpotColor,
)
from ..model.document import AIDocument, AILayer
from ..model.geometry import BoundingBox, Matrix, PathSegment, Point, SegmentType
from ..model.objects import (
    AICompoundPath, AIGroup, AIImage, AIObject, AIPath, AIText,
)
from .svg_path_parser import parse_svg_path

logger = logging.getLogger(__name__)

# Security limit for nested SVG element depth
MAX_SVG_DEPTH = 200

# Maximum decoded size for embedded base64 images (50 MB)
MAX_EMBEDDED_IMAGE_BYTES = 50 * 1024 * 1024

# SVG namespace
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

# Map for ns-prefixed tag matching
_NS_MAP = {
    "svg": SVG_NS,
    "xlink": XLINK_NS,
}


def _tag(ns: str, local: str) -> str:
    """Build a namespaced tag string for ElementTree."""
    return f"{{{_NS_MAP.get(ns, ns)}}}{local}"


def _strip_ns(tag: str) -> str:
    """Strip namespace from a tag to get local name."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


# Named CSS colors (subset most commonly used in SVG)
_CSS_COLORS: dict[str, str] = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000",
    "green": "#008000", "blue": "#0000ff", "yellow": "#ffff00",
    "cyan": "#00ffff", "magenta": "#ff00ff", "orange": "#ffa500",
    "gray": "#808080", "grey": "#808080", "none": "",
}


class SVGImporter:
    """Convert an SVG file back into an AIDocument."""

    def __init__(self, metadata: AIMetadata | None = None):
        self._meta = metadata
        self._gradient_defs: dict[str, GradientColor] = {}
        self._clip_defs: dict[str, list[PathSegment]] = {}
        self._bbox: BoundingBox | None = None
        self._flip_y: float = 0.0  # Y-axis flip offset

    def import_svg(self, svg_path: Path) -> AIDocument:
        """Parse an SVG file into an AIDocument."""
        tree = parse_xml(svg_path)
        root = tree.getroot()
        return self._parse_svg(root)

    def import_svg_string(self, svg_string: str) -> AIDocument:
        """Parse an SVG string into an AIDocument."""
        from defusedxml.ElementTree import fromstring
        root = fromstring(svg_string)
        return self._parse_svg(root)

    def _parse_svg(self, root: Element) -> AIDocument:
        """Parse the root <svg> element."""
        # Extract viewBox for bounding box
        viewbox = root.get("viewBox")
        if viewbox:
            parts = [float(v) for v in viewbox.split()]
            if len(parts) == 4:
                self._bbox = BoundingBox(parts[0], parts[1], parts[2], parts[3])

        if self._bbox is None:
            w = float(root.get("width", "612"))
            h = float(root.get("height", "792"))
            self._bbox = BoundingBox(0, 0, w, h)

        # Parse <defs>
        for defs_el in root.iter(_tag("svg", "defs")):
            self._parse_defs(defs_el)
        # Also check non-namespaced defs
        for defs_el in root.iter("defs"):
            self._parse_defs(defs_el)

        # Detect coordinate flip from the root <g>
        self._detect_coordinate_flip(root)

        # Build document
        doc = AIDocument(bounding_box=self._bbox)

        if self._meta:
            doc.version = self._meta.version
            doc.color_mode = self._meta.color_mode
            doc.title = self._meta.title
            doc.creator = self._meta.creator
            doc.fonts_used = list(self._meta.fonts_used)
            doc.metadata = dict(self._meta.metadata)
            # Don't copy spot colors from metadata here — we'll collect
            # only the ones actually used in the imported SVG below.

        # Find the root content group (which has the flip transform)
        content_root = self._find_content_root(root)

        # Parse layers from top-level <g> elements
        layer_groups = list(content_root)
        has_layers = False
        loose_elements: list[Element] = []
        for child in layer_groups:
            local = _strip_ns(child.tag)
            if local == "g" and child.get("id"):
                layer = self._parse_layer(child)
                if layer.children:
                    doc.layers.append(layer)
                    has_layers = True
            elif local != "defs":
                loose_elements.append(child)

        if has_layers and loose_elements:
            # Loose elements outside layer groups — add to last layer
            # or create a new one
            target_layer = doc.layers[-1] if doc.layers else AILayer(name="Layer 1")
            for child in loose_elements:
                obj = self._parse_element(child, depth=0)
                if obj is not None:
                    target_layer.children.append(obj)
            if target_layer not in doc.layers and target_layer.children:
                doc.layers.append(target_layer)

        if not has_layers:
            # No layer groups found — treat all elements as one layer
            default_layer = AILayer(name="Layer 1")
            for child in content_root:
                local = _strip_ns(child.tag)
                if local == "defs":
                    continue
                obj = self._parse_element(child, depth=0)
                if obj is not None:
                    default_layer.children.append(obj)
            if default_layer.children:
                doc.layers.append(default_layer)

        # Collect spot colors actually used in the imported document
        self._collect_used_spot_colors(doc)

        return doc

    def _collect_used_spot_colors(self, doc: AIDocument):
        """Populate doc.spot_colors with only the spot colors actually used."""
        seen: set[str] = set()
        for color in doc.collect_colors():
            if isinstance(color, SpotColor) and color.name not in seen:
                doc.spot_colors.append(
                    SpotColor(
                        name=color.name,
                        cyan=color.cyan,
                        magenta=color.magenta,
                        yellow=color.yellow,
                        black=color.black,
                    )
                )
                seen.add(color.name)

    def _detect_coordinate_flip(self, root: Element):
        """Detect Y-axis flip from root <g> transform.

        The SVG exporter writes: translate(0, bbox.y + bbox.height + bbox.y) scale(1,-1)
        """
        if self._bbox:
            self._flip_y = self._bbox.y + self._bbox.height + self._bbox.y

    def _find_content_root(self, root: Element) -> Element:
        """Find the root content group (with the Y-flip transform)."""
        for child in root:
            local = _strip_ns(child.tag)
            if local == "g":
                transform = child.get("transform", "")
                if "scale(1,-1)" in transform or "scale(1, -1)" in transform:
                    return child
        return root

    def _parse_defs(self, defs_el: Element):
        """Parse gradient and clipPath definitions from <defs>."""
        for child in defs_el:
            local = _strip_ns(child.tag)
            if local == "linearGradient":
                self._parse_gradient_def(child, 0)
            elif local == "radialGradient":
                self._parse_gradient_def(child, 1)
            elif local == "clipPath":
                self._parse_clip_def(child)

    def _parse_gradient_def(self, el: Element, gradient_type: int):
        """Parse a gradient definition."""
        grad_id = el.get("id", "")
        if not grad_id:
            return

        transform = Matrix.identity()
        transform_str = el.get("gradientTransform")
        if transform_str:
            transform = Matrix.from_svg_transform(transform_str)

        stops: list[GradientStop] = []
        for child in el:
            local = _strip_ns(child.tag)
            if local == "stop":
                offset = float(child.get("offset", "0"))
                stop_color_str = child.get("stop-color", "#000000")
                color = self._parse_solid_color(stop_color_str)
                if color is None:
                    color = RGBColor(0, 0, 0)
                stops.append(GradientStop(offset=offset, color=color))

        gradient = GradientColor(
            name=grad_id,
            gradient_type=gradient_type,
            stops=stops,
            transform=transform,
        )
        self._gradient_defs[grad_id] = gradient

    def _parse_clip_def(self, el: Element):
        """Parse a clipPath definition."""
        clip_id = el.get("id", "")
        if not clip_id:
            return

        for child in el:
            local = _strip_ns(child.tag)
            if local == "path":
                d = child.get("d", "")
                if d:
                    subpaths = parse_svg_path(d)
                    if subpaths:
                        self._clip_defs[clip_id] = subpaths[0]

    def _parse_layer(self, g_el: Element) -> AILayer:
        """Parse a top-level <g> as a layer."""
        layer_id = g_el.get("id", "Layer 1")
        # Reverse sanitization: hyphens back to spaces
        layer_name = layer_id.replace("-", " ")
        visible = g_el.get("visibility") != "hidden"

        layer = AILayer(name=layer_name, visible=visible)

        for child in g_el:
            obj = self._parse_element(child, depth=0)
            if obj is not None:
                layer.children.append(obj)

        return layer

    def _parse_element(self, el: Element, depth: int = 0) -> AIObject | None:
        """Parse any SVG element into an AI object."""
        if depth > MAX_SVG_DEPTH:
            logger.warning("SVG nesting depth limit (%d) exceeded; truncating", MAX_SVG_DEPTH)
            return None
        local = _strip_ns(el.tag)

        if local == "path":
            return self._parse_path(el)
        elif local == "g":
            return self._parse_group(el, depth + 1)
        elif local == "text":
            return self._parse_text(el)
        elif local == "image":
            return self._parse_image(el)
        elif local == "rect":
            return self._parse_rect(el)
        elif local == "circle" or local == "ellipse":
            return self._parse_ellipse(el)
        elif local == "line":
            return self._parse_line(el)
        elif local == "polygon" or local == "polyline":
            return self._parse_polyline(el, closed=(local == "polygon"))

        return None

    def _parse_path(self, el: Element) -> AIPath | AICompoundPath | None:
        """Parse <path d="..."> into AIPath or AICompoundPath."""
        d = el.get("d", "")
        if not d:
            return None

        subpaths = parse_svg_path(d)
        if not subpaths:
            return None

        fill = self._parse_color(el.get("fill"))
        stroke = self._parse_color(el.get("stroke"))
        stroke_width = float(el.get("stroke-width", "1"))
        line_cap = _parse_linecap(el.get("stroke-linecap", "butt"))
        line_join = _parse_linejoin(el.get("stroke-linejoin", "miter"))
        miter_limit = float(el.get("stroke-miterlimit", "10"))
        dash = _parse_dasharray(
            el.get("stroke-dasharray"),
            el.get("stroke-dashoffset"),
        )
        fill_rule = el.get("fill-rule", "")

        # If fill is explicitly "none" in the SVG
        fill_none = el.get("fill") == "none"
        stroke_none = el.get("stroke") == "none"

        # Compound path: multiple subpaths with evenodd fill-rule
        if len(subpaths) > 1 and fill_rule == "evenodd":
            paths = []
            for sp in subpaths:
                paths.append(AIPath(
                    segments=sp,
                    closed=_has_closepath(sp),
                ))
            return AICompoundPath(
                subpaths=paths,
                fill=None if fill_none else fill,
                stroke=None if stroke_none else stroke,
                stroke_width=stroke_width,
            )

        # Single or non-compound multi-subpath: use first subpath
        # (merge all subpaths into one segment list)
        all_segments: list[PathSegment] = []
        for sp in subpaths:
            all_segments.extend(sp)

        return AIPath(
            segments=all_segments,
            fill=None if fill_none else fill,
            stroke=None if stroke_none else stroke,
            stroke_width=stroke_width,
            line_cap=line_cap,
            line_join=line_join,
            miter_limit=miter_limit,
            dash=dash,
            closed=_has_closepath(all_segments),
        )

    def _parse_group(self, g_el: Element, depth: int = 0) -> AIGroup:
        """Parse <g> into AIGroup."""
        group = AIGroup()
        group.name = g_el.get("id")

        # Check for clip-path
        clip_ref = g_el.get("clip-path", "")
        clip_match = re.match(r'url\(#([^)]+)\)', clip_ref)
        if clip_match:
            clip_id = clip_match.group(1)
            if clip_id in self._clip_defs:
                group.clipped = True
                # Add clip path as first child
                clip_path = AIPath(
                    segments=self._clip_defs[clip_id],
                    clip=True,
                )
                group.children.append(clip_path)

        for child in g_el:
            obj = self._parse_element(child, depth)
            if obj is not None:
                group.children.append(obj)

        return group

    def _parse_text(self, el: Element) -> AIText | None:
        """Parse <text> into AIText."""
        content = el.text or ""
        if not content:
            # Check for <tspan> children
            for child in el:
                if _strip_ns(child.tag) == "tspan":
                    content += child.text or ""
        if not content:
            return None

        font = el.get("font-family", "Helvetica")
        size = float(el.get("font-size", "12"))

        transform = Matrix.identity()
        transform_str = el.get("transform")
        if transform_str:
            transform = Matrix.from_svg_transform(transform_str)

        fill = self._parse_color(el.get("fill"))
        stroke = self._parse_color(el.get("stroke"))

        return AIText(
            content=content,
            font=font,
            size=size,
            transform=transform,
            fill=fill,
            stroke=stroke,
        )

    def _parse_image(self, el: Element) -> AIImage | None:
        """Parse <image> into AIImage."""
        width = int(float(el.get("width", "0")))
        height = int(float(el.get("height", "0")))

        transform = Matrix.identity()
        x = float(el.get("x", "0"))
        y = float(el.get("y", "0"))
        transform_str = el.get("transform")
        if transform_str:
            transform = Matrix.from_svg_transform(transform_str)
        else:
            transform = Matrix(1, 0, 0, 1, x, y)

        # Decode base64 image data. Non-`data:` URIs (http, file, relative
        # paths) are explicitly rejected to prevent SSRF / local-file
        # disclosure if this path is ever extended to resolve external refs.
        href = el.get("href") or el.get(_tag("xlink", "href"), "")
        data = b""
        if href and not href.startswith("data:"):
            logger.warning(
                "SVG <image> href is not a data URI (%r); ignoring for security",
                href[:80],
            )
        elif href.startswith("data:"):
            # data:image/png;base64,<data>
            try:
                _, encoded = href.split(",", 1)
                # Guard against decompression bomb: base64 expands by ~4/3
                if len(encoded) > MAX_EMBEDDED_IMAGE_BYTES * 4 // 3:
                    logger.warning("Embedded image data exceeds size limit; skipping")
                else:
                    data = base64.b64decode(encoded)
            except Exception as e:
                logger.warning("Failed to decode embedded image data URI: %s", e)

        return AIImage(
            width=width,
            height=height,
            data=data,
            transform=transform,
        )

    def _parse_rect(self, el: Element) -> AIPath:
        """Parse <rect> into AIPath."""
        x = float(el.get("x", "0"))
        y = float(el.get("y", "0"))
        w = float(el.get("width", "0"))
        h = float(el.get("height", "0"))

        segments = [
            PathSegment(SegmentType.MOVETO, [Point(x, y)]),
            PathSegment(SegmentType.LINETO, [Point(x + w, y)]),
            PathSegment(SegmentType.LINETO, [Point(x + w, y + h)]),
            PathSegment(SegmentType.LINETO, [Point(x, y + h)]),
            PathSegment(SegmentType.CLOSEPATH),
        ]

        fill = self._parse_color(el.get("fill"))
        stroke = self._parse_color(el.get("stroke"))
        fill_none = el.get("fill") == "none"
        stroke_none = el.get("stroke") == "none"

        return AIPath(
            segments=segments,
            fill=None if fill_none else fill,
            stroke=None if stroke_none else stroke,
            stroke_width=float(el.get("stroke-width", "1")),
            closed=True,
        )

    def _parse_ellipse(self, el: Element) -> AIPath:
        """Parse <circle> or <ellipse> into AIPath using cubic bezier approximation."""
        local = _strip_ns(el.tag)
        if local == "circle":
            cx = float(el.get("cx", "0"))
            cy = float(el.get("cy", "0"))
            r = float(el.get("r", "0"))
            rx, ry = r, r
        else:
            cx = float(el.get("cx", "0"))
            cy = float(el.get("cy", "0"))
            rx = float(el.get("rx", "0"))
            ry = float(el.get("ry", "0"))

        # Approximate ellipse with 4 cubic bezier segments
        k = 0.5522847498  # (4/3) * (sqrt(2) - 1)
        segments = [
            PathSegment(SegmentType.MOVETO, [Point(cx + rx, cy)]),
            PathSegment(SegmentType.CURVETO, [
                Point(cx + rx, cy + ry * k),
                Point(cx + rx * k, cy + ry),
                Point(cx, cy + ry),
            ]),
            PathSegment(SegmentType.CURVETO, [
                Point(cx - rx * k, cy + ry),
                Point(cx - rx, cy + ry * k),
                Point(cx - rx, cy),
            ]),
            PathSegment(SegmentType.CURVETO, [
                Point(cx - rx, cy - ry * k),
                Point(cx - rx * k, cy - ry),
                Point(cx, cy - ry),
            ]),
            PathSegment(SegmentType.CURVETO, [
                Point(cx + rx * k, cy - ry),
                Point(cx + rx, cy - ry * k),
                Point(cx + rx, cy),
            ]),
            PathSegment(SegmentType.CLOSEPATH),
        ]

        fill = self._parse_color(el.get("fill"))
        stroke = self._parse_color(el.get("stroke"))
        fill_none = el.get("fill") == "none"
        stroke_none = el.get("stroke") == "none"

        return AIPath(
            segments=segments,
            fill=None if fill_none else fill,
            stroke=None if stroke_none else stroke,
            stroke_width=float(el.get("stroke-width", "1")),
            closed=True,
        )

    def _parse_line(self, el: Element) -> AIPath:
        """Parse <line> into AIPath."""
        x1 = float(el.get("x1", "0"))
        y1 = float(el.get("y1", "0"))
        x2 = float(el.get("x2", "0"))
        y2 = float(el.get("y2", "0"))

        segments = [
            PathSegment(SegmentType.MOVETO, [Point(x1, y1)]),
            PathSegment(SegmentType.LINETO, [Point(x2, y2)]),
        ]

        stroke = self._parse_color(el.get("stroke"))
        stroke_none = el.get("stroke") == "none"

        return AIPath(
            segments=segments,
            fill=None,
            stroke=None if stroke_none else stroke,
            stroke_width=float(el.get("stroke-width", "1")),
            closed=False,
        )

    def _parse_polyline(self, el: Element, closed: bool = False) -> AIPath | None:
        """Parse <polygon> or <polyline> into AIPath."""
        points_str = el.get("points", "")
        if not points_str:
            return None

        nums = [float(v) for v in re.findall(r'[+-]?[\d.]+(?:[eE][+-]?\d+)?', points_str)]
        if len(nums) < 4:
            return None

        segments = [PathSegment(SegmentType.MOVETO, [Point(nums[0], nums[1])])]
        for i in range(2, len(nums) - 1, 2):
            segments.append(PathSegment(SegmentType.LINETO, [Point(nums[i], nums[i + 1])]))
        if closed:
            segments.append(PathSegment(SegmentType.CLOSEPATH))

        fill = self._parse_color(el.get("fill"))
        stroke = self._parse_color(el.get("stroke"))
        fill_none = el.get("fill") == "none"
        stroke_none = el.get("stroke") == "none"

        return AIPath(
            segments=segments,
            fill=None if fill_none else fill,
            stroke=None if stroke_none else stroke,
            stroke_width=float(el.get("stroke-width", "1")),
            closed=closed,
        )

    def _parse_color(self, value: str | None) -> AIColor | None:
        """Parse a CSS color string into an AIColor."""
        if value is None:
            return None
        value = value.strip()
        if not value or value == "none":
            return None

        # Gradient reference
        url_match = re.match(r'url\(#([^)]+)\)', value)
        if url_match:
            grad_id = url_match.group(1)
            if grad_id in self._gradient_defs:
                import copy
                return copy.deepcopy(self._gradient_defs[grad_id])
            return None

        return self._parse_solid_color(value)

    def _parse_solid_color(self, value: str) -> AIColor | None:
        """Parse a solid color (hex, rgb(), named) into an AIColor."""
        value = value.strip()
        if not value or value == "none":
            return None

        # Named color
        if value.lower() in _CSS_COLORS:
            value = _CSS_COLORS[value.lower()]
            if not value:
                return None

        # Hex color
        hex_match = re.match(r'^#([0-9a-fA-F]{3,8})$', value)
        if hex_match:
            hex_str = hex_match.group(1)
            if len(hex_str) == 3:
                hex_str = "".join(c * 2 for c in hex_str)
            if len(hex_str) >= 6:
                r = int(hex_str[0:2], 16) / 255.0
                g = int(hex_str[2:4], 16) / 255.0
                b = int(hex_str[4:6], 16) / 255.0
                return self._resolve_color_from_rgb(r, g, b, value)

        # rgb() function
        rgb_match = re.match(r'rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)', value)
        if rgb_match:
            r = int(rgb_match.group(1)) / 255.0
            g = int(rgb_match.group(2)) / 255.0
            b = int(rgb_match.group(3)) / 255.0
            hex_val = f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
            return self._resolve_color_from_rgb(r, g, b, hex_val)

        return None

    def _resolve_color_from_rgb(
        self, r: float, g: float, b: float, hex_val: str
    ) -> AIColor:
        """Try to reverse-map an RGB color to its original CMYK/spot color."""
        if self._meta and hex_val.lower() in self._meta.color_hex_map:
            entry = self._meta.color_hex_map[hex_val.lower()]
            color_type = entry.get("type", "")
            if color_type == "spot" or "name" in entry:
                return SpotColor(
                    name=entry.get("name", ""),
                    cyan=entry.get("cyan", 0),
                    magenta=entry.get("magenta", 0),
                    yellow=entry.get("yellow", 0),
                    black=entry.get("black", 0),
                    tint=entry.get("tint", 1.0),
                )
            elif color_type == "cmyk":
                return CMYKColor(
                    cyan=entry["cyan"],
                    magenta=entry["magenta"],
                    yellow=entry["yellow"],
                    black=entry["black"],
                )
            elif color_type == "gray":
                return GrayColor(gray=entry["gray"])

        # No metadata match — use RGB or convert to CMYK based on color mode
        if self._meta and self._meta.color_mode == "CMYK":
            return CMYKColor.from_rgb(r, g, b)
        return RGBColor(r, g, b)


def _parse_linecap(value: str) -> int:
    return {"butt": 0, "round": 1, "square": 2}.get(value, 0)


def _parse_linejoin(value: str) -> int:
    return {"miter": 0, "round": 1, "bevel": 2}.get(value, 0)


def _parse_dasharray(
    dasharray: str | None, dashoffset: str | None
) -> tuple[list[float], float] | None:
    if not dasharray or dasharray == "none":
        return None
    try:
        arr = [float(v) for v in dasharray.replace(",", " ").split()]
        offset = float(dashoffset) if dashoffset else 0.0
        return (arr, offset)
    except ValueError:
        return None


def _has_closepath(segments: list[PathSegment]) -> bool:
    return any(s.type == SegmentType.CLOSEPATH for s in segments)


def import_svg(
    svg_path: Path | str,
    metadata_path: Path | str | None = None,
) -> AIDocument:
    """Convenience function to import an SVG file into an AIDocument.

    Automatically detects metadata sidecar if not specified.
    """
    svg_path = Path(svg_path)
    metadata: AIMetadata | None = None

    if metadata_path:
        metadata = load_metadata(Path(metadata_path))
    else:
        # Auto-detect sidecar
        auto_meta = svg_path.with_suffix(".ai-meta.json")
        if not auto_meta.exists():
            auto_meta = svg_path.parent / f"{svg_path.stem}.ai-meta.json"
        if auto_meta.exists():
            metadata = load_metadata(auto_meta)

    importer = SVGImporter(metadata=metadata)
    return importer.import_svg(svg_path)
