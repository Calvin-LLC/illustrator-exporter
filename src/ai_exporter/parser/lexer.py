"""Tokenize PGF PostScript source into a stream of typed tokens."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Iterator


class TokenType(Enum):
    NUMBER = auto()
    STRING = auto()
    OPERATOR = auto()
    COMMENT = auto()
    PSEUDO_COMMENT = auto()  # %_Bs, %_Br — parsed as operators
    ARRAY_START = auto()
    ARRAY_END = auto()
    NAME = auto()  # /Name literals
    EOF = auto()


@dataclass
class Token:
    type: TokenType
    value: str | float | int
    line: int = 0
    col: int = 0

    def __repr__(self) -> str:
        return f"Token({self.type.name}, {self.value!r})"


# Pseudo-comment operators — these look like comments but carry data
PSEUDO_COMMENT_PREFIXES = ("%_", "%AI")

# Safety cap on total tokens produced. Bounds memory even when the
# operand stack discards tokens (MAX_STACK_DEPTH in parser) — otherwise
# a crafted file can drive O(n) token allocations for an n-byte input.
MAX_TOKEN_COUNT = 10_000_000


class LexerError(Exception):
    """Raised when the lexer hits a safety limit or unrecoverable state."""


_ASCII_DIGITS = frozenset("0123456789")
_OCTAL_DIGITS = frozenset("01234567")


class Lexer:
    """Streaming tokenizer for PGF PostScript.

    Yields tokens one at a time without loading the entire file into memory.
    Handles PostScript string escaping: ``\\``, ``\\(``, ``\\)``, ``\\n``, ``\\r``, ``\\t``, ``\\ooo`` (octal).
    """

    def __init__(self, source: str):
        self._source = source
        self._pos = 0
        self._length = len(source)
        self._line = 1
        self._col = 1

    def _peek(self) -> str | None:
        if self._pos < self._length:
            return self._source[self._pos]
        return None

    def _advance(self) -> str | None:
        if self._pos < self._length:
            ch = self._source[self._pos]
            self._pos += 1
            if ch == "\n":
                self._line += 1
                self._col = 1
            else:
                self._col += 1
            return ch
        return None

    def _skip_whitespace(self):
        while self._pos < self._length and self._source[self._pos] in " \t\r\n\x00\x0c":
            self._advance()

    def _read_number(self) -> Token:
        line, col = self._line, self._col
        start = self._pos
        if self._peek() in ("-", "+"):
            self._advance()
        has_dot = False
        while self._pos < self._length:
            ch = self._source[self._pos]
            if ch == "." and not has_dot:
                has_dot = True
                self._advance()
            elif ch in _ASCII_DIGITS:
                self._advance()
            else:
                break
        text = self._source[start:self._pos]
        if has_dot:
            return Token(TokenType.NUMBER, float(text), line, col)
        else:
            return Token(TokenType.NUMBER, int(text), line, col)

    def _read_string(self) -> Token:
        """Read a parenthesized PostScript string with escape handling."""
        line, col = self._line, self._col
        self._advance()  # skip opening (
        result = []
        depth = 1  # Handle nested parens
        while self._pos < self._length and depth > 0:
            ch = self._advance()
            if ch == "\\":
                esc = self._advance()
                if esc is None:
                    break
                if esc == "n":
                    result.append("\n")
                elif esc == "r":
                    result.append("\r")
                elif esc == "t":
                    result.append("\t")
                elif esc == "\\":
                    result.append("\\")
                elif esc == "(":
                    result.append("(")
                elif esc == ")":
                    result.append(")")
                elif esc in _OCTAL_DIGITS:
                    # Octal escape \ooo (1-3 digits)
                    octal = esc
                    for _ in range(2):
                        if self._pos < self._length and self._source[self._pos] in _OCTAL_DIGITS:
                            octal += self._advance()
                        else:
                            break
                    result.append(chr(int(octal, 8)))
                else:
                    result.append(esc)
            elif ch == "(":
                depth += 1
                result.append(ch)
            elif ch == ")":
                depth -= 1
                if depth > 0:
                    result.append(ch)
            else:
                result.append(ch)
        return Token(TokenType.STRING, "".join(result), line, col)

    def _read_hex_string(self) -> Token:
        """Read a PostScript hex string <...> and return as STRING token.

        Hex strings contain pairs of hex digits optionally separated by whitespace.
        They are delimited by < and >. Whitespace within is ignored.
        """
        line, col = self._line, self._col
        self._advance()  # skip opening <
        hex_chars = []
        while self._pos < self._length:
            ch = self._source[self._pos]
            if ch == ">":
                self._advance()  # skip closing >
                break
            elif ch in " \t\r\n":
                self._advance()
                continue
            elif ch in "0123456789abcdefABCDEF":
                hex_chars.append(ch)
                self._advance()
            else:
                # Unexpected char — skip it
                self._advance()

        # Convert hex pairs to bytes then to string
        hex_str = "".join(hex_chars)
        try:
            raw_bytes = bytes.fromhex(hex_str)
            return Token(TokenType.STRING, raw_bytes.decode("latin-1", errors="replace"), line, col)
        except ValueError:
            return Token(TokenType.STRING, hex_str, line, col)

    def _read_name(self) -> Token:
        """Read a /Name literal."""
        line, col = self._line, self._col
        self._advance()  # skip /
        start = self._pos
        while self._pos < self._length:
            ch = self._source[self._pos]
            if ch in " \t\r\n()[]{}/<>%":
                break
            self._advance()
        return Token(TokenType.NAME, self._source[start:self._pos], line, col)

    def _read_comment(self) -> Token | None:
        """Read a comment line. May produce PSEUDO_COMMENT or COMMENT."""
        line, col = self._line, self._col
        start = self._pos
        self._advance()  # skip %

        # Read to end of line
        while self._pos < self._length and self._source[self._pos] not in "\r\n":
            self._advance()

        text = self._source[start:self._pos]

        # Check for pseudo-comment operators (%_Bs, %_Br, %AI...)
        for prefix in PSEUDO_COMMENT_PREFIXES:
            if text.startswith(prefix):
                return Token(TokenType.PSEUDO_COMMENT, text, line, col)

        return Token(TokenType.COMMENT, text, line, col)

    def _read_operator(self) -> Token:
        """Read an operator name (sequence of non-delimiter characters)."""
        line, col = self._line, self._col
        start = self._pos
        while self._pos < self._length:
            ch = self._source[self._pos]
            if ch in " \t\r\n()[]{}/<>%":
                break
            self._advance()

        # Guard: if we hit a stray delimiter without advancing (e.g. bare
        # ')' or other chars in binary data), consume the character so the
        # lexer always makes forward progress.
        if self._pos == start:
            self._advance()

        text = self._source[start:self._pos]
        return Token(TokenType.OPERATOR, text, line, col)

    def tokenize(self) -> Iterator[Token]:
        """Yield tokens from the PGF source with a total-count safety cap."""
        count = 0
        for tok in self._tokenize_raw():
            count += 1
            if count > MAX_TOKEN_COUNT:
                raise LexerError(
                    f"Token count limit exceeded ({MAX_TOKEN_COUNT:,}); "
                    f"possible decompression-bomb or crafted input"
                )
            yield tok

    def _tokenize_raw(self) -> Iterator[Token]:
        """Yield tokens from the PGF source (no counting)."""
        while self._pos < self._length:
            self._skip_whitespace()
            if self._pos >= self._length:
                break

            ch = self._source[self._pos]
            line, col = self._line, self._col

            if ch == "(":
                yield self._read_string()
            elif ch == "/":
                yield self._read_name()
            elif ch == "[":
                self._advance()
                yield Token(TokenType.ARRAY_START, "[", line, col)
            elif ch == "]":
                self._advance()
                yield Token(TokenType.ARRAY_END, "]", line, col)
            elif ch == "%":
                token = self._read_comment()
                if token:
                    yield token
            elif ch in "-+" and self._pos + 1 < self._length and (
                self._source[self._pos + 1] in _ASCII_DIGITS or self._source[self._pos + 1] == "."
            ):
                yield self._read_number()
            elif ch in _ASCII_DIGITS or (ch == "." and self._pos + 1 < self._length and self._source[self._pos + 1] in _ASCII_DIGITS):
                yield self._read_number()
            elif ch == "<":
                # Could be hex string <...> or dict delimiter <<
                if self._pos + 1 < self._length and self._source[self._pos + 1] == "<":
                    self._advance()
                    self._advance()
                    yield Token(TokenType.OPERATOR, "<<", line, col)
                else:
                    yield self._read_hex_string()
            elif ch == ">":
                # Could be dict delimiter >>
                if self._pos + 1 < self._length and self._source[self._pos + 1] == ">":
                    self._advance()
                    self._advance()
                    yield Token(TokenType.OPERATOR, ">>", line, col)
                else:
                    # Stray > — skip it
                    self._advance()
            elif ch == "{":
                self._advance()
                yield Token(TokenType.OPERATOR, "{", line, col)
            elif ch == "}":
                self._advance()
                yield Token(TokenType.OPERATOR, "}", line, col)
            elif ch == "*":
                # Multi-char operator: *u, *U, etc.
                self._advance()
                if self._pos < self._length and self._source[self._pos] not in " \t\r\n()[]{}/<>%":
                    start = self._pos - 1
                    while self._pos < self._length and self._source[self._pos] not in " \t\r\n()[]{}/<>%":
                        self._advance()
                    yield Token(TokenType.OPERATOR, self._source[start:self._pos], line, col)
                else:
                    yield Token(TokenType.OPERATOR, "*", line, col)
            else:
                yield self._read_operator()

        yield Token(TokenType.EOF, "", self._line, self._col)


def tokenize(source: str) -> Iterator[Token]:
    """Convenience function to tokenize PGF PostScript source."""
    return Lexer(source).tokenize()
