"""Stack-based PostScript interpreter that builds the AI document object model.

Processes the token stream from the lexer, dispatches operators, and maintains
graphics state to construct AIDocument with layers, paths, groups, text, etc.
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass, field
from typing import Iterator

from .lexer import Token, TokenType
from .operators import get_operator
from ..model.colors import (
    AIColor, CMYKColor, GradientColor, GradientStop,
    GrayColor, RGBColor, SpotColor,
)
from ..model.document import AIDocument, AILayer
from ..model.geometry import Matrix, PathSegment, Point, SegmentType
from ..model.objects import (
    AICompoundPath, AIGroup, AIImage, AIPath, AIText,
)

logger = logging.getLogger(__name__)

# Security limits to prevent DoS via malicious input
MAX_STACK_DEPTH = 10_000
MAX_STATE_STACK = 1_000
MAX_NESTING_DEPTH = 1_000
MAX_ARRAY_DEPTH = 100
MAX_DOCUMENT_OBJECTS = 500_000


@dataclass
class GraphicsState:
    """Current graphics state — saved/restored by q/Q operators."""
    fill: AIColor | None = None
    stroke: AIColor | None = None
    stroke_width: float = 1.0
    line_cap: int = 0
    line_join: int = 0
    miter_limit: float = 10.0
    dash: tuple[list[float], float] | None = None
    transform: Matrix = field(default_factory=Matrix.identity)
    clip: bool = False
    opacity: float = 1.0


class AIParser:
    """Parse a PGF token stream into an AIDocument."""

    def __init__(self):
        self.stack: list = []
        self.graphics_state = GraphicsState()
        self.state_stack: list[GraphicsState] = []
        self.document = AIDocument()
        self.current_layer: AILayer | None = None
        self.current_group: AIGroup | None = None
        self.current_path: AIPath | None = None
        self.current_text: AIText | None = None
        self.current_compound: AICompoundPath | None = None
        self.nesting: list = []  # Stack of parent containers
        self.current_segments: list[PathSegment] = []
        self._gradient_defs: dict[str, GradientColor] = {}
        self._current_gradient_name: str = ""
        self._current_gradient_stops: list[GradientStop] = []
        self._current_gradient_type: int = 0
        self._in_gradient_def: bool = False
        self._in_text: bool = False
        self._text_font: str = "Helvetica"
        self._text_size: float = 12.0
        self._text_transform: Matrix = Matrix.identity()
        self._unknown_operators: set[str] = set()
        self._array_stack: list[list] = []
        self._in_array: bool = False
        self._in_setup: bool = False  # Set True when prolog/setup detected
        self._custom_colors: dict[tuple, str] = {}  # CMYK tuple → spot color name
        self._object_count: int = 0
        self._stack_overflow_warned: bool = False

    def parse(self, tokens: Iterator[Token]) -> AIDocument:
        """Parse a token stream into an AIDocument."""
        for token in tokens:
            if token.type == TokenType.EOF:
                break
            elif token.type == TokenType.NUMBER:
                if self._in_array:
                    self._array_stack[-1].append(token.value)
                else:
                    self._push_stack(token.value)
            elif token.type == TokenType.STRING:
                if self._in_array:
                    self._array_stack[-1].append(token.value)
                else:
                    self._push_stack(token.value)
            elif token.type == TokenType.NAME:
                if self._in_array:
                    self._array_stack[-1].append(token.value)
                else:
                    self._push_stack(token.value)
            elif token.type == TokenType.ARRAY_START:
                if len(self._array_stack) >= MAX_ARRAY_DEPTH:
                    logger.warning("Array nesting depth exceeded; ignoring")
                    continue
                self._array_stack.append([])
                self._in_array = True
            elif token.type == TokenType.ARRAY_END:
                if self._array_stack:
                    arr = self._array_stack.pop()
                    self._in_array = len(self._array_stack) > 0
                    self.stack.append(arr)
            elif token.type == TokenType.OPERATOR:
                # Auto-close any stale arrays before processing operators.
                # Some prolog/setup sections have unclosed arrays that would
                # otherwise swallow all subsequent tokens.
                if self._in_array:
                    while self._array_stack:
                        arr = self._array_stack.pop()
                        self.stack.append(arr)
                    self._in_array = False
                self._dispatch(token.value)
            elif token.type == TokenType.COMMENT:
                self._handle_comment(token.value)
            elif token.type == TokenType.PSEUDO_COMMENT:
                self._handle_pseudo_comment(token.value)

        # Flush any unclosed groups into the current layer
        while self.current_group is not None:
            group = self.current_group
            self.current_group = self.nesting.pop() if self.nesting else None
            if group.children:
                self._add_object(group)

        # Finalize: add any unclosed layer (only if it has content)
        if self.current_layer and self.current_layer not in self.document.layers:
            if self.current_layer.children:
                self.document.layers.append(self.current_layer)

        # Remove empty "Default Layer" if real layers exist
        if len(self.document.layers) > 1:
            self.document.layers = [
                layer for layer in self.document.layers
                if layer.name != "Default Layer" or layer.children
            ]

        # Parse metadata from comments if present
        self._extract_metadata()

        return self.document

    def _dispatch(self, op_name: str):
        """Dispatch an operator to its handler."""
        op_def = get_operator(op_name)

        if op_def is None:
            if op_name not in self._unknown_operators:
                self._unknown_operators.add(op_name)
                logger.debug(f"Unknown operator: {op_name}")
            return

        handler_name = op_def.handler
        handler = getattr(self, handler_name, None)

        if handler is None:
            logger.debug(f"No handler for operator: {op_name} ({handler_name})")
            # Clear expected args from stack
            if op_def.arg_count is not None and op_def.arg_count > 0:
                self._pop_n(op_def.arg_count)
            return

        try:
            handler(op_name)
        except (ValueError, IndexError, TypeError, KeyError) as e:
            # Expected from malformed input — log at WARNING and continue.
            logger.warning("Bad PGF data in operator %s: %s", op_name, e)
            logger.debug("Operator %s traceback:", op_name, exc_info=True)
        except Exception as e:
            # Unexpected — likely a bug in a handler, not bad input.
            logger.error(
                "Unexpected error in operator handler %s: %s",
                op_name, e, exc_info=True,
            )

    def _push_stack(self, value):
        """Push a value onto the operand stack with overflow protection."""
        if len(self.stack) >= MAX_STACK_DEPTH:
            if not self._stack_overflow_warned:
                logger.warning("Operand stack depth limit reached; discarding tokens")
                self._stack_overflow_warned = True
            return
        self.stack.append(value)

    def _pop(self):
        """Pop a value from the operand stack."""
        if self.stack:
            return self.stack.pop()
        return 0

    def _pop_float(self) -> float:
        """Pop a float from the stack."""
        val = self._pop()
        try:
            return float(val)
        except (TypeError, ValueError):
            return 0.0

    def _pop_int(self) -> int:
        """Pop an int from the stack."""
        val = self._pop()
        try:
            return int(val)
        except (TypeError, ValueError):
            return 0

    def _pop_str(self) -> str:
        """Pop a string from the stack."""
        val = self._pop()
        return str(val) if val is not None else ""

    def _pop_n(self, n: int) -> list:
        """Pop n values from the stack (in order: first pushed = first in list)."""
        if n <= 0:
            return []
        values = []
        for _ in range(n):
            values.append(self._pop())
        values.reverse()
        return values

    def _ensure_layer(self):
        """Ensure there's a current layer to add objects to."""
        if self.current_layer is None:
            self.current_layer = AILayer(name="Default Layer")
            self.document.layers.append(self.current_layer)

    def _add_object(self, obj):
        """Add an object to the current container (group, compound, or layer)."""
        if self._in_setup:
            return  # Skip objects created during prolog/setup
        self._object_count += 1
        if self._object_count > MAX_DOCUMENT_OBJECTS:
            raise ValueError(f"Document object limit ({MAX_DOCUMENT_OBJECTS}) exceeded")
        if self.current_compound is not None:
            if isinstance(obj, AIPath):
                self.current_compound.subpaths.append(obj)
                return
        if self.current_group is not None:
            self.current_group.children.append(obj)
        else:
            self._ensure_layer()
            self.current_layer.children.append(obj)

    # ── Path Geometry Handlers ────────────────────────────

    def handle_moveto(self, op: str):
        y = self._pop_float()
        x = self._pop_float()
        self.current_segments.append(
            PathSegment(SegmentType.MOVETO, [Point(x, y)])
        )

    def handle_lineto(self, op: str):
        y = self._pop_float()
        x = self._pop_float()
        smooth = op == "l"
        self.current_segments.append(
            PathSegment(SegmentType.LINETO, [Point(x, y)], smooth=smooth)
        )

    def handle_curveto(self, op: str):
        y3 = self._pop_float()
        x3 = self._pop_float()
        y2 = self._pop_float()
        x2 = self._pop_float()
        y1 = self._pop_float()
        x1 = self._pop_float()
        smooth = op == "c"
        self.current_segments.append(
            PathSegment(
                SegmentType.CURVETO,
                [Point(x1, y1), Point(x2, y2), Point(x3, y3)],
                smooth=smooth,
            )
        )

    def handle_curveto_v(self, op: str):
        """Curveto with first control point = current point."""
        y3 = self._pop_float()
        x3 = self._pop_float()
        y2 = self._pop_float()
        x2 = self._pop_float()
        # First control point is the current point — use last segment's endpoint
        cp = self._current_point()
        smooth = op == "v"
        self.current_segments.append(
            PathSegment(
                SegmentType.CURVETO,
                [Point(cp.x, cp.y), Point(x2, y2), Point(x3, y3)],
                smooth=smooth,
            )
        )

    def handle_curveto_y(self, op: str):
        """Curveto with last control point = endpoint."""
        y2 = self._pop_float()
        x2 = self._pop_float()
        y1 = self._pop_float()
        x1 = self._pop_float()
        # Last control point equals the endpoint
        smooth = op == "y"
        self.current_segments.append(
            PathSegment(
                SegmentType.CURVETO,
                [Point(x1, y1), Point(x2, y2), Point(x2, y2)],
                smooth=smooth,
            )
        )

    def handle_closepath(self, op: str):
        self.current_segments.append(PathSegment(SegmentType.CLOSEPATH))

    def _current_point(self) -> Point:
        """Get the current point from the last segment."""
        for seg in reversed(self.current_segments):
            if seg.points:
                return seg.points[-1]
        return Point(0, 0)

    # ── Path Rendering Handlers ──────────────────────────

    def handle_render(self, op: str):
        """Finalize current path segments into an AIPath object."""
        if not self.current_segments:
            return

        is_closed = op in ("n", "f", "s", "b")
        has_fill = op in ("F", "f", "B", "b")
        has_stroke = op in ("S", "s", "B", "b")
        is_noop = op in ("N", "n")

        if is_closed and self.current_segments:
            # Add closepath if not already present
            if self.current_segments[-1].type != SegmentType.CLOSEPATH:
                self.current_segments.append(PathSegment(SegmentType.CLOSEPATH))

        path = AIPath(
            segments=list(self.current_segments),
            fill=copy.deepcopy(self.graphics_state.fill) if has_fill else None,
            stroke=copy.deepcopy(self.graphics_state.stroke) if has_stroke else None,
            stroke_width=self.graphics_state.stroke_width,
            line_cap=self.graphics_state.line_cap,
            line_join=self.graphics_state.line_join,
            miter_limit=self.graphics_state.miter_limit,
            dash=self.graphics_state.dash,
            closed=is_closed,
            clip=self.graphics_state.clip,
        )

        if not is_noop:
            self._add_object(path)

        self.current_segments = []
        self.graphics_state.clip = False

    # ── Color Handlers ───────────────────────────────────

    def handle_gray_fill(self, op: str):
        g = self._pop_float()
        self.graphics_state.fill = GrayColor(g)

    def handle_gray_stroke(self, op: str):
        g = self._pop_float()
        self.graphics_state.stroke = GrayColor(g)

    def handle_cmyk_fill(self, op: str):
        k = self._pop_float()
        y = self._pop_float()
        m = self._pop_float()
        c = self._pop_float()
        self.graphics_state.fill = CMYKColor(c, m, y, k)

    def handle_cmyk_stroke(self, op: str):
        k = self._pop_float()
        y = self._pop_float()
        m = self._pop_float()
        c = self._pop_float()
        self.graphics_state.stroke = CMYKColor(c, m, y, k)

    def handle_rgb_fill(self, op: str):
        b = self._pop_float()
        g = self._pop_float()
        r = self._pop_float()
        self.graphics_state.fill = RGBColor(r, g, b)

    def handle_rgb_stroke(self, op: str):
        b = self._pop_float()
        g = self._pop_float()
        r = self._pop_float()
        self.graphics_state.stroke = RGBColor(r, g, b)

    def _resolve_spot_name(self, name: str, c: float, m: float, y: float, k: float) -> str:
        """Look up the real spot color name from DSC comments if the stack name is numeric."""
        try:
            float(name)
            is_numeric = True
        except ValueError:
            is_numeric = False

        if is_numeric:
            # Try exact match first, then closest match with tolerance
            cmyk = (c, m, y, k)
            if cmyk in self._custom_colors:
                return self._custom_colors[cmyk]
            # Try fuzzy match (values from stack may differ slightly)
            for key, real_name in self._custom_colors.items():
                if all(abs(a - b) < 0.01 for a, b in zip(cmyk, key)):
                    return real_name
        return name

    def _pop_spot_color_args(self) -> tuple[str, float, float, float, float, float]:
        """Pop spot color args handling both AI formats.

        Real AI files use: c m y k (name) tint x
        Some sources use:  (name) c m y k tint x

        Returns (name, c, m, y, k, tint).
        """
        # Pop the 6 values off the stack
        vals = self._pop_n(6)
        # vals = [first_pushed ... last_pushed] = [v0, v1, v2, v3, v4, v5]
        # Detect format by finding the string (name)
        if isinstance(vals[4], str):
            # Format: c m y k (name) tint
            c, m, y, k = float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3])
            name = str(vals[4])
            tint = float(vals[5])
        elif isinstance(vals[0], str):
            # Format: (name) c m y k tint
            name = str(vals[0])
            c, m, y, k = float(vals[1]), float(vals[2]), float(vals[3]), float(vals[4])
            tint = float(vals[5])
        else:
            # Fallback: assume c m y k (name) tint, name may have been parsed as number
            c, m, y, k = float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3])
            name = str(vals[4])
            tint = float(vals[5])
        return name, c, m, y, k, tint

    def handle_spot_fill(self, op: str):
        """Handle spot color fill — auto-detects arg order."""
        name, c, m, y, k, tint = self._pop_spot_color_args()
        name = self._resolve_spot_name(name, c, m, y, k)
        spot = SpotColor(name=name, cyan=c, magenta=m, yellow=y, black=k, tint=1.0 - tint)
        self.graphics_state.fill = spot
        if not any(s.name == name for s in self.document.spot_colors):
            self.document.spot_colors.append(
                SpotColor(name=name, cyan=c, magenta=m, yellow=y, black=k)
            )

    def handle_spot_stroke(self, op: str):
        """Handle spot color stroke — auto-detects arg order."""
        name, c, m, y, k, tint = self._pop_spot_color_args()
        name = self._resolve_spot_name(name, c, m, y, k)
        spot = SpotColor(name=name, cyan=c, magenta=m, yellow=y, black=k, tint=1.0 - tint)
        self.graphics_state.stroke = spot
        if not any(s.name == name for s in self.document.spot_colors):
            self.document.spot_colors.append(
                SpotColor(name=name, cyan=c, magenta=m, yellow=y, black=k)
            )

    def handle_custom_fill(self, op: str):
        """Handle custom color (AI8+) — consume args and treat as CMYK."""
        # Custom colors have variable args; try to parse as best we can
        self.stack.clear()

    def handle_custom_stroke(self, op: str):
        self.stack.clear()

    # ── Paint Style Handlers ─────────────────────────────

    def handle_line_width(self, op: str):
        self.graphics_state.stroke_width = self._pop_float()

    def handle_line_cap(self, op: str):
        self.graphics_state.line_cap = self._pop_int()

    def handle_line_join(self, op: str):
        self.graphics_state.line_join = self._pop_int()

    def handle_miter_limit(self, op: str):
        self.graphics_state.miter_limit = self._pop_float()

    def handle_dash(self, op: str):
        """Handle dash pattern: [array] offset d"""
        offset = self._pop_float()
        arr = self._pop()
        if isinstance(arr, list):
            self.graphics_state.dash = (arr, offset)
        else:
            self.graphics_state.dash = None

    # ── Graphics State Handlers ──────────────────────────

    def handle_gsave(self, op: str):
        if len(self.state_stack) >= MAX_STATE_STACK:
            logger.warning("Graphics state stack limit reached; ignoring gsave")
            return
        self.state_stack.append(copy.deepcopy(self.graphics_state))

    def handle_grestore(self, op: str):
        if self.state_stack:
            self.graphics_state = self.state_stack.pop()

    def handle_clip(self, op: str):
        self.graphics_state.clip = True

    def handle_concat_matrix(self, op: str):
        f = self._pop_float()
        e = self._pop_float()
        d = self._pop_float()
        c = self._pop_float()
        b = self._pop_float()
        a = self._pop_float()
        new_matrix = Matrix(a, b, c, d, e, f)
        self.graphics_state.transform = self.graphics_state.transform.concat(new_matrix)

    # ── Group Handlers ───────────────────────────────────

    def handle_begin_group(self, op: str):
        if len(self.nesting) >= MAX_NESTING_DEPTH:
            logger.warning("Group nesting depth limit reached; ignoring begin_group")
            return
        group = AIGroup()
        if self.graphics_state.clip:
            group.clipped = True
            self.graphics_state.clip = False
        self.nesting.append(self.current_group)
        self.current_group = group

    def handle_end_group(self, op: str):
        if self.current_group is not None:
            group = self.current_group
            self._strip_knockout_fills(group)
            self.current_group = self.nesting.pop() if self.nesting else None
            self._add_object(group)

    def _strip_knockout_fills(self, group: AIGroup):
        """Remove the leading white knockout fill from expansion groups.

        In AI's expanded appearance format, each expansion group (u...U)
        starts with a white knockout fill followed by the actual colored
        content. The knockout is only needed for print (CMYK ink prevention)
        and causes white bands in SVG.

        Only the FIRST white-filled path is removed (the knockout base).
        Subsequent white shapes are kept as legitimate content.
        """
        if len(group.children) < 2:
            return
        first = group.children[0]
        # Only strip if the first child is a white fill
        if not (isinstance(first, (AIPath, AICompoundPath))
                and first.fill and self._is_white_fill(first.fill)):
            return
        # And the group has at least one non-white fill after it
        has_colored = False
        for child in group.children[1:]:
            if isinstance(child, (AIPath, AICompoundPath)) and child.fill:
                if not self._is_white_fill(child.fill):
                    has_colored = True
                    break
            elif isinstance(child, AIGroup):
                for sub in child.children:
                    if isinstance(sub, (AIPath, AICompoundPath)) and sub.fill:
                        if not self._is_white_fill(sub.fill):
                            has_colored = True
                            break
                if has_colored:
                    break
        if has_colored:
            group.children.pop(0)

    def handle_begin_compound(self, op: str):
        self.current_compound = AICompoundPath()

    def handle_end_compound(self, op: str):
        if self.current_compound is not None:
            compound = self.current_compound
            # Apply fill/stroke from first subpath if not set
            if compound.subpaths:
                if compound.fill is None:
                    compound.fill = compound.subpaths[0].fill
                if compound.stroke is None:
                    compound.stroke = compound.subpaths[0].stroke
                    compound.stroke_width = compound.subpaths[0].stroke_width
            self.current_compound = None
            self._add_object(compound)

    # ── Layer Handlers ───────────────────────────────────

    def handle_begin_layer(self, op: str):
        """Begin a new layer. Args on stack vary by version.

        Real format (AI5+, 14 args):
        visible preview enabled printing dimmed hasMLM colorType colorIndex R G B ?? ?? ?? Lb
        Colors are 0-255 integers.
        """
        args = list(self.stack)
        self.stack.clear()

        # Close any previous layer
        if self.current_layer is not None and self.current_layer not in self.document.layers:
            self.document.layers.append(self.current_layer)

        layer = AILayer()

        # Parse args — format varies but first 4 are consistent
        if len(args) >= 4:
            try:
                layer.visible = bool(int(args[0]))
                layer.locked = not bool(int(args[2]))
                layer.printable = bool(int(args[3]))
            except (ValueError, IndexError, TypeError):
                pass

        # Color at positions 8, 9, 10 (R, G, B as 0-255 ints)
        if len(args) >= 11:
            try:
                r = int(args[8])
                g = int(args[9])
                b = int(args[10])
                # Values are already 0-255
                layer.color = (
                    max(0, min(255, r)),
                    max(0, min(255, g)),
                    max(0, min(255, b)),
                )
            except (ValueError, IndexError, TypeError):
                pass

        self.current_layer = layer

    def handle_end_layer(self, op: str):
        if self.current_layer is not None:
            if self.current_layer not in self.document.layers:
                self.document.layers.append(self.current_layer)
            self.current_layer = None

    def handle_layer_name(self, op: str):
        name = self._pop_str()
        if self.current_layer is not None:
            self.current_layer.name = name

    # ── Text Handlers ────────────────────────────────────

    def handle_begin_text(self, op: str):
        text_type = self._pop_int()
        self._in_text = True
        self.current_text = AIText(text_type=text_type)

    def handle_end_text(self, op: str):
        if self.current_text is not None:
            self.current_text.font = self._text_font
            self.current_text.size = self._text_size
            self.current_text.transform = copy.deepcopy(self._text_transform)
            self.current_text.fill = copy.deepcopy(self.graphics_state.fill)
            self.current_text.stroke = copy.deepcopy(self.graphics_state.stroke)
            self._add_object(self.current_text)
            self.current_text = None
        self._in_text = False

    def handle_text_path(self, op: str):
        """Text path matrix: a b c d tx ty Tp"""
        ty = self._pop_float()
        tx = self._pop_float()
        d = self._pop_float()
        c = self._pop_float()
        b = self._pop_float()
        a = self._pop_float()
        self._text_transform = Matrix(a, b, c, d, tx, ty)

    def handle_end_text_path(self, op: str):
        pass

    def handle_text_render(self, op: str):
        """Render text content."""
        text = self._pop_str()
        if self.current_text is not None:
            self.current_text.content += text

    def handle_text_font(self, op: str):
        """Set text font: (fontname) size Tf"""
        size = self._pop_float()
        font = self._pop_str()
        self._text_font = font
        self._text_size = size
        if font and font not in self.document.fonts_used:
            self.document.fonts_used.append(font)

    # ── Gradient Handlers ────────────────────────────────

    def handle_begin_gradient(self, op: str):
        gradient_type = self._pop_int()
        self._current_gradient_type = gradient_type

    def handle_end_gradient(self, op: str):
        pass

    def handle_begin_gradient_def(self, op: str):
        """Begin gradient definition: (name) type Bd"""
        self._in_gradient_def = True
        self._current_gradient_stops = []

    def handle_end_gradient_def(self, op: str):
        """End gradient definition — store it."""
        self._in_gradient_def = False
        if self._current_gradient_name:
            gradient = GradientColor(
                name=self._current_gradient_name,
                gradient_type=self._current_gradient_type,
                stops=list(self._current_gradient_stops),
            )
            self._gradient_defs[self._current_gradient_name] = gradient

    def handle_gradient_stop(self, op: str):
        """Gradient color stop — format varies by color space."""
        # Simplified: try to parse CMYK stop from stack
        # Full format: midpoint ramptype c m y k 1 Bs (for CMYK)
        args = list(self.stack)
        self.stack.clear()

        if len(args) >= 6:
            try:
                midpoint = float(args[0])
                # Determine color type based on arg count
                if len(args) >= 7:
                    # CMYK: midpoint ramptype c m y k colortype
                    c, m, y, k = float(args[2]), float(args[3]), float(args[4]), float(args[5])
                    color = CMYKColor(c, m, y, k)
                    offset = midpoint / 100.0
                    self._current_gradient_stops.append(
                        GradientStop(offset=offset, color=color, midpoint=0.5)
                    )
            except (ValueError, IndexError):
                pass

    def handle_gradient_geometry(self, op: str):
        """Gradient geometry — angle, length, matrix, etc."""
        # Consume all args
        self.stack.clear()

    # ── Image Handler ────────────────────────────────────

    def handle_raster_image(self, op: str):
        """Handle raster image data.

        Image parameters are on the stack, followed by image data in hex/ASCII85.
        This is complex — for now, create a placeholder.
        """
        # Clear stack — image data is too complex for initial version
        args = list(self.stack)
        self.stack.clear()

        image = AIImage()
        # Try to extract dimensions from args
        for i, arg in enumerate(args):
            if isinstance(arg, (int, float)):
                if i == 0:
                    image.width = int(arg)
                elif i == 1:
                    image.height = int(arg)

        self._add_object(image)

    # ── Stack Manipulation ───────────────────────────────

    def handle_pop(self, op: str):
        self._pop()

    def handle_null(self, op: str):
        self.stack.append(None)

    def handle_true(self, op: str):
        self.stack.append(True)

    def handle_false(self, op: str):
        self.stack.append(False)

    def handle_dup(self, op: str):
        if self.stack:
            self.stack.append(self.stack[-1])

    def handle_exch(self, op: str):
        if len(self.stack) >= 2:
            self.stack[-1], self.stack[-2] = self.stack[-2], self.stack[-1]

    def _is_white_fill(self, fill) -> bool:
        """Check if a fill color is white (knockout base fill)."""
        if fill is None:
            return False
        if isinstance(fill, SpotColor) and fill.name == "White":
            return True
        if isinstance(fill, CMYKColor):
            return fill.cyan == 0 and fill.magenta == 0 and fill.yellow == 0 and fill.black == 0
        if isinstance(fill, GrayColor):
            return fill.gray >= 1.0
        if isinstance(fill, RGBColor):
            return fill.red >= 1.0 and fill.green >= 1.0 and fill.blue >= 1.0
        return False

    def handle_appearance_style(self, op: str):
        """Handle As (appearance style) — consume arg."""
        self._pop_int()

    def handle_appearance_end(self, op: str):
        """Handle Ae (appearance end) — consume arg."""
        self._pop_int()

    def handle_noop(self, op: str):
        """No-op handler for operators we recognize but don't process.

        Consumes the declared arg_count from the stack so unconsumed
        values don't accumulate and corrupt subsequent operators.
        """
        op_def = get_operator(op)
        if op_def is not None and op_def.arg_count is not None and op_def.arg_count > 0:
            self._pop_n(op_def.arg_count)

    # ── Comment Handlers ─────────────────────────────────

    def _handle_comment(self, text: str):
        """Process DSC and AI-specific comments."""
        # Detect prolog/setup sections — suppress object creation during these
        if text.startswith("%%BeginProlog") or text.startswith("%%BeginSetup"):
            self._in_setup = True
            return

        if text.startswith("%%EndSetup"):
            self._in_setup = False
            self.stack.clear()
            self.current_group = None
            self.current_compound = None
            self.nesting.clear()
            self.current_segments.clear()
            return

        if text.startswith("%%BoundingBox:"):
            self._parse_bounding_box(text)
        elif text.startswith("%%Title:"):
            self.document.title = text[8:].strip().strip("()")
        elif text.startswith("%%Creator:"):
            self.document.creator = text[10:].strip()
        elif text.startswith("%AI5_FileFormat"):
            version_match = re.search(r"(\d+\.?\d*)", text)
            if version_match:
                self.document.version = f"AI {version_match.group(1)}"
        elif text.startswith("%%CMYKCustomColor:") or text.startswith("%%+ "):
            self._parse_custom_color(text)
        elif text.startswith("%%DocumentCustomColors:"):
            self._parse_document_custom_colors(text)
        elif text.startswith("%%DocumentProcessColors:"):
            colors_str = text[24:].strip()
            if "Cyan" in colors_str:
                self.document.color_mode = "CMYK"
            elif "Red" in colors_str:
                self.document.color_mode = "RGB"

    def _handle_pseudo_comment(self, text: str):
        """Process pseudo-comment operators like %_Bs, %_Br, %AI..."""
        # Handle %AI comments that carry metadata
        if text.startswith("%AI5_BeginLayer"):
            self._in_setup = False
            self.stack.clear()  # Clear any prolog junk from the stack
            # Reset group/compound state — binary data in setup sections
            # can produce imbalanced group operators that leave stale state
            self.current_group = None
            self.current_compound = None
            self.nesting.clear()
            self.current_segments.clear()
            return
        if text.startswith("%AI5_FileFormat"):
            # Extract version number after the keyword (e.g., "%AI5_FileFormat 14.0")
            suffix = text[len("%AI5_FileFormat"):]
            version_match = re.search(r"(\d+\.?\d*)", suffix)
            if version_match:
                self.document.version = f"AI {version_match.group(1)}"
            return
        if text.startswith("%AI8_CreatorVersion:"):
            self.document.metadata["creator_version"] = text.split(":", 1)[1].strip()
            return
        if text.startswith("%AI5_NumLayers:"):
            return  # Informational only
        if text.startswith("%AI9_ColorModel:"):
            model = text.split(":", 1)[1].strip()
            if model == "2":
                self.document.color_mode = "CMYK"
            elif model == "1":
                self.document.color_mode = "RGB"
            return

        # Handle %_ pseudo-operators (revisable form)
        # The %_ content IS the real editable path data. We re-tokenize
        # and dispatch through the same handlers as regular operators.
        if text.startswith("%_"):
            _parts = text[2:].strip().split()
            op = _parts[0] if _parts else ""
            if op == "Bs" or op == "BS":
                parts = text[2:].strip().split()
                if len(parts) >= 7:
                    try:
                        offset = float(parts[1])
                        c = float(parts[3])
                        m = float(parts[4])
                        y = float(parts[5])
                        k = float(parts[6])
                        color = CMYKColor(c, m, y, k)
                        self._current_gradient_stops.append(
                            GradientStop(offset=offset / 100.0, color=color)
                        )
                    except (ValueError, IndexError):
                        pass
            elif op == "Bd":
                parts = text[2:].strip().split()
                if len(parts) >= 3:
                    self._current_gradient_name = parts[1].strip("()")
                    self._in_gradient_def = True
                    self._current_gradient_stops = []
            elif op == "BD":
                self.handle_end_gradient_def("BD")

    def _parse_custom_color(self, text: str):
        """Parse %%CMYKCustomColor or %%+ continuation line.

        Format: ``c m y k (Name)`` — four floats followed by a parenthesized name.
        """
        # Strip the prefix
        if text.startswith("%%CMYKCustomColor:"):
            body = text[18:].strip()
        elif text.startswith("%%+ "):
            body = text[4:].strip()
        else:
            return

        # Extract parenthesized name(s) and CMYK values
        # There may be multiple color entries on one line (each: c m y k (Name))
        while body:
            match = re.match(
                r'([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+\(([^)]*)\)',
                body,
            )
            if not match:
                break
            c, m, y, k = float(match.group(1)), float(match.group(2)), float(match.group(3)), float(match.group(4))
            name = match.group(5)
            self._custom_colors[(c, m, y, k)] = name
            logger.debug(f"Custom color: ({c}, {m}, {y}, {k}) -> {name}")
            body = body[match.end():].strip()

    def _parse_document_custom_colors(self, text: str):
        """Parse %%DocumentCustomColors: (Name1) (Name2) ..."""
        # These are just name listings; we store them for reference but the
        # CMYK mapping comes from %%CMYKCustomColor lines
        pass

    def _parse_bounding_box(self, text: str):
        """Parse %%BoundingBox: llx lly urx ury"""
        match = re.search(r"%%BoundingBox:\s*(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)", text)
        if match:
            from ..model.geometry import BoundingBox
            llx, lly, urx, ury = [float(x) for x in match.groups()]
            self.document.bounding_box = BoundingBox(llx, lly, urx - llx, ury - lly)

    def _extract_metadata(self):
        """Extract any remaining metadata."""
        if not self.document.version:
            self.document.version = "AI (unknown version)"
        if self._unknown_operators:
            self.document.metadata["unknown_operators"] = sorted(self._unknown_operators)


def parse_ai(tokens: Iterator[Token]) -> AIDocument:
    """Convenience function to parse a token stream into an AIDocument."""
    parser = AIParser()
    return parser.parse(tokens)
