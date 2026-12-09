"""Cover art quality assessment, anti-upscale detection, and candidate ranking.

Pure Pillow-backed checks (no network, no DB):
- Dimensions, squareness, and byte size.
- Upscaled-fake detection:
  1. Variant comparison (when a smaller variant is available): measures how much
     real high-frequency detail the larger image adds over a bicubic upscale of
     the smaller variant.
  2. Single-image sharpness check (for covers >= 1200px): compares the image's
     high-frequency residual (difference from a half-resolution downscale/upscale
     round-trip) against its own coarse contrast. A real high-res scan/master
     loses crisp edges and grain when halved; a 300-500px thumbnail upscaled to
     2000-3000px barely changes at all. Flat/minimalist covers (near-zero coarse
     contrast) are never false-flagged.
"""

from __future__ import annotations

import io
import math
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("metadata.art_quality")

# Images smaller than this on the long edge aren't checked by the single-image
# upscale heuristic (a native 600px or 800px cover isn't claiming to be 3000px).
_SINGLE_UPSCALE_MIN_PX = 1200
# Coarse contrast floor (0..255 std dev on a 256px grayscale copy). Covers below
# this are minimalist / solid-color artwork (White Album, Donda) and must never
# be false-rejected as upscaled.
_MINIMALIST_CONTRAST_FLOOR = 8.0
# High-frequency residual RMS / coarse contrast ratio below which a >=1200px
# cover with real structure is flagged as an upscaled low-res image.
_SINGLE_HF_RATIO_THRESHOLD = 0.032
# Variant comparison: if a claimed larger image adds less than this RMS (0..255)
# over a bicubic upscale of the smaller variant, it is an upscaled fake.
_VARIANT_GAIN_RMS_THRESHOLD = 2.0


def _rms_diff(img_a, img_b) -> float:
    from PIL import ImageChops, ImageStat
    diff = ImageChops.difference(img_a, img_b)
    stat = ImageStat.Stat(diff)
    return float(stat.rms[0]) if stat.rms else 0.0


def _stddev(img) -> float:
    from PIL import ImageStat
    stat = ImageStat.Stat(img)
    return float(stat.stddev[0]) if stat.stddev else 0.0


def is_upscaled_fake(image_data: bytes, *, compare_bytes: Optional[bytes] = None) -> bool:
    """Return True when ``image_data`` appears to be a low-res image upscaled to
    a large resolution. Returns False when Pillow is unavailable, the image is
    unreadable, or the cover is minimalist/flat."""
    if not image_data:
        return False
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return False

    try:
        with Image.open(io.BytesIO(image_data)) as raw_big:
            big_w, big_h = raw_big.size
            if big_w <= 0 or big_h <= 0:
                return False
            big_gray = raw_big.convert("L")

            # 1. Explicit comparison against a smaller variant of the same cover.
            if compare_bytes:
                with Image.open(io.BytesIO(compare_bytes)) as raw_small:
                    sm_w, sm_h = raw_small.size
                    if sm_w > 0 and sm_h > 0 and max(big_w, big_h) > max(sm_w, sm_h) * 1.25:
                        coarse = _stddev(raw_small.convert("L"))
                        if coarse < _MINIMALIST_CONTRAST_FLOOR:
                            return False
                        reup = raw_small.convert("L").resize(
                            (big_w, big_h), Image.Resampling.BICUBIC
                        )
                        gain_rms = _rms_diff(big_gray, reup)
                        return gain_rms < _VARIANT_GAIN_RMS_THRESHOLD

            # 2. Single-image check for high-resolution claims (>= 1200px).
            if max(big_w, big_h) < _SINGLE_UPSCALE_MIN_PX:
                return False

            coarse_img = big_gray.resize((256, 256), Image.Resampling.BILINEAR)
            coarse_std = _stddev(coarse_img)
            if coarse_std < _MINIMALIST_CONTRAST_FLOOR:
                return False

            half_w = max(1, big_w // 2)
            half_h = max(1, big_h // 2)
            roundtrip = big_gray.resize(
                (half_w, half_h), Image.Resampling.BICUBIC
            ).resize((big_w, big_h), Image.Resampling.BICUBIC)
            hf_rms = _rms_diff(big_gray, roundtrip)
            ratio = hf_rms / coarse_std
            return ratio < _SINGLE_HF_RATIO_THRESHOLD
    except Exception as exc:  # noqa: BLE001
        logger.debug("upscale check skipped: %s", exc)
        return False


def assess_cover_art(
    image_data: bytes,
    *,
    min_px: int = 0,
    max_aspect_ratio: float = 1.25,
    compare_bytes: Optional[bytes] = None,
) -> Dict[str, Any]:
    """Inspect cover art bytes and return structured quality metrics."""
    from core.metadata.cover_art import image_size, sniff_image_mime

    width, height = image_size(image_data)
    mime = sniff_image_mime(image_data)
    w = int(width or 0)
    h = int(height or 0)
    min_side = min(w, h) if (w and h) else 0
    max_side = max(w, h) if (w and h) else 0
    aspect_ratio = (max_side / min_side) if min_side > 0 else 0.0
    is_square = bool(min_side > 0 and aspect_ratio <= max_aspect_ratio)
    upscaled = is_upscaled_fake(image_data, compare_bytes=compare_bytes) if (w and h) else False
    meets_min = True if (not min_px or min_px <= 0) else (min_side >= min_px)

    return {
        "width": w,
        "height": h,
        "min_side": min_side,
        "max_side": max_side,
        "aspect_ratio": round(aspect_ratio, 3),
        "is_square": is_square,
        "is_upscaled": upscaled,
        "meets_min_size": meets_min,
        "byte_size": len(image_data) if image_data else 0,
        "mime": mime,
    }


def score_cover_candidate(
    image_data: bytes,
    *,
    source: str = "",
    min_px: int = 0,
    compare_bytes: Optional[bytes] = None,
) -> float:
    """Rank a cover candidate. Higher is better; upscaled fakes and non-square
    images are heavily penalized."""
    if not image_data:
        return -1.0
    info = assess_cover_art(image_data, min_px=min_px, compare_bytes=compare_bytes)
    min_side = info["min_side"]
    if min_side <= 0:
        return 0.0

    # Resolution score: log-scaled up to 3000px so 1400 vs 3000 matters,
    # without letting a bloated 6000px scan dwarf squareness or authenticity.
    effective_px = min(min_side, 3000)
    score = math.log2(max(effective_px, 1)) * 10.0

    if info["is_square"]:
        score += 20.0
    elif info["aspect_ratio"] > 1.5:
        score -= 35.0
    else:
        score -= 10.0

    if not info["meets_min_size"]:
        score -= 40.0

    if info["is_upscaled"]:
        score -= 80.0

    return round(score, 3)


def pick_best_cover(
    candidates: List[Dict[str, Any]],
    *,
    min_px: int = 0,
    reject_upscaled: bool = True,
) -> Optional[Dict[str, Any]]:
    """Pick the best cover from ``[{"source": ..., "url": ..., "data": bytes, ...}, ...]``.

    Rejects upscaled fakes when ``reject_upscaled=True`` (if at least one genuine
    candidate exists). Returns the winning candidate dict enriched with ``assessment``
    and ``score``, or None when ``candidates`` has no valid image bytes.
    """
    evaluated = []
    for cand in candidates or ():
        data = cand.get("data")
        if not data:
            continue
        assessment = assess_cover_art(
            data,
            min_px=min_px,
            compare_bytes=cand.get("compare_bytes"),
        )
        score = score_cover_candidate(
            data,
            source=str(cand.get("source") or ""),
            min_px=min_px,
            compare_bytes=cand.get("compare_bytes"),
        )
        evaluated.append({**cand, "assessment": assessment, "score": score})

    if not evaluated:
        return None

    pool = evaluated
    if reject_upscaled:
        genuine = [c for c in evaluated if not c["assessment"]["is_upscaled"]]
        if genuine:
            pool = genuine

    pool.sort(key=lambda c: c["score"], reverse=True)
    return pool[0]


__all__ = [
    "is_upscaled_fake",
    "assess_cover_art",
    "score_cover_candidate",
    "pick_best_cover",
]
