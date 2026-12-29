"""Deterministic local typographic playlist cover templates (zero external AI).

Generates crisp square WebP/PNG playlist covers locally with Pillow by
compositing sampled playlist artwork (or a deterministic gradient palette
derived from the title) with bold wrapped typography across five curated
styles: ``editorial``, ``duotone``, ``split``, ``poster``, and ``minimal``.
"""

from __future__ import annotations

import hashlib
import io
import textwrap
from typing import Iterable, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

STYLES = ("editorial", "duotone", "split", "poster", "minimal")

_PALETTES: Sequence[Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]] = (
    ((22, 18, 46), (118, 66, 224), (248, 246, 255)),
    ((14, 34, 48), (34, 152, 196), (242, 250, 255)),
    ((46, 18, 24), (218, 72, 92), (255, 245, 247)),
    ((18, 38, 28), (44, 168, 112), (244, 255, 248)),
    ((42, 28, 14), (222, 134, 42), (255, 249, 240)),
    ((28, 24, 34), (178, 92, 204), (252, 246, 255)),
    ((16, 24, 36), (72, 118, 232), (244, 248, 255)),
    ((38, 22, 30), (206, 98, 146), (255, 244, 249)),
)


def _palette_for(seed_text: str) -> Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]:
    digest = hashlib.sha256((seed_text or "playlist").encode("utf-8")).digest()
    return _PALETTES[digest[0] % len(_PALETTES)]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in (
        "DejaVuSans-Bold.ttf",
        "LiberationSans-Bold.ttf",
        "arialbd.ttf",
        "Arial Bold.ttf",
        "SegoeUI-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _gradient_canvas(
    size: int, top: Tuple[int, int, int], bottom: Tuple[int, int, int],
) -> Image.Image:
    strip = Image.new("RGB", (1, size))
    pixels = []
    denom = max(1, size - 1)
    for y in range(size):
        t = y / denom
        pixels.append((
            int(top[0] + (bottom[0] - top[0]) * t),
            int(top[1] + (bottom[1] - top[1]) * t),
            int(top[2] + (bottom[2] - top[2]) * t),
        ))
    strip.putdata(pixels)
    return strip.resize((size, size), Image.Resampling.BILINEAR)


def _open_square(raw: bytes, side: int) -> Optional[Image.Image]:
    try:
        with Image.open(io.BytesIO(raw)) as img:
            rgb = img.convert("RGB")
            w, h = rgb.size
            crop = min(w, h)
            left = (w - crop) // 2
            top = (h - crop) // 2
            return rgb.crop((left, top, left + crop, top + crop)).resize(
                (side, side), Image.Resampling.LANCZOS,
            )
    except Exception:  # noqa: BLE001
        return None


def _tint_duotone(img: Image.Image, dark: Tuple[int, int, int], light: Tuple[int, int, int]) -> Image.Image:
    gray = img.convert("L")
    lut_r = [int(dark[0] + (light[0] - dark[0]) * (i / 255.0)) for i in range(256)]
    lut_g = [int(dark[1] + (light[1] - dark[1]) * (i / 255.0)) for i in range(256)]
    lut_b = [int(dark[2] + (light[2] - dark[2]) * (i / 255.0)) for i in range(256)]
    r = gray.point(lut_r)
    g = gray.point(lut_g)
    b = gray.point(lut_b)
    return Image.merge("RGB", (r, g, b))


def template_cache_key(
    title: str, *, subtitle: str = "", style: str = "editorial", image_hashes: Sequence[str] = (),
) -> str:
    h = hashlib.sha256()
    h.update(f"{style}|{title}|{subtitle}|".encode("utf-8"))
    for ih in image_hashes[:4]:
        h.update(str(ih).encode("utf-8"))
    return h.hexdigest()[:24]


def generate_template_cover(
    title: str,
    *,
    subtitle: str = "",
    style: str = "editorial",
    images: Iterable[bytes] = (),
    size: int = 512,
    output_format: str = "WEBP",
) -> bytes:
    """Render a deterministic square typographic cover and return encoded bytes."""
    clean_title = (str(title or "").strip() or "Playlist")[:80]
    clean_sub = str(subtitle or "").strip()[:80]
    chosen_style = style if style in STYLES else "editorial"
    side = max(256, min(1024, int(size or 512)))

    dark, accent, ink = _palette_for(f"{chosen_style}:{clean_title}")
    decoded = [im for raw in list(images)[:4] if (im := _open_square(raw, side)) is not None]

    if chosen_style == "duotone" and decoded:
        canvas = _tint_duotone(decoded[0].filter(ImageFilter.GaussianBlur(radius=3)), dark, accent)
    elif chosen_style == "split" and decoded:
        canvas = _gradient_canvas(side, dark, accent)
        thumb_side = side // 2
        if len(decoded) >= 2:
            canvas.paste(decoded[0].resize((thumb_side, thumb_side)), (0, 0))
            canvas.paste(decoded[1].resize((thumb_side, thumb_side)), (thumb_side, 0))
        else:
            canvas.paste(decoded[0].resize((side, thumb_side)), (0, 0))
    elif chosen_style == "poster" and decoded:
        canvas = _gradient_canvas(side, accent, dark)
        inset = int(side * 0.62)
        framed = decoded[0].resize((inset, inset))
        offset_x = (side - inset) // 2
        offset_y = int(side * 0.10)
        canvas.paste(framed, (offset_x, offset_y))
    elif chosen_style == "editorial" and decoded:
        bg = decoded[0].filter(ImageFilter.GaussianBlur(radius=max(6, side // 48)))
        bg = ImageEnhance.Brightness(bg).enhance(0.45)
        canvas = Image.blend(bg, _gradient_canvas(side, dark, accent), 0.35)
    else:
        # minimal or fallback when no source images exist
        canvas = _gradient_canvas(side, dark, accent)

    # Dark lower scrim for crisp contrast on text
    overlay = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    scrim_top = int(side * (0.68 if chosen_style == "poster" else 0.45))
    for y in range(scrim_top, side):
        alpha = int(185 * ((y - scrim_top) / max(1, side - scrim_top)))
        ov_draw.line([(0, y), (side, y)], fill=(dark[0], dark[1], dark[2], alpha))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")

    draw = ImageDraw.Draw(canvas)
    pad = int(side * 0.08)
    title_font = _load_font(max(24, side // 9))
    sub_font = _load_font(max(14, side // 22))
    accent_bar_h = max(4, side // 96)

    lines = textwrap.wrap(clean_title, width=16)[:3]
    line_height = max(28, side // 8)
    block_h = len(lines) * line_height + (line_height // 2 if clean_sub else 0)
    y = side - pad - block_h

    draw.rectangle([pad, y - accent_bar_h * 3, pad + int(side * 0.18), y - accent_bar_h * 2], fill=accent)
    for line in lines:
        draw.text((pad, y), line, fill=ink, font=title_font)
        y += line_height
    if clean_sub:
        draw.text((pad, y + 4), clean_sub, fill=(225, 228, 236), font=sub_font)

    out = io.BytesIO()
    fmt = "PNG" if output_format.upper() == "PNG" else "WEBP"
    save_kwargs = {"quality": 88} if fmt == "WEBP" else {}
    canvas.save(out, format=fmt, **save_kwargs)
    return out.getvalue()
