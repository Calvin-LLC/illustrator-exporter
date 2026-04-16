"""Object types for AI document model."""

from __future__ import annotations

from dataclasses import dataclass, field

from .colors import AIColor
from .geometry import Matrix, PathSegment, BoundingBox, Point


@dataclass
class AIPath:
    segments: list[PathSegment] = field(default_factory=list)
    fill: AIColor | None = None
    stroke: AIColor | None = None
    stroke_width: float = 1.0
    line_cap: int = 0  # 0=butt, 1=round, 2=square
    line_join: int = 0  # 0=miter, 1=round, 2=bevel
    miter_limit: float = 10.0
    dash: tuple[list[float], float] | None = None
    closed: bool = False
    name: str | None = None
    opacity: float = 1.0
    clip: bool = False  # Used as clipping path

    def bounding_box(self) -> BoundingBox | None:
        points = []
        for seg in self.segments:
            points.extend(seg.points)
        return BoundingBox.from_points(points)


@dataclass
class AIGroup:
    children: list[AIPath | AIGroup | AICompoundPath | AIText | AIImage] = field(default_factory=list)
    name: str | None = None
    clipped: bool = False
    opacity: float = 1.0

    def bounding_box(self) -> BoundingBox | None:
        bbox = None
        for child in self.children:
            child_bbox = child.bounding_box()
            if child_bbox:
                bbox = bbox.union(child_bbox) if bbox else child_bbox
        return bbox


@dataclass
class AICompoundPath:
    subpaths: list[AIPath] = field(default_factory=list)
    fill: AIColor | None = None
    stroke: AIColor | None = None
    stroke_width: float = 1.0
    name: str | None = None

    def bounding_box(self) -> BoundingBox | None:
        bbox = None
        for path in self.subpaths:
            child_bbox = path.bounding_box()
            if child_bbox:
                bbox = bbox.union(child_bbox) if bbox else child_bbox
        return bbox


@dataclass
class AIText:
    content: str = ""
    font: str = "Helvetica"
    size: float = 12.0
    transform: Matrix = field(default_factory=Matrix.identity)
    fill: AIColor | None = None
    stroke: AIColor | None = None
    text_type: int = 0  # 0=point, 1=area, 2=path
    name: str | None = None

    def bounding_box(self) -> BoundingBox | None:
        if not self.content:
            return None
        # Approximate: text bounding box requires font metrics
        p = Point(self.transform.e, self.transform.f)
        size = max(self.size, 0.001)
        approx_width = len(self.content) * size * 0.6
        return BoundingBox(p.x, p.y - size, approx_width, size * 1.2)


@dataclass
class AIImage:
    width: int = 0
    height: int = 0
    bits_per_component: int = 8
    color_space: str = "RGB"
    data: bytes = b""
    transform: Matrix = field(default_factory=Matrix.identity)
    name: str | None = None

    def bounding_box(self) -> BoundingBox | None:
        if self.width == 0 or self.height == 0:
            return None
        return BoundingBox(
            self.transform.e, self.transform.f,
            abs(self.width * self.transform.a),
            abs(self.height * self.transform.d),
        )


# Union type for any drawable object
AIObject = AIPath | AIGroup | AICompoundPath | AIText | AIImage
