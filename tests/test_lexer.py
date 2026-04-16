"""Tests for the PGF PostScript lexer."""

import pytest
from ai_exporter.parser.lexer import TokenType, tokenize


class TestLexerBasics:
    def test_empty_source(self):
        tokens = list(tokenize(""))
        assert len(tokens) == 1
        assert tokens[0].type == TokenType.EOF

    def test_integer(self):
        tokens = list(tokenize("42"))
        assert tokens[0].type == TokenType.NUMBER
        assert tokens[0].value == 42

    def test_negative_integer(self):
        tokens = list(tokenize("-7"))
        assert tokens[0].type == TokenType.NUMBER
        assert tokens[0].value == -7

    def test_float(self):
        tokens = list(tokenize("3.14"))
        assert tokens[0].type == TokenType.NUMBER
        assert tokens[0].value == pytest.approx(3.14)

    def test_negative_float(self):
        tokens = list(tokenize("-0.5"))
        assert tokens[0].type == TokenType.NUMBER
        assert tokens[0].value == pytest.approx(-0.5)

    def test_string(self):
        tokens = list(tokenize("(Hello World)"))
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "Hello World"

    def test_string_with_escapes(self):
        tokens = list(tokenize(r"(line1\nline2)"))
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "line1\nline2"

    def test_string_with_nested_parens(self):
        tokens = list(tokenize("(Hello (nested) World)"))
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "Hello (nested) World"

    def test_string_with_escaped_parens(self):
        tokens = list(tokenize(r"(Hello \(escaped\) World)"))
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "Hello (escaped) World"

    def test_name(self):
        tokens = list(tokenize("/FontName"))
        assert tokens[0].type == TokenType.NAME
        assert tokens[0].value == "FontName"

    def test_operator(self):
        tokens = list(tokenize("m"))
        assert tokens[0].type == TokenType.OPERATOR
        assert tokens[0].value == "m"

    def test_multi_char_operator(self):
        tokens = list(tokenize("Lb"))
        assert tokens[0].type == TokenType.OPERATOR
        assert tokens[0].value == "Lb"

    def test_compound_operator(self):
        tokens = list(tokenize("*u"))
        assert tokens[0].type == TokenType.OPERATOR
        assert tokens[0].value == "*u"

    def test_array(self):
        tokens = list(tokenize("[1 2 3]"))
        types = [t.type for t in tokens if t.type != TokenType.EOF]
        assert types == [TokenType.ARRAY_START, TokenType.NUMBER, TokenType.NUMBER,
                         TokenType.NUMBER, TokenType.ARRAY_END]

    def test_comment(self):
        tokens = list(tokenize("%%BoundingBox: 0 0 612 792"))
        assert tokens[0].type == TokenType.COMMENT

    def test_pseudo_comment(self):
        tokens = list(tokenize("%_Bs"))
        assert tokens[0].type == TokenType.PSEUDO_COMMENT

    def test_ai_pseudo_comment(self):
        tokens = list(tokenize("%AI5_BeginLayer"))
        assert tokens[0].type == TokenType.PSEUDO_COMMENT


class TestLexerPGF:
    def test_moveto_lineto_sequence(self):
        source = "100 200 m 300 400 L"
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        assert len(tokens) == 6
        assert tokens[0].value == 100
        assert tokens[1].value == 200
        assert tokens[2].value == "m"
        assert tokens[3].value == 300
        assert tokens[4].value == 400
        assert tokens[5].value == "L"

    def test_cmyk_fill(self):
        source = "0 1 0.95 0 k"
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        assert len(tokens) == 5
        assert tokens[0].value == 0
        assert tokens[1].value == 1
        assert tokens[2].value == pytest.approx(0.95)
        assert tokens[3].value == 0
        assert tokens[4].value == "k"

    def test_spot_color(self):
        source = "(PANTONE 485 C) 0 1 0.91 0 0 x"
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "PANTONE 485 C"
        assert tokens[-1].value == "x"

    def test_curveto(self):
        source = "10.5 20.3 30.1 40.7 50.9 60.2 c"
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        assert len(tokens) == 7
        assert all(t.type == TokenType.NUMBER for t in tokens[:6])
        assert tokens[6].value == "c"

    def test_whitespace_handling(self):
        source = "  100  200  m  \n  300  400  L  \r\n"
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        assert len(tokens) == 6

    def test_dash_pattern(self):
        source = "[4 2] 0 d"
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        assert tokens[0].type == TokenType.ARRAY_START
        assert tokens[3].type == TokenType.ARRAY_END

    def test_mixed_content(self):
        """Test a realistic snippet of PGF PostScript."""
        source = """%%BoundingBox: 0 0 612 792
0 0 0 1 k
100 200 m
200 300 L
H
f
"""
        tokens = [t for t in tokenize(source) if t.type != TokenType.EOF]
        # Should have: comment, 4 numbers, k, 2 numbers, m, 2 numbers, L, H, f
        operators = [t for t in tokens if t.type == TokenType.OPERATOR]
        assert "k" in [op.value for op in operators]
        assert "m" in [op.value for op in operators]
        assert "L" in [op.value for op in operators]
        assert "H" in [op.value for op in operators]
        assert "f" in [op.value for op in operators]


# ── Coverage for paths untouched by the legacy lexer tests ──


class TestHexStrings:
    """PGF uses ``<hex>`` strings for small binary blobs.

    Zero tests existed before; this covers basic decoding, whitespace
    tolerance, and the odd-length error path.
    """

    def test_basic_hex_string(self):
        tokens = [t for t in tokenize("<4142>") if t.type != TokenType.EOF]
        assert len(tokens) == 1
        assert tokens[0].type == TokenType.STRING
        # 0x41 0x42 = "AB" in latin-1
        assert tokens[0].value == "AB"

    def test_hex_string_ignores_whitespace(self):
        tokens = [t for t in tokenize("<  41 42  >") if t.type != TokenType.EOF]
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "AB"

    def test_hex_string_case_insensitive(self):
        tokens = [t for t in tokenize("<aAbBcC>") if t.type != TokenType.EOF]
        assert tokens[0].type == TokenType.STRING
        # 0xaa 0xbb 0xcc → latin-1 bytes
        assert tokens[0].value == "\xaa\xbb\xcc"

    def test_hex_string_odd_length_returns_raw(self):
        """Odd-length hex fails ``bytes.fromhex`` → raw hex chars returned.

        PostScript spec says "pad the last digit with 0"; this implementation
        falls back to the raw string. Either behavior is defensible; the
        test pins the actual behavior so unintended changes are caught.
        """
        tokens = [t for t in tokenize("<ABC>") if t.type != TokenType.EOF]
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "ABC"


class TestDictDelimiters:
    """``<<`` and ``>>`` delimit dict literals in PostScript."""

    def test_dict_open_delimiter(self):
        tokens = [t for t in tokenize("<<") if t.type != TokenType.EOF]
        assert len(tokens) == 1
        assert tokens[0].type == TokenType.OPERATOR
        assert tokens[0].value == "<<"

    def test_dict_close_delimiter(self):
        tokens = [t for t in tokenize(">>") if t.type != TokenType.EOF]
        assert len(tokens) == 1
        assert tokens[0].type == TokenType.OPERATOR
        assert tokens[0].value == ">>"

    def test_dict_delimiter_not_confused_with_hex(self):
        """``<<`` must produce a dict token, not begin a hex string."""
        tokens = [t for t in tokenize("<< /Key 1 >>") if t.type != TokenType.EOF]
        assert tokens[0].value == "<<"
        assert tokens[-1].value == ">>"


class TestStringEscapes:
    """Cover escape sequences beyond the existing ``\\n`` test."""

    def test_octal_escape_three_digits(self):
        r"""``\101`` → ASCII 'A' (octal 101 = decimal 65)."""
        tokens = [t for t in tokenize(r"(\101)") if t.type != TokenType.EOF]
        assert tokens[0].type == TokenType.STRING
        assert tokens[0].value == "A"

    def test_octal_escape_two_digits(self):
        r"""``\41`` → ASCII '!' (octal 41 = decimal 33)."""
        tokens = [t for t in tokenize(r"(\41)") if t.type != TokenType.EOF]
        assert tokens[0].value == "!"

    def test_octal_escape_one_digit_at_end(self):
        r"""``\7`` at end of string decodes to 1-digit octal = 7 (BEL)."""
        tokens = [t for t in tokenize(r"(\7)") if t.type != TokenType.EOF]
        assert tokens[0].value == "\x07"

    def test_carriage_return_escape(self):
        tokens = [t for t in tokenize(r"(a\rb)") if t.type != TokenType.EOF]
        assert tokens[0].value == "a\rb"

    def test_tab_escape(self):
        tokens = [t for t in tokenize(r"(a\tb)") if t.type != TokenType.EOF]
        assert tokens[0].value == "a\tb"


class TestBombGuard:
    """The lexer caps total tokens to prevent decompression-bomb DoS."""

    def test_token_count_cap_enforced(self, monkeypatch):
        """Feeding more tokens than ``MAX_TOKEN_COUNT`` raises ``LexerError``.

        The real cap is 10M tokens — too large for a unit test. Monkey-
        patch to a tiny value and prove the guard fires.
        """
        from ai_exporter.parser import lexer as lexer_mod
        monkeypatch.setattr(lexer_mod, "MAX_TOKEN_COUNT", 5)

        source = "1 2 3 4 5 6 7 8 9 10"
        with pytest.raises(lexer_mod.LexerError, match="Token count limit"):
            list(tokenize(source))

    def test_token_count_under_cap_succeeds(self, monkeypatch):
        """Input strictly below the cap tokenizes normally."""
        from ai_exporter.parser import lexer as lexer_mod
        monkeypatch.setattr(lexer_mod, "MAX_TOKEN_COUNT", 100)

        source = "1 2 3 m"
        tokens = list(tokenize(source))
        # 4 content tokens + EOF
        assert len(tokens) == 5
