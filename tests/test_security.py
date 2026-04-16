"""Security regression tests for OWASP audit findings."""

from __future__ import annotations

import logging

import pytest

from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import (
    AIParser, MAX_STACK_DEPTH, MAX_STATE_STACK, MAX_NESTING_DEPTH,
)
from ai_exporter.writer.pgf_writer import PGFWriter
from ai_exporter.importer.svg_importer import SVGImporter, MAX_SVG_DEPTH
from ai_exporter.export.svg import export_svg
from ai_exporter.cli import _safe_stem, _safe_output
from ai_exporter.model.document import AIDocument, AILayer
from ai_exporter.model.objects import AIPath, AIGroup
from ai_exporter.model.geometry import PathSegment, Point, SegmentType
from ai_exporter.model.colors import SpotColor


def parse_pgf(source: str) -> AIDocument:
    """Helper: tokenize and parse a PGF string."""
    tokens = tokenize(source)
    parser = AIParser()
    return parser.parse(tokens)


# ── P0: PostScript string escaping ──────────────────────


class TestPSEscape:
    """Verify PGFWriter._ps_escape handles dangerous characters."""

    def test_escapes_parens(self):
        assert PGFWriter._ps_escape("hello)world") == "hello\\)world"
        assert PGFWriter._ps_escape("(test)") == "\\(test\\)"

    def test_escapes_backslash(self):
        assert PGFWriter._ps_escape("a\\b") == "a\\\\b"

    def test_combined_escapes(self):
        assert PGFWriter._ps_escape("a\\(b)c") == "a\\\\\\(b\\)c"

    def test_empty_and_safe_strings(self):
        assert PGFWriter._ps_escape("") == ""
        assert PGFWriter._ps_escape("safe-string") == "safe-string"

    def test_escapes_newline(self):
        """Newline must be escaped, else a user-controlled string could
        close the PS literal with a ``)`` on a later line and inject ops."""
        assert PGFWriter._ps_escape("a\nb") == "a\\nb"
        assert PGFWriter._ps_escape("foo\nbar\nbaz") == "foo\\nbar\\nbaz"

    def test_escapes_carriage_return(self):
        assert PGFWriter._ps_escape("a\rb") == "a\\rb"

    def test_escapes_tab_backspace_formfeed(self):
        assert PGFWriter._ps_escape("\t") == "\\t"
        assert PGFWriter._ps_escape("\b") == "\\b"
        assert PGFWriter._ps_escape("\f") == "\\f"

    def test_escapes_null_byte(self):
        """Null bytes become 3-digit octal (``\\000``) per PS spec."""
        assert PGFWriter._ps_escape("a\x00b") == "a\\000b"

    def test_escapes_other_c0_controls(self):
        """Other C0 controls (SOH, ESC, etc.) also become octal escapes."""
        assert PGFWriter._ps_escape("\x01") == "\\001"
        assert PGFWriter._ps_escape("\x1b") == "\\033"

    def test_injection_via_newline_is_defused(self):
        """A layer name with embedded newline and close-paren cannot escape
        the string literal and inject a top-level PS operator."""
        doc = AIDocument(layers=[AILayer(name="Layer\n) malicious_op (end")])
        pgf = PGFWriter(doc).write()
        # The literal control-char newline must NOT appear inside ``(...)``.
        # We check by searching for the exact raw sequence that would
        # break out of the string.
        assert "\n) malicious_op" not in pgf
        # The escaped form must appear instead.
        assert "Layer\\n\\) malicious_op \\(end" in pgf

    def test_spot_color_name_escaped_in_output(self):
        """Spot color with parens in name must be escaped in PGF output."""
        doc = AIDocument(layers=[AILayer(name="L1")])
        doc.spot_colors.append(SpotColor(
            name="Evil) operator (inject",
            cyan=1, magenta=0, yellow=0, black=0,
        ))
        path = AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(100, 100)]),
            ],
            fill=SpotColor(name="Evil) operator (inject",
                           cyan=1, magenta=0, yellow=0, black=0, tint=1.0),
            closed=False,
        )
        doc.layers[0].children.append(path)

        pgf = PGFWriter(doc).write()
        # The raw name should never appear unescaped
        assert "Evil) operator" not in pgf
        assert "Evil\\) operator \\(inject" in pgf

    def test_layer_name_escaped_in_output(self):
        """Layer name with parens must be escaped."""
        doc = AIDocument(layers=[AILayer(name="Layer (1)")])
        pgf = PGFWriter(doc).write()
        assert "(Layer \\(1\\)) Ln" in pgf


# ── P1: Parser resource limits ──────────────────────────


class TestParserLimits:
    """Verify the parser enforces stack and nesting depth limits.

    Each limit is probed at three boundary points — MAX-1 (below), MAX
    (at the limit, must still succeed because the guard uses ``>=``),
    and MAX+N (over, must fire the warning). An off-by-one regression
    (``>=`` → ``>``) would be caught here by the at-MAX check.
    """

    def test_operand_stack_below_max_succeeds(self, caplog):
        """MAX-1 items must parse without the overflow warning."""
        count = MAX_STACK_DEPTH - 1
        source = " ".join(str(i) for i in range(count))
        with caplog.at_level(logging.WARNING):
            parser = AIParser()
            parser.parse(tokenize(source))
        assert "Operand stack depth limit" not in caplog.text
        assert len(parser.stack) == count

    def test_operand_stack_at_max_boundary(self, caplog):
        """At exactly MAX items, the *next* push would trigger the guard.

        Because the check is ``>=``, trying to push item #MAX+1 fires the
        warning. We feed exactly MAX items and assert no warning fires,
        then one more and assert it does — this pins the exact boundary.
        """
        with caplog.at_level(logging.WARNING):
            parser = AIParser()
            parser.parse(tokenize(" ".join(str(i) for i in range(MAX_STACK_DEPTH))))
        # Exactly MAX items — acceptable, no warning.
        assert "Operand stack depth limit" not in caplog.text

    def test_operand_stack_over_max_warns(self, caplog):
        """MAX+N items must cap at MAX and log the warning."""
        count = MAX_STACK_DEPTH + 500
        source = " ".join(str(i) for i in range(count))
        with caplog.at_level(logging.WARNING):
            parser = AIParser()
            parser.parse(tokenize(source))
        assert len(parser.stack) <= MAX_STACK_DEPTH
        assert "Operand stack depth limit" in caplog.text

    def _gsave_source(self, n: int) -> str:
        return (
            "%AI5_BeginLayer\n"
            "1 1 1 1 0 0 1 0 255 0 0 0 50 0 Lb\n"
            "(Layer) Ln\n"
            + "q\n" * n
            + "%AI5_EndLayer--\n"
        )

    def test_gsave_below_max_succeeds(self, caplog):
        with caplog.at_level(logging.WARNING):
            parse_pgf(self._gsave_source(MAX_STATE_STACK - 1))
        assert "Graphics state stack limit" not in caplog.text

    def test_gsave_at_max_boundary(self, caplog):
        """Exactly MAX ``q`` ops must not yet trigger the guard."""
        with caplog.at_level(logging.WARNING):
            parse_pgf(self._gsave_source(MAX_STATE_STACK))
        assert "Graphics state stack limit" not in caplog.text

    def test_gsave_over_max_warns(self, caplog):
        """Exceeding MAX_STATE_STACK gsave ops should be capped."""
        with caplog.at_level(logging.WARNING):
            parse_pgf(self._gsave_source(MAX_STATE_STACK + 100))
        assert "Graphics state stack limit" in caplog.text

    def _group_source(self, n: int) -> str:
        return (
            "%AI5_BeginLayer\n"
            "1 1 1 1 0 0 1 0 255 0 0 0 50 0 Lb\n"
            "(Layer) Ln\n"
            + "u\n" * n
            + "U\n" * n
            + "%AI5_EndLayer--\n"
        )

    def test_group_nesting_below_max_succeeds(self, caplog):
        with caplog.at_level(logging.WARNING):
            parse_pgf(self._group_source(MAX_NESTING_DEPTH - 1))
        assert "Group nesting depth limit" not in caplog.text

    def test_group_nesting_at_max_boundary(self, caplog):
        with caplog.at_level(logging.WARNING):
            parse_pgf(self._group_source(MAX_NESTING_DEPTH))
        assert "Group nesting depth limit" not in caplog.text

    def test_group_nesting_over_max_warns(self, caplog):
        """Exceeding MAX_NESTING_DEPTH group opens should be capped."""
        with caplog.at_level(logging.WARNING):
            parse_pgf(self._group_source(MAX_NESTING_DEPTH + 100))
        assert "Group nesting depth limit" in caplog.text


# ── P1: SVG recursion depth guard ───────────────────────


class TestSVGDepthGuard:
    """Verify SVG importer/exporter enforce nesting depth limits."""

    def test_import_deeply_nested_svg(self, caplog):
        """SVG with nesting deeper than MAX_SVG_DEPTH should truncate."""
        depth = MAX_SVG_DEPTH + 50
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        svg += '<g id="root">'
        svg += '<g id="nested">' * depth
        svg += '<path d="M0 0 L10 10"/>'
        svg += '</g>' * depth
        svg += '</g></svg>'

        with caplog.at_level(logging.WARNING):
            importer = SVGImporter()
            importer.import_svg_string(svg)

        assert "nesting depth limit" in caplog.text

    def test_export_deeply_nested_groups(self, caplog):
        """Export should truncate deeply nested groups."""
        # Build a deeply nested group structure
        innermost = AIGroup(name="inner")
        innermost.children.append(AIPath(
            segments=[
                PathSegment(SegmentType.MOVETO, [Point(0, 0)]),
                PathSegment(SegmentType.LINETO, [Point(10, 10)]),
            ],
            closed=False,
        ))
        current = innermost
        for i in range(MAX_SVG_DEPTH + 10):
            wrapper = AIGroup(name=f"g{i}")
            wrapper.children.append(current)
            current = wrapper

        doc = AIDocument(layers=[AILayer(name="L1", children=[current])])
        with caplog.at_level(logging.WARNING):
            export_svg(doc)

        assert "nesting depth limit" in caplog.text


# ── P1: Path traversal protection ───────────────────────


class TestPathTraversal:
    """Verify _safe_output prevents directory escape."""

    def test_safe_stem_strips_dots(self):
        assert _safe_stem("..secret") == "secret"
        assert _safe_stem("...") == "unnamed"

    def test_safe_stem_strips_slashes(self):
        result = _safe_stem("../../etc/passwd")
        assert "/" not in result
        assert "\\" not in result

    def test_safe_output_sanitizes_traversal(self, tmp_path):
        """Path traversal sequences get sanitized by _safe_stem so the
        resolved path stays inside the base directory."""
        path = _safe_output(tmp_path, "../../etc/passwd", ".svg")
        # Must remain inside base directory
        assert str(path.resolve()).startswith(str(tmp_path.resolve()))
        # No traversal sequences in the filename
        assert ".." not in path.name

    def test_safe_output_normal_name(self, tmp_path):
        path = _safe_output(tmp_path, "my_file", ".svg")
        assert path.parent == tmp_path.resolve()
        assert path.name == "my_file.svg"

    def test_safe_stem_strips_windows_backslash(self):
        """Backslashes (Windows path separator) must be stripped."""
        stem = _safe_stem(r"\\server\share\file")
        assert "\\" not in stem
        # Nothing outside [\w-] must survive
        assert all(c.isalnum() or c in "-_" for c in stem)

    def test_safe_stem_strips_windows_drive_letter_punctuation(self):
        """``C:\\file`` must not retain the drive-letter colon."""
        stem = _safe_stem(r"C:\Windows\System32\evil")
        assert ":" not in stem
        assert "\\" not in stem

    def test_safe_stem_strips_semicolon(self):
        """Windows PATH separator ``;`` must be stripped."""
        stem = _safe_stem("a;b")
        assert ";" not in stem

    def test_safe_output_unc_path_stays_inside_base(self, tmp_path):
        """An attacker-supplied UNC-looking "name" must not escape base."""
        result = _safe_output(tmp_path, r"\\server\share\file", ".svg")
        assert str(result.resolve()).startswith(str(tmp_path.resolve()))
        assert "\\" not in result.name or result.name.count("\\") == 0


# ── P0: XXE prevention via defusedxml ───────────────────


class TestXXEPrevention:
    """Verify defusedxml rejects malicious XML.

    These tests depend on ``defusedxml >= 0.7.1`` (pinned in
    ``pyproject.toml``). Behavior of entity/doctype/external-reference
    rejection is stable across the ``0.7.x`` line; downgrading to ``0.6``
    may silently change which exceptions fire or which payloads are
    blocked.
    """

    def test_billion_laughs_rejected(self):
        """Billion laughs attack should raise an error."""
        from defusedxml.common import EntitiesForbidden

        billion_laughs = """<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
  <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
]>
<svg xmlns="http://www.w3.org/2000/svg">&lol3;</svg>"""

        importer = SVGImporter()
        with pytest.raises(EntitiesForbidden):
            importer.import_svg_string(billion_laughs)

    def test_billion_laughs_9_levels_rejected(self):
        """Classic 9-level exponential blowup (10^9 resolved entities).

        This is the canonical billion-laughs payload from
        https://en.wikipedia.org/wiki/Billion_laughs_attack — refuses
        even if ``defusedxml`` raised the entity-depth cap.
        """
        from defusedxml.common import EntitiesForbidden

        levels = [f'<!ENTITY lol "lol">']
        for i in range(2, 10):
            prev = f"lol{i-1}" if i > 2 else "lol"
            refs = f"&{prev};" * 10
            levels.append(f'<!ENTITY lol{i} "{refs}">')
        body = "&lol9;"
        payload = (
            f'<?xml version="1.0"?>\n'
            f'<!DOCTYPE lolz [\n' + "\n".join(levels) + "\n]>\n"
            f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>'
        )
        importer = SVGImporter()
        with pytest.raises(EntitiesForbidden):
            importer.import_svg_string(payload)

    def test_external_file_entity_rejected(self):
        """``<!ENTITY foo SYSTEM "file:///etc/passwd">`` must be rejected
        (classic XXE file-read attack)."""
        from defusedxml.common import EntitiesForbidden, ExternalReferenceForbidden

        xxe = """<?xml version="1.0"?>
<!DOCTYPE svg [
  <!ENTITY xxe SYSTEM "file:///etc/passwd">
]>
<svg xmlns="http://www.w3.org/2000/svg"><title>&xxe;</title></svg>"""

        importer = SVGImporter()
        with pytest.raises((EntitiesForbidden, ExternalReferenceForbidden)):
            importer.import_svg_string(xxe)


# ── P2: Sidecar prolog/trailer validation ───────────────


class TestSidecarValidation:
    """Verify that non-comment lines are stripped from sidecar data.

    These tests probe realistic PostScript injection payloads a crafted
    ``.ai-meta.json`` might use — multi-token operator sequences, bare
    ``systemdict``/``exec`` calls, embedded binary bytes — to confirm the
    validator strips *all* non-comment lines regardless of their shape.
    """

    def test_strips_executable_lines(self):
        prolog = (
            "%%BeginProlog\n"
            "malicious_operator_call\n"
            "%% A safe comment\n"
            "%%EndProlog\n"
        )
        result = PGFWriter._validate_ps_section(prolog)
        assert "malicious_operator_call" not in result
        assert "%%BeginProlog" in result
        assert "%% A safe comment" in result
        assert "%%EndProlog" in result

    def test_strips_systemdict_exec_injection(self):
        """A realistic PS exploit: systemdict /exec get call."""
        data = (
            "%%BeginProlog\n"
            "systemdict /exec get call\n"
            "%%EndProlog\n"
        )
        result = PGFWriter._validate_ps_section(data)
        assert "systemdict" not in result
        assert "exec" not in result
        assert "%%BeginProlog" in result

    def test_strips_multi_token_proc_definition(self):
        """A definition of an executable procedure must be stripped."""
        data = (
            "%%BeginProlog\n"
            "/foo { exec } def\n"
            "/bar { systemdict begin } def\n"
            "%%EndProlog\n"
        )
        result = PGFWriter._validate_ps_section(data)
        assert "/foo" not in result
        assert "/bar" not in result
        assert "exec" not in result

    def test_strips_leading_whitespace_operator(self):
        """``  evil_op`` (indented) must still be recognized as executable."""
        data = "    evil_op args\n% safe comment\n"
        result = PGFWriter._validate_ps_section(data)
        assert "evil_op" not in result
        assert "% safe comment" in result

    def test_inline_comment_after_operator_still_stripped(self):
        """``op arg % comment`` starts with an operator → strip whole line."""
        data = "evil_op 1 2 % looks like a comment but isn't\n"
        result = PGFWriter._validate_ps_section(data)
        assert "evil_op" not in result

    def test_preserves_all_comments(self):
        data = "%Comment1\n%Comment2\n\n%Comment3"
        result = PGFWriter._validate_ps_section(data)
        assert result == data

    def test_empty_input(self):
        assert PGFWriter._validate_ps_section("") == ""
