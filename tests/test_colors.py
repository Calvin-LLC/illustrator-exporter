"""Tests for color handling."""

import pytest

from ai_exporter.model.colors import (
    CMYKColor,
    GradientColor,
    GradientStop,
    GrayColor,
    RGBColor,
    SpotColor,
)


class TestCMYKToRGB:
    def test_pure_cyan(self):
        c = CMYKColor(1, 0, 0, 0)
        r, g, b = c.to_rgb()
        assert r == 0
        assert g == 255
        assert b == 255

    def test_pure_magenta(self):
        c = CMYKColor(0, 1, 0, 0)
        r, g, b = c.to_rgb()
        assert r == 255
        assert g == 0
        assert b == 255

    def test_pure_yellow(self):
        c = CMYKColor(0, 0, 1, 0)
        r, g, b = c.to_rgb()
        assert r == 255
        assert g == 255
        assert b == 0

    def test_pure_black(self):
        c = CMYKColor(0, 0, 0, 1)
        r, g, b = c.to_rgb()
        assert r == 0
        assert g == 0
        assert b == 0

    def test_white(self):
        c = CMYKColor(0, 0, 0, 0)
        r, g, b = c.to_rgb()
        assert r == 255
        assert g == 255
        assert b == 255

    def test_scarlet(self):
        """Scarlet: CMYK(0, 1, 0.95, 0) should produce a vivid red."""
        c = CMYKColor(0, 1, 0.95, 0)
        r, g, b = c.to_rgb()
        assert r == 255
        assert g == 0
        assert b == 13  # round(255 * 0.05) = 13
        # Verify it's a vivid red, not dull
        assert r > 200
        assert g < 50
        assert b < 50

    def test_hex_output(self):
        c = CMYKColor(0, 0, 0, 0)
        assert c.to_hex() == "#ffffff"

    def test_hex_black(self):
        c = CMYKColor(0, 0, 0, 1)
        assert c.to_hex() == "#000000"


class TestSpotColor:
    def test_spot_to_rgb(self):
        s = SpotColor("Scarlet", 0, 1, 0.95, 0)
        r, g, b = s.to_rgb()
        assert r == 255
        assert g == 0
        assert b == 13

    def test_spot_with_tint(self):
        """50% tint of Scarlet CMYK(0, 1, 0.95, 0) produces known RGB.

        Tint halves every CMYK component. Post-tint components:
        (0, 0.5, 0.475, 0). Standard CMYK→RGB:
            r = round(255 * (1 - 0)     * (1 - 0)) = 255
            g = round(255 * (1 - 0.5)   * (1 - 0)) = 128
            b = round(255 * (1 - 0.475) * (1 - 0)) = 134
        Relational-only checks (``r > g``) would pass on a bug that halved
        all channels equally; this asserts exact values.
        """
        s = SpotColor("Scarlet", 0, 1, 0.95, 0, tint=0.5)
        assert s.to_rgb() == (255, 128, 134)


class TestGrayColor:
    def test_white(self):
        g = GrayColor(1.0)
        assert g.to_rgb() == (255, 255, 255)

    def test_black(self):
        g = GrayColor(0.0)
        assert g.to_rgb() == (0, 0, 0)

    def test_mid_gray(self):
        g = GrayColor(0.5)
        r, gr, b = g.to_rgb()
        assert r == gr == b == 128


class TestRGBColor:
    def test_red(self):
        c = RGBColor(1, 0, 0)
        assert c.to_rgb() == (255, 0, 0)

    def test_hex(self):
        c = RGBColor(1, 0, 0)
        assert c.to_hex() == "#ff0000"


class TestGrayHex:
    """``GrayColor.to_hex`` was only covered transitively — test directly."""

    def test_black_hex(self):
        assert GrayColor(0.0).to_hex() == "#000000"

    def test_white_hex(self):
        assert GrayColor(1.0).to_hex() == "#ffffff"

    def test_mid_gray_hex(self):
        # round(255 * 0.5) = 128 → 0x80
        assert GrayColor(0.5).to_hex() == "#808080"


class TestCMYKFromRGB:
    """``CMYKColor.from_rgb`` is used in the importer/rebuild path."""

    def test_pure_white_is_no_ink(self):
        """RGB(1,1,1) → k=0 (no black), not the pure-black edge."""
        c = CMYKColor.from_rgb(1.0, 1.0, 1.0)
        assert c.cyan == 0
        assert c.magenta == 0
        assert c.yellow == 0
        assert c.black == 0

    def test_pure_black_hits_the_k_ge_1_edge(self):
        """RGB(0,0,0) → k=1, other channels 0 (edge-case branch)."""
        c = CMYKColor.from_rgb(0, 0, 0)
        assert c == CMYKColor(0, 0, 0, 1)

    def test_pure_red_maps_to_m_and_y(self):
        """RGB(1, 0, 0) → c=0, m=1, y=1, k=0."""
        c = CMYKColor.from_rgb(1.0, 0.0, 0.0)
        assert c.cyan == pytest.approx(0)
        assert c.magenta == pytest.approx(1.0)
        assert c.yellow == pytest.approx(1.0)
        assert c.black == pytest.approx(0)

    def test_rgb_to_cmyk_via_instance_method(self):
        """``RGBColor.to_cmyk`` must delegate to ``CMYKColor.from_rgb``."""
        rgb = RGBColor(0.5, 0.25, 0.75)
        direct = CMYKColor.from_rgb(0.5, 0.25, 0.75)
        via_method = rgb.to_cmyk()
        assert via_method == direct


class TestGradientFallback:
    """``GradientColor.to_hex/to_rgb`` returns the first stop or black."""

    def test_empty_stops_returns_black(self):
        g = GradientColor(name="Empty", gradient_type=0, stops=[])
        assert g.to_hex() == "#000000"
        assert g.to_rgb() == (0, 0, 0)

    def test_single_stop_returns_that_stop(self):
        g = GradientColor(
            name="Solo",
            gradient_type=0,
            stops=[GradientStop(offset=0.0, color=RGBColor(0, 1, 0))],
        )
        assert g.to_hex() == "#00ff00"
        assert g.to_rgb() == (0, 255, 0)

    def test_multiple_stops_uses_first(self):
        g = GradientColor(
            name="First",
            gradient_type=1,
            stops=[
                GradientStop(offset=0.0, color=CMYKColor(0, 1, 1, 0)),  # red
                GradientStop(offset=1.0, color=CMYKColor(1, 1, 0, 0)),  # blue
            ],
        )
        assert g.to_hex() == CMYKColor(0, 1, 1, 0).to_hex()
