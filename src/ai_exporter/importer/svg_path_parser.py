"""Parse SVG path d-attribute into PathSegments.

Handles all SVG path commands: M/m, L/l, H/h, V/v, C/c, S/s, Q/q, T/t, A/a, Z/z.
Quadratic beziers are promoted to cubic. Arcs are approximated with cubics.
"""

from __future__ import annotations

import math
import re

from ..model.geometry import PathSegment, Point, SegmentType

# Reject pathologically large `d` attributes (DoS guard). 10 MB of path
# data produces millions of segments even for trivial commands.
MAX_PATH_D_LENGTH = 10 * 1024 * 1024
MAX_PATH_SEGMENTS = 1_000_000


class PathParseError(ValueError):
    """Raised when SVG path data exceeds a safety limit."""


def parse_svg_path(d: str) -> list[list[PathSegment]]:
    """Parse SVG path data into a list of subpaths.

    Each subpath is a list of PathSegments. Multiple subpaths occur when
    there are multiple M/m commands in the path data.
    """
    if len(d) > MAX_PATH_D_LENGTH:
        raise PathParseError(
            f"SVG path `d` attribute too large: {len(d):,} bytes "
            f"(limit {MAX_PATH_D_LENGTH:,})"
        )
    tokens = _tokenize_path_data(d)
    subpaths: list[list[PathSegment]] = []
    current: list[PathSegment] = []
    total_segments = 0
    cx, cy = 0.0, 0.0  # Current point
    sx, sy = 0.0, 0.0  # Subpath start point
    last_cp: tuple[float, float] | None = None  # Last control point for S/T
    last_cmd = ""

    i = 0
    while i < len(tokens):
        token = tokens[i]
        if isinstance(token, str):
            cmd = token
            i += 1
        else:
            # Implicit command: repeat the last command
            cmd = last_cmd
            if cmd == "M":
                cmd = "L"
            elif cmd == "m":
                cmd = "l"

        if cmd in ("M", "m"):
            nums, i = _consume_numbers(tokens, i, 2)
            if not nums:
                continue
            x, y = nums[0], nums[1]
            if cmd == "m":
                x += cx
                y += cy
            if current:
                total_segments += len(current)
                subpaths.append(current)
            current = [PathSegment(SegmentType.MOVETO, [Point(x, y)])]
            cx, cy = x, y
            sx, sy = x, y
            last_cp = None
            # Implicit lineto for additional coordinate pairs
            while i < len(tokens) and isinstance(tokens[i], float):
                nums, i = _consume_numbers(tokens, i, 2)
                if len(nums) < 2:
                    break
                x, y = nums[0], nums[1]
                if cmd == "m":
                    x += cx
                    y += cy
                current.append(PathSegment(SegmentType.LINETO, [Point(x, y)]))
                cx, cy = x, y
                last_cp = None

        elif cmd in ("L", "l"):
            nums, i = _consume_numbers(tokens, i, 2)
            if len(nums) < 2:
                continue
            x, y = nums[0], nums[1]
            if cmd == "l":
                x += cx
                y += cy
            current.append(PathSegment(SegmentType.LINETO, [Point(x, y)]))
            cx, cy = x, y
            last_cp = None

        elif cmd in ("H", "h"):
            nums, i = _consume_numbers(tokens, i, 1)
            if not nums:
                continue
            x = nums[0]
            if cmd == "h":
                x += cx
            current.append(PathSegment(SegmentType.LINETO, [Point(x, cy)]))
            cx = x
            last_cp = None

        elif cmd in ("V", "v"):
            nums, i = _consume_numbers(tokens, i, 1)
            if not nums:
                continue
            y = nums[0]
            if cmd == "v":
                y += cy
            current.append(PathSegment(SegmentType.LINETO, [Point(cx, y)]))
            cy = y
            last_cp = None

        elif cmd in ("C", "c"):
            nums, i = _consume_numbers(tokens, i, 6)
            if len(nums) < 6:
                continue
            x1, y1, x2, y2, x, y = nums
            if cmd == "c":
                x1 += cx
                y1 += cy
                x2 += cx
                y2 += cy
                x += cx
                y += cy
            current.append(PathSegment(
                SegmentType.CURVETO,
                [Point(x1, y1), Point(x2, y2), Point(x, y)],
            ))
            last_cp = (x2, y2)
            cx, cy = x, y

        elif cmd in ("S", "s"):
            nums, i = _consume_numbers(tokens, i, 4)
            if len(nums) < 4:
                continue
            x2, y2, x, y = nums
            if cmd == "s":
                x2 += cx
                y2 += cy
                x += cx
                y += cy
            # Reflect last control point
            if last_cp and last_cmd in ("C", "c", "S", "s"):
                x1 = 2 * cx - last_cp[0]
                y1 = 2 * cy - last_cp[1]
            else:
                x1, y1 = cx, cy
            current.append(PathSegment(
                SegmentType.CURVETO,
                [Point(x1, y1), Point(x2, y2), Point(x, y)],
            ))
            last_cp = (x2, y2)
            cx, cy = x, y

        elif cmd in ("Q", "q"):
            nums, i = _consume_numbers(tokens, i, 4)
            if len(nums) < 4:
                continue
            qx1, qy1, qx, qy = nums
            if cmd == "q":
                qx1 += cx
                qy1 += cy
                qx += cx
                qy += cy
            seg = _quadratic_to_cubic(cx, cy, qx1, qy1, qx, qy)
            current.append(seg)
            last_cp = (qx1, qy1)
            cx, cy = qx, qy

        elif cmd in ("T", "t"):
            nums, i = _consume_numbers(tokens, i, 2)
            if len(nums) < 2:
                continue
            qx, qy = nums
            if cmd == "t":
                qx += cx
                qy += cy
            if last_cp and last_cmd in ("Q", "q", "T", "t"):
                qx1 = 2 * cx - last_cp[0]
                qy1 = 2 * cy - last_cp[1]
            else:
                qx1, qy1 = cx, cy
            seg = _quadratic_to_cubic(cx, cy, qx1, qy1, qx, qy)
            current.append(seg)
            last_cp = (qx1, qy1)
            cx, cy = qx, qy

        elif cmd in ("A", "a"):
            nums, i = _consume_numbers(tokens, i, 7)
            if len(nums) < 7:
                continue
            rx, ry, rotation, large_arc, sweep, x, y = nums
            if cmd == "a":
                x += cx
                y += cy
            segs = _arc_to_cubics(rx, ry, rotation, large_arc, sweep, x, y, cx, cy)
            current.extend(segs)
            cx, cy = x, y
            last_cp = None

        elif cmd in ("Z", "z"):
            current.append(PathSegment(SegmentType.CLOSEPATH))
            cx, cy = sx, sy
            last_cp = None

        last_cmd = cmd

        if total_segments + len(current) > MAX_PATH_SEGMENTS:
            raise PathParseError(
                f"SVG path segment count exceeds limit "
                f"({MAX_PATH_SEGMENTS:,}); possible DoS input"
            )

    if current:
        subpaths.append(current)

    return subpaths


def _tokenize_path_data(d: str) -> list[str | float]:
    """Tokenize SVG path data into commands and numbers."""
    tokens: list[str | float] = []
    # Match: command letters, or numbers (including negative, decimals, scientific notation)
    pattern = re.compile(
        r'([MmZzLlHhVvCcSsQqTtAa])'
        r'|([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)'
    )
    for match in pattern.finditer(d):
        if match.group(1):
            tokens.append(match.group(1))
        else:
            tokens.append(float(match.group(2)))
    return tokens


def _consume_numbers(
    tokens: list[str | float], start: int, count: int
) -> tuple[list[float], int]:
    """Consume up to `count` numbers from tokens starting at `start`."""
    nums: list[float] = []
    i = start
    while len(nums) < count and i < len(tokens):
        if isinstance(tokens[i], float):
            nums.append(tokens[i])
            i += 1
        else:
            break
    return nums, i


def _quadratic_to_cubic(
    cx: float, cy: float,
    qx1: float, qy1: float,
    qx: float, qy: float,
) -> PathSegment:
    """Promote a quadratic bezier to a cubic bezier."""
    # Cubic control points from quadratic:
    # CP1 = P0 + 2/3 * (QP1 - P0)
    # CP2 = P2 + 2/3 * (QP1 - P2)
    cp1x = cx + 2.0 / 3.0 * (qx1 - cx)
    cp1y = cy + 2.0 / 3.0 * (qy1 - cy)
    cp2x = qx + 2.0 / 3.0 * (qx1 - qx)
    cp2y = qy + 2.0 / 3.0 * (qy1 - qy)
    return PathSegment(
        SegmentType.CURVETO,
        [Point(cp1x, cp1y), Point(cp2x, cp2y), Point(qx, qy)],
    )


def _arc_to_cubics(
    rx: float, ry: float, rotation: float,
    large_arc: float, sweep: float,
    x: float, y: float, cx: float, cy: float,
) -> list[PathSegment]:
    """Convert an SVG arc to one or more cubic bezier segments.

    Uses the standard endpoint-to-center parameterization conversion.
    """
    if rx == 0 or ry == 0:
        return [PathSegment(SegmentType.LINETO, [Point(x, y)])]

    rx = abs(rx)
    ry = abs(ry)
    phi = math.radians(rotation)
    large = bool(large_arc)
    sweep_flag = bool(sweep)

    # Step 1: Compute (x1', y1') - rotated midpoint
    dx = (cx - x) / 2.0
    dy = (cy - y) / 2.0
    cos_phi = math.cos(phi)
    sin_phi = math.sin(phi)
    x1p = cos_phi * dx + sin_phi * dy
    y1p = -sin_phi * dx + cos_phi * dy

    # Step 2: Scale radii if needed
    x1p_sq = x1p * x1p
    y1p_sq = y1p * y1p
    rx_sq = rx * rx
    ry_sq = ry * ry
    ratio = x1p_sq / rx_sq + y1p_sq / ry_sq
    if ratio > 1.0:
        scale = math.sqrt(ratio)
        rx *= scale
        ry *= scale
        rx_sq = rx * rx
        ry_sq = ry * ry

    # Step 3: Compute center point
    num = max(0, rx_sq * ry_sq - rx_sq * y1p_sq - ry_sq * x1p_sq)
    den = rx_sq * y1p_sq + ry_sq * x1p_sq
    if den == 0:
        return [PathSegment(SegmentType.LINETO, [Point(x, y)])]
    sq = math.sqrt(num / den)
    if large == sweep_flag:
        sq = -sq
    cxp = sq * rx * y1p / ry
    cyp = -sq * ry * x1p / rx

    # Step 4: Compute center in original coordinates
    center_x = cos_phi * cxp - sin_phi * cyp + (cx + x) / 2.0
    center_y = sin_phi * cxp + cos_phi * cyp + (cy + y) / 2.0

    # Step 5: Compute start and delta angles
    def _angle(ux: float, uy: float, vx: float, vy: float) -> float:
        n = math.sqrt(ux * ux + uy * uy) * math.sqrt(vx * vx + vy * vy)
        if n == 0:
            return 0
        c = (ux * vx + uy * vy) / n
        c = max(-1.0, min(1.0, c))
        angle = math.acos(c)
        if ux * vy - uy * vx < 0:
            angle = -angle
        return angle

    theta1 = _angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dtheta = _angle(
        (x1p - cxp) / rx, (y1p - cyp) / ry,
        (-x1p - cxp) / rx, (-y1p - cyp) / ry,
    )

    if not sweep_flag and dtheta > 0:
        dtheta -= 2 * math.pi
    elif sweep_flag and dtheta < 0:
        dtheta += 2 * math.pi

    # Step 6: Convert arc segments to cubics
    segments: list[PathSegment] = []
    n_segs = max(1, int(math.ceil(abs(dtheta) / (math.pi / 2))))
    d_per = dtheta / n_segs

    for i in range(n_segs):
        t1 = theta1 + i * d_per
        t2 = theta1 + (i + 1) * d_per
        alpha = 4.0 / 3.0 * math.tan((t2 - t1) / 4.0)

        cos_t1 = math.cos(t1)
        sin_t1 = math.sin(t1)
        cos_t2 = math.cos(t2)
        sin_t2 = math.sin(t2)

        # Control points in unit circle space
        ep1x = cos_t1 - alpha * sin_t1
        ep1y = sin_t1 + alpha * cos_t1
        ep2x = cos_t2 + alpha * sin_t2
        ep2y = sin_t2 - alpha * cos_t2

        # Transform back to original coordinates
        def _transform(px: float, py: float) -> Point:
            rx_px = rx * px
            ry_py = ry * py
            xx = cos_phi * rx_px - sin_phi * ry_py + center_x
            yy = sin_phi * rx_px + cos_phi * ry_py + center_y
            return Point(xx, yy)

        p1 = _transform(ep1x, ep1y)
        p2 = _transform(ep2x, ep2y)
        p3 = _transform(cos_t2, sin_t2)
        segments.append(PathSegment(SegmentType.CURVETO, [p1, p2, p3]))

    return segments
