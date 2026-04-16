"""Top-level AI document model."""

from __future__ import annotations

from dataclasses import dataclass, field

from .colors import AIColor, SpotColor
from .geometry import BoundingBox
from .objects import AIObject


@dataclass
class AILayer:
    name: str = "Layer 1"
    visible: bool = True
    locked: bool = False
    printable: bool = True
    children: list[AIObject] = field(default_factory=list)
    color: tuple[int, int, int] = (79, 128, 255)  # Default layer UI color

    def bounding_box(self) -> BoundingBox | None:
        bbox = None
        for child in self.children:
            child_bbox = child.bounding_box()
            if child_bbox:
                bbox = bbox.union(child_bbox) if bbox else child_bbox
        return bbox


@dataclass
class AIDocument:
    layers: list[AILayer] = field(default_factory=list)
    version: str = ""
    bounding_box: BoundingBox | None = None
    color_mode: str = "CMYK"  # CMYK or RGB
    fonts_used: list[str] = field(default_factory=list)
    spot_colors: list[SpotColor] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    title: str = ""
    creator: str = ""

    @property
    def all_objects(self) -> list[AIObject]:
        """Flatten all objects across all layers."""
        objects = []
        for layer in self.layers:
            objects.extend(layer.children)
        return objects

    def collect_colors(self) -> list[AIColor]:
        """Collect all unique colors used in the document."""
        colors: list[AIColor] = []
        seen: set[str] = set()

        def _collect(obj):
            for attr in ("fill", "stroke"):
                color = getattr(obj, attr, None)
                if color:
                    key = repr(color)
                    if key not in seen:
                        seen.add(key)
                        colors.append(color)
            for attr in ("children", "subpaths"):
                for child in getattr(obj, attr, []):
                    _collect(child)

        for layer in self.layers:
            for obj in layer.children:
                _collect(obj)
        return colors
