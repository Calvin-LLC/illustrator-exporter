"""Color types for AI document model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Union

from .geometry import Matrix


@dataclass
class SpotColor:
    name: str
    cyan: float
    magenta: float
    yellow: float
    black: float
    tint: float = 1.0

    def to_rgb(self) -> tuple[int, int, int]:
        """Convert spot color CMYK fallback values to RGB."""
        c, m, y, k = self.cyan * self.tint, self.magenta * self.tint, self.yellow * self.tint, self.black * self.tint
        r = round(255 * (1 - c) * (1 - k))
        g = round(255 * (1 - m) * (1 - k))
        b = round(255 * (1 - y) * (1 - k))
        return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))

    def to_hex(self) -> str:
        r, g, b = self.to_rgb()
        return f"#{r:02x}{g:02x}{b:02x}"


@dataclass
class CMYKColor:
    cyan: float
    magenta: float
    yellow: float
    black: float

    def to_rgb(self) -> tuple[int, int, int]:
        r = round(255 * (1 - self.cyan) * (1 - self.black))
        g = round(255 * (1 - self.magenta) * (1 - self.black))
        b = round(255 * (1 - self.yellow) * (1 - self.black))
        return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))

    def to_hex(self) -> str:
        r, g, b = self.to_rgb()
        return f"#{r:02x}{g:02x}{b:02x}"

    @classmethod
    def from_rgb(cls, r: float, g: float, b: float) -> CMYKColor:
        """Create CMYK from RGB (0-1 range) using naive conversion."""
        k = 1.0 - max(r, g, b)
        if k >= 1.0:
            return cls(0.0, 0.0, 0.0, 1.0)
        c = (1.0 - r - k) / (1.0 - k)
        m = (1.0 - g - k) / (1.0 - k)
        y = (1.0 - b - k) / (1.0 - k)
        return cls(
            max(0.0, min(1.0, c)),
            max(0.0, min(1.0, m)),
            max(0.0, min(1.0, y)),
            max(0.0, min(1.0, k)),
        )


@dataclass
class RGBColor:
    red: float
    green: float
    blue: float

    def to_rgb(self) -> tuple[int, int, int]:
        return (
            max(0, min(255, round(self.red * 255))),
            max(0, min(255, round(self.green * 255))),
            max(0, min(255, round(self.blue * 255))),
        )

    def to_hex(self) -> str:
        r, g, b = self.to_rgb()
        return f"#{r:02x}{g:02x}{b:02x}"

    def to_cmyk(self) -> CMYKColor:
        """Convert RGB to CMYK using naive formula."""
        return CMYKColor.from_rgb(self.red, self.green, self.blue)


@dataclass
class GrayColor:
    gray: float

    def to_rgb(self) -> tuple[int, int, int]:
        v = max(0, min(255, round(self.gray * 255)))
        return (v, v, v)

    def to_hex(self) -> str:
        r, g, b = self.to_rgb()
        return f"#{r:02x}{g:02x}{b:02x}"


@dataclass
class GradientStop:
    offset: float  # 0.0 - 1.0
    color: SpotColor | CMYKColor | RGBColor | GrayColor
    midpoint: float = 0.5  # AI-specific: midpoint between this stop and next


@dataclass
class GradientColor:
    name: str
    gradient_type: int  # 0=linear, 1=radial
    stops: list[GradientStop] = field(default_factory=list)
    transform: Matrix = field(default_factory=Matrix.identity)
    origin: tuple[float, float] = (0.0, 0.0)
    angle: float = 0.0
    length: float = 0.0
    hilite_angle: float = 0.0  # radial only
    hilite_length: float = 0.0  # radial only

    def to_hex(self) -> str:
        """Return first stop color as fallback."""
        if self.stops:
            return self.stops[0].color.to_hex()
        return "#000000"

    def to_rgb(self) -> tuple[int, int, int]:
        if self.stops:
            return self.stops[0].color.to_rgb()
        return (0, 0, 0)


# Union type for all color types
AIColor = Union[SpotColor, CMYKColor, RGBColor, GrayColor, GradientColor]
