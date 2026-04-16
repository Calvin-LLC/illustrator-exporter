"""Tests for utils.icc — CMYK→RGB conversion paths and profile loading."""

from __future__ import annotations

import pytest

from ai_exporter.utils import icc
from ai_exporter.utils.icc import (
    MAX_ICC_PROFILE_BYTES,
    _cmyk_to_rgb_fallback,
    cmyk_to_rgb,
    load_icc_profile,
)


class TestFallbackConversion:
    def test_pure_white(self):
        assert _cmyk_to_rgb_fallback(0, 0, 0, 0) == (255, 255, 255)

    def test_pure_black(self):
        assert _cmyk_to_rgb_fallback(0, 0, 0, 1) == (0, 0, 0)

    def test_pure_cyan(self):
        r, g, b = _cmyk_to_rgb_fallback(1, 0, 0, 0)
        assert r == 0
        assert g == 255
        assert b == 255

    def test_pure_magenta(self):
        r, g, b = _cmyk_to_rgb_fallback(0, 1, 0, 0)
        assert (r, g, b) == (255, 0, 255)

    def test_pure_yellow(self):
        assert _cmyk_to_rgb_fallback(0, 0, 1, 0) == (255, 255, 0)

    def test_values_clamped(self):
        r, g, b = _cmyk_to_rgb_fallback(0.5, 0.5, 0.5, 0.5)
        assert 0 <= r <= 255
        assert 0 <= g <= 255
        assert 0 <= b <= 255


class TestPublicConverter:
    def test_returns_three_int_tuple(self):
        """Type check AND exact value check (matches fallback formula).

        Both the ICC and fallback paths produce (184, 138, 92) for this
        input. Previously the test only asserted type/range, which would
        pass on any reasonable broken conversion.
        """
        result = cmyk_to_rgb(0.2, 0.4, 0.6, 0.1)
        r, g, b = result
        assert isinstance(r, int)
        assert isinstance(g, int)
        assert isinstance(b, int)
        assert result == (184, 138, 92)

    def test_extremes_produce_black_and_white(self):
        assert cmyk_to_rgb(0, 0, 0, 1) == (0, 0, 0)
        assert cmyk_to_rgb(0, 0, 0, 0) == (255, 255, 255)


class TestLoadIccProfile:
    def test_oversized_profile_rejected(self):
        """A profile larger than MAX_ICC_PROFILE_BYTES must be rejected."""
        huge = b"\x00" * (MAX_ICC_PROFILE_BYTES + 1)
        assert load_icc_profile(huge) is False

    def test_garbage_profile_rejected(self):
        """Random bytes that aren't a valid ICC profile return False."""
        assert load_icc_profile(b"not an ICC profile") is False

    def test_empty_profile_rejected(self):
        assert load_icc_profile(b"") is False


class TestCachingBehaviour:
    def test_repeated_calls_cached(self):
        """Calling cmyk_to_rgb with the same args returns identical results."""
        a = cmyk_to_rgb(0.3, 0.4, 0.5, 0.1)
        b = cmyk_to_rgb(0.3, 0.4, 0.5, 0.1)
        assert a == b

    def test_cache_clear_resets_currsize(self):
        """Explicit cache_clear() drops all entries.

        Previously this test's name implied cache clearing happened on
        failed profile loads, but it only asserted ``currsize >= 0`` which
        is always true. Asserts the actual invariant: after a call the
        cache has entries, and cache_clear resets it to zero.
        """
        if not icc._icc_available:
            pytest.skip("ICC path unavailable; cache is only populated when ICC is used")

        icc._cmyk_to_rgb_icc.cache_clear()
        assert icc._cmyk_to_rgb_icc.cache_info().currsize == 0

        # A call through the public API populates the ICC cache.
        cmyk_to_rgb(0.1, 0.2, 0.3, 0.0)
        assert icc._cmyk_to_rgb_icc.cache_info().currsize >= 1

        icc._cmyk_to_rgb_icc.cache_clear()
        assert icc._cmyk_to_rgb_icc.cache_info().currsize == 0

    def test_failed_profile_load_preserves_cache(self):
        """Failed load_icc_profile does not invalidate existing cache entries.

        Rationale: if the load fails, the transform is unchanged, so any
        entries cached before the attempt remain valid. Clearing them
        would just waste work. This verifies the actual implementation
        behavior (cache_clear is only called on success).
        """
        if not icc._icc_available:
            pytest.skip("ICC path unavailable")

        icc._cmyk_to_rgb_icc.cache_clear()
        cmyk_to_rgb(0.1, 0.2, 0.3, 0.0)
        size_before = icc._cmyk_to_rgb_icc.cache_info().currsize
        assert size_before >= 1

        # Attempt to load garbage — must fail without clearing the cache.
        assert load_icc_profile(b"not an ICC profile") is False
        size_after = icc._cmyk_to_rgb_icc.cache_info().currsize
        assert size_after == size_before, (
            f"failed load cleared cache: {size_before} → {size_after}"
        )
