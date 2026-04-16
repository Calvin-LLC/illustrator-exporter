"""Export AI document model to structured JSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..model.colors import (
    CMYKColor, GradientColor, GrayColor, RGBColor, SpotColor,
)
from ..model.document import AIDocument
from ..model.geometry import SegmentType
from ..model.objects import (
    AICompoundPath, AIGroup, AIImage, AIPath, AIText,
)


class AIDocumentEncoder(json.JSONEncoder):
    """Custom JSON encoder for AI document objects."""

    def default(self, obj):
        if isinstance(obj, bytes):
            return f"<{len(obj)} bytes>"
        return super().default(obj)


def _serialize_color(color) -> dict[str, Any] | None:
    """Serialize a color object to a JSON-compatible dict."""
    if color is None:
        return None

    if isinstance(color, SpotColor):
        return {
            "type": "spot",
            "name": color.name,
            "cmyk": [color.cyan, color.magenta, color.yellow, color.black],
            "tint": color.tint,
            "rgb_hex": color.to_hex(),
        }
    elif isinstance(color, CMYKColor):
        return {
            "type": "cmyk",
            "cmyk": [color.cyan, color.magenta, color.yellow, color.black],
            "rgb_hex": color.to_hex(),
        }
    elif isinstance(color, RGBColor):
        return {
            "type": "rgb",
            "rgb": [color.red, color.green, color.blue],
            "rgb_hex": color.to_hex(),
        }
    elif isinstance(color, GrayColor):
        return {
            "type": "gray",
            "gray": color.gray,
            "rgb_hex": color.to_hex(),
        }
    elif isinstance(color, GradientColor):
        return {
            "type": "gradient",
            "name": color.name,
            "gradient_type": "linear" if color.gradient_type == 0 else "radial",
            "stops": [
                {
                    "offset": stop.offset,
                    "color": _serialize_color(stop.color),
                    "midpoint": stop.midpoint,
                }
                for stop in color.stops
            ],
        }
    return None


def _serialize_segments(segments) -> list[dict]:
    """Serialize path segments to JSON-compatible list."""
    result = []
    for seg in segments:
        entry: dict[str, Any] = {"op": seg.type.value}
        if seg.points:
            if seg.type == SegmentType.MOVETO or seg.type == SegmentType.LINETO:
                entry["x"] = seg.points[0].x
                entry["y"] = seg.points[0].y
            elif seg.type == SegmentType.CURVETO:
                entry["x1"] = seg.points[0].x
                entry["y1"] = seg.points[0].y
                entry["x2"] = seg.points[1].x
                entry["y2"] = seg.points[1].y
                entry["x3"] = seg.points[2].x
                entry["y3"] = seg.points[2].y
        result.append(entry)
    return result


def _serialize_object(obj) -> dict[str, Any] | None:
    """Serialize any AI object to a JSON-compatible dict."""
    if isinstance(obj, AIPath):
        bbox = obj.bounding_box()
        result: dict[str, Any] = {
            "type": "path",
            "fill": _serialize_color(obj.fill),
            "stroke": _serialize_color(obj.stroke),
            "stroke_width": obj.stroke_width,
            "closed": obj.closed,
            "segments": _serialize_segments(obj.segments),
        }
        if bbox:
            result["bounds"] = [bbox.x, bbox.y, bbox.width, bbox.height]
        if obj.name:
            result["name"] = obj.name
        if obj.dash:
            result["dash"] = {"array": obj.dash[0], "offset": obj.dash[1]}
        return result

    elif isinstance(obj, AIGroup):
        result = {
            "type": "group",
            "children": [s for s in (_serialize_object(c) for c in obj.children) if s is not None],
        }
        if obj.name:
            result["name"] = obj.name
        if obj.clipped:
            result["clipped"] = True
        return result

    elif isinstance(obj, AICompoundPath):
        return {
            "type": "compound_path",
            "fill": _serialize_color(obj.fill),
            "stroke": _serialize_color(obj.stroke),
            "subpaths": [s for s in (_serialize_object(p) for p in obj.subpaths) if s is not None],
        }

    elif isinstance(obj, AIText):
        return {
            "type": "text",
            "content": obj.content,
            "font": obj.font,
            "size": obj.size,
            "fill": _serialize_color(obj.fill),
            "text_type": ["point", "area", "path"][obj.text_type] if obj.text_type < 3 else "unknown",
        }

    elif isinstance(obj, AIImage):
        return {
            "type": "image",
            "width": obj.width,
            "height": obj.height,
            "color_space": obj.color_space,
            "bits_per_component": obj.bits_per_component,
            "has_data": len(obj.data) > 0,
        }

    return None


def export_json(document: AIDocument) -> str:
    """Export an AIDocument to a structured JSON string."""
    bbox = document.bounding_box
    data: dict[str, Any] = {
        "version": document.version,
        "title": document.title,
        "creator": document.creator,
        "color_mode": document.color_mode,
        "bounding_box": [bbox.x, bbox.y, bbox.width, bbox.height] if bbox else None,
        "fonts_used": document.fonts_used,
        "spot_colors": [
            {
                "name": sc.name,
                "cmyk": [sc.cyan, sc.magenta, sc.yellow, sc.black],
                "rgb_hex": sc.to_hex(),
            }
            for sc in document.spot_colors
        ],
        "layers": [],
    }

    for layer in document.layers:
        layer_data: dict[str, Any] = {
            "name": layer.name,
            "visible": layer.visible,
            "locked": layer.locked,
            "printable": layer.printable,
            "objects": [s for s in (_serialize_object(obj) for obj in layer.children) if s is not None],
        }
        data["layers"].append(layer_data)

    return json.dumps(data, indent=2, cls=AIDocumentEncoder)


def export_json_to_file(document: AIDocument, output_path: Path | str) -> Path:
    """Export an AIDocument to a JSON file."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    json_str = export_json(document)
    output_path.write_text(json_str, encoding="utf-8")
    return output_path
