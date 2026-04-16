"""ICC profile color conversion (CMYK → sRGB).

Uses Pillow's ImageCms module backed by LittleCMS2 when available,
falls back to standard CMYK-to-RGB formula.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

logger = logging.getLogger(__name__)

# Reject profiles larger than 10 MB. Valid ICC profiles are typically a
# few KB to a few MB; oversized blobs may exploit LittleCMS2/Pillow
# parsing bugs (cf. Pillow CVE history).
MAX_ICC_PROFILE_BYTES = 10 * 1024 * 1024

_icc_available = False
_cmyk_profile = None
_srgb_profile = None
_transform = None
_profile_lock = threading.Lock()

try:
    from PIL import ImageCms  # noqa: F401
    _icc_available = True
except ImportError:
    logger.debug("Pillow ImageCms not available — using fallback CMYK→RGB conversion")


def cmyk_to_rgb(c: float, m: float, y: float, k: float) -> tuple[int, int, int]:
    """Convert CMYK (0.0-1.0) to RGB (0-255).

    Uses ICC profile transform if available, otherwise uses the standard formula.
    """
    if _icc_available:
        return _cmyk_to_rgb_icc(c, m, y, k)
    return _cmyk_to_rgb_fallback(c, m, y, k)


def _cmyk_to_rgb_fallback(c: float, m: float, y: float, k: float) -> tuple[int, int, int]:
    """Standard CMYK to RGB conversion formula."""
    r = round(255 * (1 - c) * (1 - k))
    g = round(255 * (1 - m) * (1 - k))
    b = round(255 * (1 - y) * (1 - k))
    return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))


@lru_cache(maxsize=4096)
def _cmyk_to_rgb_icc(c: float, m: float, y: float, k: float) -> tuple[int, int, int]:
    """Convert CMYK to RGB using ICC profiles via Pillow/LittleCMS2."""
    global _transform, _cmyk_profile, _srgb_profile

    try:
        from PIL import Image, ImageCms

        with _profile_lock:
            if _transform is None:
                _cmyk_profile = ImageCms.createProfile("CMYK")
                _srgb_profile = ImageCms.createProfile("sRGB")
                _transform = ImageCms.buildTransform(
                    _cmyk_profile, _srgb_profile, "CMYK", "RGB"
                )
            transform = _transform

        cmyk_values = (
            round(c * 255),
            round(m * 255),
            round(y * 255),
            round(k * 255),
        )
        img = Image.new("CMYK", (1, 1), cmyk_values)
        rgb_img = ImageCms.applyTransform(img, transform)
        pixel = rgb_img.getpixel((0, 0))
        return (pixel[0], pixel[1], pixel[2])

    except Exception as e:
        logger.debug("ICC conversion failed, using fallback: %s", e)
        return _cmyk_to_rgb_fallback(c, m, y, k)


def load_icc_profile(profile_data: bytes) -> bool:
    """Load an embedded ICC profile for more accurate color conversion.

    Returns True if the profile was loaded successfully. Profile data
    larger than MAX_ICC_PROFILE_BYTES is rejected to limit exposure to
    LittleCMS2/Pillow parsing bugs on malformed input.
    """
    global _transform, _cmyk_profile, _srgb_profile

    if len(profile_data) > MAX_ICC_PROFILE_BYTES:
        logger.warning(
            "ICC profile rejected: %d bytes exceeds limit %d",
            len(profile_data),
            MAX_ICC_PROFILE_BYTES,
        )
        return False

    try:
        from PIL import ImageCms
        import io

        with _profile_lock:
            _cmyk_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile_data))
            _srgb_profile = ImageCms.createProfile("sRGB")
            _transform = ImageCms.buildTransform(
                _cmyk_profile, _srgb_profile, "CMYK", "RGB"
            )
        # Drop stale cached conversions — the transform just changed.
        _cmyk_to_rgb_icc.cache_clear()
        logger.info("Loaded embedded ICC profile for color conversion")
        return True

    except Exception as e:
        logger.warning("Failed to load ICC profile: %s", e)
        return False
