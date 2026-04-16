"""AI operator definitions — 130+ PGF PostScript operators.

Based on the AI7 File Format Spec and reverse-engineering of AI9+ operators.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OperatorDef:
    name: str
    arg_count: int | None  # None = variable args
    arg_types: list[type] | None  # Expected types from stack; None = variable
    handler: str  # Method name on parser


# Complete operator registry
OPERATORS: dict[str, OperatorDef] = {
    # ── Path Geometry ──────────────────────────────────────
    "m": OperatorDef("moveto", 2, [float, float], "handle_moveto"),
    "l": OperatorDef("lineto_smooth", 2, [float, float], "handle_lineto"),
    "L": OperatorDef("lineto_corner", 2, [float, float], "handle_lineto"),
    "c": OperatorDef("curveto_smooth", 6, [float] * 6, "handle_curveto"),
    "C": OperatorDef("curveto_corner", 6, [float] * 6, "handle_curveto"),
    "v": OperatorDef("curveto_v_smooth", 4, [float] * 4, "handle_curveto_v"),
    "V": OperatorDef("curveto_v_corner", 4, [float] * 4, "handle_curveto_v"),
    "y": OperatorDef("curveto_y_smooth", 4, [float] * 4, "handle_curveto_y"),
    "Y": OperatorDef("curveto_y_corner", 4, [float] * 4, "handle_curveto_y"),
    "H": OperatorDef("closepath", 0, [], "handle_closepath"),

    # ── Path Rendering ─────────────────────────────────────
    "N": OperatorDef("path_noop_open", 0, [], "handle_render"),
    "n": OperatorDef("path_noop_closed", 0, [], "handle_render"),
    "F": OperatorDef("fill_open", 0, [], "handle_render"),
    "f": OperatorDef("fill_closed", 0, [], "handle_render"),
    "S": OperatorDef("stroke_open", 0, [], "handle_render"),
    "s": OperatorDef("stroke_closed", 0, [], "handle_render"),
    "B": OperatorDef("fill_stroke_open", 0, [], "handle_render"),
    "b": OperatorDef("fill_stroke_closed", 0, [], "handle_render"),

    # ── Colors ─────────────────────────────────────────────
    # Grayscale
    "g": OperatorDef("gray_fill", 1, [float], "handle_gray_fill"),
    "G": OperatorDef("gray_stroke", 1, [float], "handle_gray_stroke"),
    # CMYK
    "k": OperatorDef("cmyk_fill", 4, [float] * 4, "handle_cmyk_fill"),
    "K": OperatorDef("cmyk_stroke", 4, [float] * 4, "handle_cmyk_stroke"),
    # RGB (AI extended)
    "Xa": OperatorDef("rgb_fill", 3, [float] * 3, "handle_rgb_fill"),
    "XA": OperatorDef("rgb_stroke", 3, [float] * 3, "handle_rgb_stroke"),
    # Spot colors
    "x": OperatorDef("spot_fill", None, None, "handle_spot_fill"),
    "X": OperatorDef("spot_stroke", None, None, "handle_spot_stroke"),
    # Custom color (AI8+)
    "Xx": OperatorDef("custom_fill", None, None, "handle_custom_fill"),
    "XX": OperatorDef("custom_stroke", None, None, "handle_custom_stroke"),

    # ── Paint Style ────────────────────────────────────────
    "w": OperatorDef("line_width", 1, [float], "handle_line_width"),
    "J": OperatorDef("line_cap", 1, [int], "handle_line_cap"),
    "j": OperatorDef("line_join", 1, [int], "handle_line_join"),
    "M": OperatorDef("miter_limit", 1, [float], "handle_miter_limit"),
    "d": OperatorDef("dash", None, None, "handle_dash"),
    "i": OperatorDef("flatness", 1, [float], "handle_noop"),
    "D": OperatorDef("setdash_ai", None, None, "handle_dash"),

    # ── Graphics State ─────────────────────────────────────
    "q": OperatorDef("gsave", 0, [], "handle_gsave"),
    "Q": OperatorDef("grestore", 0, [], "handle_grestore"),
    "W": OperatorDef("clip", 0, [], "handle_clip"),
    "cm": OperatorDef("concat_matrix", 6, [float] * 6, "handle_concat_matrix"),

    # ── Groups ─────────────────────────────────────────────
    "u": OperatorDef("begin_group", 0, [], "handle_begin_group"),
    "U": OperatorDef("end_group", 0, [], "handle_end_group"),
    "*u": OperatorDef("begin_compound", 0, [], "handle_begin_compound"),
    "*U": OperatorDef("end_compound", 0, [], "handle_end_compound"),

    # ── Layers ─────────────────────────────────────────────
    "Lb": OperatorDef("begin_layer", None, None, "handle_begin_layer"),
    "LB": OperatorDef("end_layer", 0, [], "handle_end_layer"),
    "Ln": OperatorDef("layer_name", 1, [str], "handle_layer_name"),

    # ── Text ───────────────────────────────────────────────
    "To": OperatorDef("begin_text", 1, [int], "handle_begin_text"),
    "TO": OperatorDef("end_text", 0, [], "handle_end_text"),
    "Tp": OperatorDef("text_path", 6, [float] * 6, "handle_text_path"),
    "TP": OperatorDef("end_text_path", 0, [], "handle_end_text_path"),
    "Tx": OperatorDef("text_render", 1, [str], "handle_text_render"),
    "TX": OperatorDef("text_render_end", 0, [], "handle_noop"),
    "Tf": OperatorDef("text_font", 2, [str, float], "handle_text_font"),
    "Tj": OperatorDef("text_show", 1, [str], "handle_text_render"),
    "TJ": OperatorDef("text_show_kerned", None, None, "handle_noop"),
    "Tk": OperatorDef("text_tracking", 2, [float, float], "handle_noop"),
    "Tc": OperatorDef("text_char_spacing", 1, [float], "handle_noop"),
    "Tw": OperatorDef("text_word_spacing", 1, [float], "handle_noop"),
    "Ts": OperatorDef("text_rise", 1, [float], "handle_noop"),
    "Ti": OperatorDef("text_indent", 1, [float], "handle_noop"),
    "Tz": OperatorDef("text_horiz_scale", 1, [float], "handle_noop"),
    "TA": OperatorDef("text_alignment", None, None, "handle_noop"),
    "Tq": OperatorDef("text_hanging_punct", None, None, "handle_noop"),

    # ── Gradients ──────────────────────────────────────────
    "Bb": OperatorDef("begin_gradient", 1, [int], "handle_begin_gradient"),
    "BB": OperatorDef("end_gradient", 0, [], "handle_end_gradient"),
    "Bd": OperatorDef("begin_gradient_def", None, None, "handle_begin_gradient_def"),
    "BD": OperatorDef("end_gradient_def", 0, [], "handle_end_gradient_def"),
    "Bg": OperatorDef("gradient_geometry", None, None, "handle_gradient_geometry"),
    "Bs": OperatorDef("gradient_stop", None, None, "handle_gradient_stop"),
    "BR": OperatorDef("gradient_ramp", None, None, "handle_noop"),
    "Bm": OperatorDef("gradient_midpoint", None, None, "handle_noop"),

    # ── Patterns ───────────────────────────────────────────
    "E": OperatorDef("begin_pattern", None, None, "handle_noop"),
    "e": OperatorDef("end_pattern", 0, [], "handle_noop"),

    # ── Symbols ────────────────────────────────────────────
    "AI5_SetPalette": OperatorDef("set_palette", None, None, "handle_noop"),

    # ── Raster Images ──────────────────────────────────────
    "XI": OperatorDef("raster_image", None, None, "handle_raster_image"),

    # ── Placed/Linked Files ────────────────────────────────
    "'": OperatorDef("placed_file", None, None, "handle_noop"),

    # ── Document Structure ─────────────────────────────────
    "Adobe_Illustrator_AI5": OperatorDef("ai5_procset", 1, [float], "handle_noop"),
    "Adobe_ctte": OperatorDef("ctte_procset", None, None, "handle_noop"),
    "Adobe_level2_AI5": OperatorDef("level2_procset", None, None, "handle_noop"),
    "Adobe_ColorImage_AI6": OperatorDef("colorimage_procset", None, None, "handle_noop"),
    "Adobe_shading_AI8": OperatorDef("shading_procset", None, None, "handle_noop"),

    # ── Misc Operators ─────────────────────────────────────
    "pop": OperatorDef("pop", 0, [], "handle_pop"),
    "def": OperatorDef("define", 0, [], "handle_noop"),
    "exec": OperatorDef("exec", 0, [], "handle_noop"),
    "null": OperatorDef("null", 0, [], "handle_null"),
    "true": OperatorDef("true", 0, [], "handle_true"),
    "false": OperatorDef("false", 0, [], "handle_false"),
    "bind": OperatorDef("bind", 0, [], "handle_noop"),
    "dup": OperatorDef("dup", 0, [], "handle_dup"),
    "exch": OperatorDef("exch", 0, [], "handle_exch"),
    "copy": OperatorDef("copy", 1, [int], "handle_noop"),
    "index": OperatorDef("index", 1, [int], "handle_noop"),
    "roll": OperatorDef("roll", 2, [int, int], "handle_noop"),
    "cleartomark": OperatorDef("cleartomark", 0, [], "handle_noop"),
    "counttomark": OperatorDef("counttomark", 0, [], "handle_noop"),
    "mark": OperatorDef("mark", 0, [], "handle_noop"),
    "setgray": OperatorDef("setgray", 1, [float], "handle_noop"),
    "setrgbcolor": OperatorDef("setrgbcolor", 3, [float] * 3, "handle_noop"),
    "setcmykcolor": OperatorDef("setcmykcolor", 4, [float] * 4, "handle_noop"),
    "currentpoint": OperatorDef("currentpoint", 0, [], "handle_noop"),
    "moveto": OperatorDef("ps_moveto", 2, [float, float], "handle_noop"),
    "lineto": OperatorDef("ps_lineto", 2, [float, float], "handle_noop"),
    "curveto": OperatorDef("ps_curveto", 6, [float] * 6, "handle_noop"),
    "closepath": OperatorDef("ps_closepath", 0, [], "handle_noop"),
    "fill": OperatorDef("ps_fill", 0, [], "handle_noop"),
    "stroke": OperatorDef("ps_stroke", 0, [], "handle_noop"),
    "newpath": OperatorDef("ps_newpath", 0, [], "handle_noop"),
    "gsave": OperatorDef("ps_gsave", 0, [], "handle_noop"),
    "grestore": OperatorDef("ps_grestore", 0, [], "handle_noop"),
    "showpage": OperatorDef("ps_showpage", 0, [], "handle_noop"),
    "translate": OperatorDef("ps_translate", 2, [float, float], "handle_noop"),
    "scale": OperatorDef("ps_scale", 2, [float, float], "handle_noop"),
    "rotate": OperatorDef("ps_rotate", 1, [float], "handle_noop"),
    "concat": OperatorDef("ps_concat", None, None, "handle_noop"),
    "setlinewidth": OperatorDef("ps_setlinewidth", 1, [float], "handle_noop"),
    "setlinecap": OperatorDef("ps_setlinecap", 1, [int], "handle_noop"),
    "setlinejoin": OperatorDef("ps_setlinejoin", 1, [int], "handle_noop"),
    "setmiterlimit": OperatorDef("ps_setmiterlimit", 1, [float], "handle_noop"),
    "setdash": OperatorDef("ps_setdash", None, None, "handle_noop"),
    "clip": OperatorDef("ps_clip", 0, [], "handle_noop"),
    "image": OperatorDef("ps_image", None, None, "handle_noop"),
    "colorimage": OperatorDef("ps_colorimage", None, None, "handle_noop"),

    # ── Opacity (AI9+) ────────────────────────────────────
    "Ap": OperatorDef("opacity_attrs", None, None, "handle_noop"),

    # ── Overprint ──────────────────────────────────────────
    "O": OperatorDef("overprint_fill", 1, [int], "handle_noop"),
    "R": OperatorDef("overprint_stroke", 1, [int], "handle_noop"),

    # ── Winding Rule ───────────────────────────────────────
    "Xw": OperatorDef("winding_rule", 1, [int], "handle_noop"),

    # ── Extended Paint Style (AI8+) ────────────────────
    "XR": OperatorDef("xr_paint_style", 1, [int], "handle_noop"),
    "XW": OperatorDef("xw_paint_style", 2, None, "handle_noop"),
    "Xd": OperatorDef("xd_paint_style", None, None, "handle_noop"),
    "Xm": OperatorDef("xm_paint_style", None, None, "handle_noop"),
    "Xs": OperatorDef("xs_paint_style", None, None, "handle_noop"),
    "Xy": OperatorDef("xy_paint_style", 5, [float] * 5, "handle_noop"),
    "XS": OperatorDef("xs_stroke_style", None, None, "handle_noop"),

    # ── Appearance / Effects (AI9+) ────────────────────
    "Ae": OperatorDef("appearance_end", 1, [int], "handle_appearance_end"),
    "AE": OperatorDef("appearance_expand", 1, [int], "handle_noop"),
    "As": OperatorDef("appearance_style", 1, [int], "handle_appearance_style"),
    "A": OperatorDef("appearance_a", 1, [int], "handle_noop"),
    "Ar": OperatorDef("appearance_ref", None, None, "handle_noop"),

    # ── Encoding / Setup ──────────────────────────────
    "TE": OperatorDef("text_encoding", None, None, "handle_noop"),
    "TZ": OperatorDef("text_zap_font", None, None, "handle_noop"),
    "Np": OperatorDef("nonprointing_begin", 0, [], "handle_noop"),
    "NP": OperatorDef("nonprointing_end", 0, [], "handle_noop"),

    # ── Pattern/Brush ──────────────────────────────────
    "Pb": OperatorDef("pattern_brush_begin", None, None, "handle_noop"),
    "PB": OperatorDef("pattern_brush_end", 0, [], "handle_noop"),
    "Pc": OperatorDef("pattern_color", None, None, "handle_noop"),
    "Pg": OperatorDef("pattern_gradient", None, None, "handle_noop"),
    "p": OperatorDef("pattern_fill", None, None, "handle_noop"),

    # ── Blend/Live Color ───────────────────────────────
    "Bc": OperatorDef("blend_color", None, None, "handle_noop"),
    "Bh": OperatorDef("blend_highlight", None, None, "handle_noop"),
    "Bn": OperatorDef("blend_name", None, None, "handle_noop"),

    # ── Page Annotation ────────────────────────────────
    "annotatepage": OperatorDef("annotate_page", None, None, "handle_noop"),

    # ── Punctuation tokens from gradient ramp data ─────
    ",": OperatorDef("comma", 0, [], "handle_noop"),
    ":": OperatorDef("colon", 0, [], "handle_noop"),
    ";": OperatorDef("semicolon", 0, [], "handle_noop"),
    "-": OperatorDef("dash_char", 0, [], "handle_noop"),
    ".": OperatorDef("dot_char", 0, [], "handle_noop"),
}


def get_operator(name: str) -> OperatorDef | None:
    """Look up an operator definition by name."""
    return OPERATORS.get(name)
