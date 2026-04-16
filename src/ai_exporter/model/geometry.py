"""Geometric primitives for AI document model."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math


class SegmentType(Enum):
    MOVETO = "M"
    LINETO = "L"
    CURVETO = "C"
    CLOSEPATH = "Z"


@dataclass
class Point:
    x: float
    y: float

    def transformed(self, matrix: Matrix) -> Point:
        x = matrix.a * self.x + matrix.c * self.y + matrix.e
        y = matrix.b * self.x + matrix.d * self.y + matrix.f
        return Point(x, y)


@dataclass
class PathSegment:
    type: SegmentType
    points: list[Point] = field(default_factory=list)
    smooth: bool = True  # AI distinguishes smooth vs corner points

    def svg_command(self) -> str:
        if self.type == SegmentType.MOVETO:
            if not self.points:
                return ""
            return f"M {self.points[0].x},{self.points[0].y}"
        elif self.type == SegmentType.LINETO:
            if not self.points:
                return ""
            return f"L {self.points[0].x},{self.points[0].y}"
        elif self.type == SegmentType.CURVETO:
            if len(self.points) < 3:
                return ""
            p = self.points
            return f"C {p[0].x},{p[0].y} {p[1].x},{p[1].y} {p[2].x},{p[2].y}"
        elif self.type == SegmentType.CLOSEPATH:
            return "Z"
        return ""


@dataclass
class BoundingBox:
    x: float
    y: float
    width: float
    height: float

    @classmethod
    def from_points(cls, points: list[Point]) -> BoundingBox | None:
        if not points:
            return None
        xs = [p.x for p in points]
        ys = [p.y for p in points]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        return cls(min_x, min_y, max_x - min_x, max_y - min_y)

    def union(self, other: BoundingBox) -> BoundingBox:
        x = min(self.x, other.x)
        y = min(self.y, other.y)
        right = max(self.x + self.width, other.x + other.width)
        bottom = max(self.y + self.height, other.y + other.height)
        return BoundingBox(x, y, right - x, bottom - y)


@dataclass
class Matrix:
    """2D affine transformation matrix [a c e; b d f; 0 0 1]."""
    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    @classmethod
    def identity(cls) -> Matrix:
        return cls()

    @classmethod
    def translate(cls, tx: float, ty: float) -> Matrix:
        return cls(1, 0, 0, 1, tx, ty)

    @classmethod
    def scale(cls, sx: float, sy: float) -> Matrix:
        return cls(sx, 0, 0, sy, 0, 0)

    @classmethod
    def rotate(cls, angle_degrees: float) -> Matrix:
        r = math.radians(angle_degrees)
        cos_r = math.cos(r)
        sin_r = math.sin(r)
        return cls(cos_r, sin_r, -sin_r, cos_r, 0, 0)

    def concat(self, other: Matrix) -> Matrix:
        """Return self * other (apply other first, then self)."""
        return Matrix(
            a=self.a * other.a + self.c * other.b,
            b=self.b * other.a + self.d * other.b,
            c=self.a * other.c + self.c * other.d,
            d=self.b * other.c + self.d * other.d,
            e=self.a * other.e + self.c * other.f + self.e,
            f=self.b * other.e + self.d * other.f + self.f,
        )

    def svg_transform(self) -> str:
        return f"matrix({self.a},{self.b},{self.c},{self.d},{self.e},{self.f})"

    @classmethod
    def from_svg_transform(cls, transform_str: str) -> Matrix:
        """Parse an SVG transform string into a Matrix.

        Supports: matrix(a,b,c,d,e,f), translate(tx[,ty]), scale(sx[,sy]),
        rotate(angle[,cx,cy]). Handles chained transforms.
        """
        import re

        result = cls.identity()
        # Match each transform function
        pattern = re.compile(
            r'(matrix|translate|scale|rotate)\s*\(([^)]+)\)'
        )
        for match in pattern.finditer(transform_str):
            func = match.group(1)
            args = [float(v.strip()) for v in match.group(2).replace(",", " ").split()]

            if func == "matrix" and len(args) == 6:
                m = cls(args[0], args[1], args[2], args[3], args[4], args[5])
            elif func == "translate":
                tx = args[0]
                ty = args[1] if len(args) > 1 else 0.0
                m = cls(1, 0, 0, 1, tx, ty)
            elif func == "scale":
                sx = args[0]
                sy = args[1] if len(args) > 1 else sx
                m = cls(sx, 0, 0, sy, 0, 0)
            elif func == "rotate":
                angle = args[0]
                r = math.radians(angle)
                cos_r = math.cos(r)
                sin_r = math.sin(r)
                if len(args) == 3:
                    cx, cy = args[1], args[2]
                    m = cls(1, 0, 0, 1, cx, cy).concat(
                        cls(cos_r, sin_r, -sin_r, cos_r, 0, 0)
                    ).concat(cls(1, 0, 0, 1, -cx, -cy))
                else:
                    m = cls(cos_r, sin_r, -sin_r, cos_r, 0, 0)
            else:
                continue

            result = result.concat(m)

        return result

    def is_identity(self) -> bool:
        return (
            self.a == 1.0 and self.b == 0.0 and self.c == 0.0
            and self.d == 1.0 and self.e == 0.0 and self.f == 0.0
        )
