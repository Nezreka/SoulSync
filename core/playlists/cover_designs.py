"""The looks a playlist cover made here can have (#3114).

``collage`` is the first one and the default: four albums in a square with the
name on top (local_cover, cover_art.add_name). The others set the name as part
of the picture: big type, a two-colour print, a soft haze of the albums, a
poster with one album framed on it. All of them take their colours from the
playlist's own album art, nothing leaves the server, and the same playlist
gives the same picture. ``turn`` (try another) leads with the next album.

A look is two steps, like the rest of the cover sheet: the picture without the
name (``background``), and the name set on it (``set_name``), so the name can
come off and go back on.
"""

from __future__ import annotations

import colorsys
import hashlib
import io
import os
from typing import Any, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("playlists.cover_designs")

DESIGNS = ("collage", "type", "duotone", "haze", "poster")
#: nothing but the name is on it
NEEDS_NAME = ("type",)
SIDE = 1000

FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "video", "overlays", "fonts")
#: a font that has the letters stands in for one that doesn't: cyrillic isn't in
#: every display font, and none of ours has chinese, japanese or korean, so
#: those come from the machine when it has them
_STAND_INS = ("Inter-ExtraBold.ttf",)
_SYSTEM = (
    r"C:\Windows\Fonts\YuGothB.ttc", r"C:\Windows\Fonts\malgunbd.ttf", r"C:\Windows\Fonts\msyhbd.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Bold.ttc", "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
)

Color = Tuple[int, int, int]


def known(design: Any) -> str:
    return design if design in DESIGNS else DESIGNS[0]


# ── type ────────────────────────────────────────────────────────────────

def _font(path: str, size: int, weight: Optional[str] = None):
    from PIL import ImageFont
    font = ImageFont.truetype(path, size)
    if weight:
        try:
            font.set_variation_by_name(weight)
        except OSError:  # a font of one weight
            pass
    return font


def _has(path: str, text: str) -> bool:
    """does this font have every letter of the text? one it lacks draws as the
    same empty box as a letter that doesn't exist"""
    try:
        font = _font(path, 40)
        box = bytes(font.getmask("\uffff"))
        return all(bytes(font.getmask(c)) != box for c in set(text) if not c.isspace())
    except OSError:
        return False


def font_for(text: str, wanted: str) -> Optional[str]:
    """the file to set this text in: the look's own font, else one that has the
    letters. none when nothing here does: better no name than empty boxes."""
    for name in (wanted, *_STAND_INS):
        path = os.path.join(FONT_DIR, name)
        if _has(path, text):
            return path
    return next((p for p in _SYSTEM if os.path.isfile(p) and _has(p, text)), None)


def _lines(draw, text: str, font, width: float) -> List[str]:
    """words into lines. one too long for a line, or a language that doesn't
    put spaces between words, breaks inside."""
    out: List[str] = []
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
            continue
        if line:
            out.append(line)
        line = word
        while draw.textlength(line, font=font) > width and len(line) > 1:
            cut = 1
            while draw.textlength(line[:cut + 1], font=font) <= width:
                cut += 1
            out.append(line[:cut])
            line = line[cut:]
    if line:
        out.append(line)
    return out


def _fit(draw, text: str, path: str, weight: Optional[str], width: float, height: float,
         biggest: int, smallest: int, leading: float):
    """(font, lines, step) of the largest size the text fits the box at. words
    stay whole while a size that allows it exists; past the smallest the last
    line ends in an ellipsis."""
    longest = max(text.split(), key=len, default=text)
    broken = None
    size = biggest / 0.95
    while (size := size * 0.95) >= smallest:
        font = _font(path, round(size), weight)
        lines = _lines(draw, text, font, width)
        if len(lines) * size * leading > height:
            continue
        if draw.textlength(longest, font=font) <= width:
            return font, lines, size * leading
        broken = broken or (font, lines, size * leading)
    if broken:
        return broken
    font = _font(path, smallest, weight)
    lines = _lines(draw, text, font, width)[:max(1, int(height // (smallest * leading)))]
    while lines[-1] and draw.textlength(lines[-1] + "…", font=font) > width:
        lines[-1] = lines[-1][:-1]
    lines[-1] = lines[-1].rstrip() + "…"
    return font, lines, smallest * leading


# ── colour ──────────────────────────────────────────────────────────────

def _rgb(hue: float, saturation: float, value: float) -> Color:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(hue % 1, saturation, value))  # type: ignore[return-value]


def _hue(image, name: str) -> Tuple[float, float]:
    """(hue, how colourful) of a picture; of the name when there is none"""
    if image is None:
        digest = hashlib.sha256((name or "playlist").encode("utf-8")).digest()
        return digest[0] / 256, 1.0
    weights = [0.0] * 24
    raw = image.convert("RGB").resize((32, 32)).tobytes()
    for r, g, b in zip(raw[::3], raw[1::3], raw[2::3], strict=True):
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        weights[int(h * 24) % 24] += s * v
    best = max(range(24), key=weights.__getitem__)
    return (best + 0.5) / 24, min(1.0, sum(weights) / (32 * 32) * 2.2)


def _inks(images: List[Any], name: str) -> Tuple[Color, Color, Color]:
    """(dark, bright, paper), all of one family"""
    hue, colourful = _hue(images[0] if images else None, name)
    strong = 0.25 + 0.6 * colourful
    return _rgb(hue, strong, 0.15), _rgb(hue + 0.02, strong * 0.85, 0.98), _rgb(hue, 0.07 * colourful, 0.95)


def _square(image, side: int):
    from PIL import ImageOps
    return ImageOps.fit(image, (side, side), method=3)


def _fade(top: Color, bottom: Color, side: int):
    from PIL import Image
    strip = Image.new("RGB", (1, side))
    for y in range(side):
        t = y / (side - 1)
        strip.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True)))
    return strip.resize((side, side))


# ── the looks ───────────────────────────────────────────────────────────

def background(design: str, images: List[Any], name: str, turn: int = 0):
    """the picture without the name. ``images``: the playlist's albums (PIL),
    most used first; none gives colours from the name."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps
    if images:
        turn %= len(images)
        images = images[turn:] + images[:turn]
    dark, bright, paper = _inks(images, name)

    if design == "duotone":
        if not images:
            return _fade(bright, dark, SIDE)
        grey = ImageOps.autocontrast(_square(images[0], SIDE).convert("L"), cutoff=1)
        return ImageOps.colorize(grey, black=dark, white=bright)

    if design == "haze":
        if not images:
            return Image.blend(_fade(dark, bright, SIDE), Image.new("RGB", (SIDE, SIDE), dark), 0.38)
        canvas = Image.new("RGB", (SIDE, SIDE))
        half = SIDE // 2
        tiles = (images * 4)[:4] if len(images) < 4 else images[:4]
        for i, im in enumerate(tiles):
            canvas.paste(_square(im, half), ((i % 2) * half, (i // 2) * half))
        canvas = ImageEnhance.Color(canvas.filter(ImageFilter.GaussianBlur(SIDE / 9))).enhance(1.6)
        return Image.blend(canvas, Image.new("RGB", canvas.size, dark), 0.38)

    if design == "poster":
        canvas = Image.new("RGB", (SIDE, SIDE), paper)
        frame = round(SIDE * 0.6)
        art = _square(images[0], frame) if images else _fade(bright, dark, frame)
        canvas.paste(art, (round(SIDE * 0.075), round(SIDE * 0.075)))
        # a strip of the art's colours down the side, like a print's
        ImageDraw.Draw(canvas).rectangle(
            [round(SIDE * 0.715), round(SIDE * 0.075), round(SIDE * 0.925), round(SIDE * 0.075) + frame - 1], fill=dark)
        ImageDraw.Draw(canvas).rectangle(
            [round(SIDE * 0.715), round(SIDE * 0.075), round(SIDE * 0.925), round(SIDE * 0.075) + frame // 3], fill=bright)
        return canvas

    # type: one colour, the name does the rest
    return Image.new("RGB", (SIDE, SIDE), bright if turn % 2 == 0 else dark)


def set_name(design: str, picture: bytes, name: str, label: str) -> bytes:
    """the name on a picture ``background`` made, the way that look sets it"""
    from PIL import Image, ImageDraw
    image = Image.open(io.BytesIO(picture)).convert("RGB")
    side = image.width
    draw = ImageDraw.Draw(image)
    name = " ".join((name or "").split())[:120] or "Playlist"
    pad = round(side * 0.075)
    inner = side - 2 * pad

    corner = image.getpixel((side - 4, side - 4))
    light = sum(c * w for c, w in zip(corner, (299, 587, 114), strict=True)) / 1000 > 140
    ink = (18, 18, 22) if light else (255, 255, 255)

    font_file, weight, box, biggest, leading, upper, centre = {
        "type": ("Anton-Regular.ttf", None, (pad, pad, inner, round(side * 0.77)), 0.42, 1.12, True, False),
        "duotone": ("Montserrat.ttf", "Black", (pad, round(side * 0.5), inner, round(side * 0.36)), 0.15, 1.02, False, False),
        "haze": ("Gelasio.ttf", "Bold", (pad, round(side * 0.2), inner, round(side * 0.56)), 0.17, 1.12, False, True),
        "poster": ("Oswald.ttf", "Bold", (pad, round(side * 0.705), inner, round(side * 0.2)), 0.14, 1.12, True, False),
    }[design]
    text = name.upper() if upper else name
    path = font_for(text, font_file)
    if path is None:
        logger.info("no font here has the letters of %r: its cover goes without the name", name)
        return _encoded(image)
    if os.path.basename(path) != font_file:
        weight = None
    x, y, width, height = box
    font, lines, step = _fit(draw, text, path, weight, width, height,
                             round(side * biggest), round(side * 0.05), leading)
    tall = len(lines) * step
    if design == "duotone":  # sits on the bottom of its box, over a shade
        y += height - tall
        image = _shaded(image, y - side * 0.12)
        draw = ImageDraw.Draw(image)
        ink = (255, 255, 255)
    elif centre:
        y += (height - tall) / 2
        ink = (255, 255, 255)
    for line in lines:
        at = x + (width - draw.textlength(line, font=font)) / 2 if centre else x
        # sat on its own line: fonts put different room over their letters
        draw.text((at, y + step * 0.86), line, font=font, fill=ink, anchor="ls")
        y += step

    small = _font(os.path.join(FONT_DIR, "Inter-SemiBold.ttf"), round(side * 0.027))
    at = pad if not centre else (side - draw.textlength(label.upper(), font=small)) / 2
    draw.text((at, side - pad), label.upper(), font=small, fill=ink, anchor="ls")
    return _encoded(image)


def _shaded(image, start: float):
    """darker from ``start`` down, so white reads on any print"""
    from PIL import Image
    side = image.width
    start = max(0, int(start))
    mask = Image.new("L", (1, side), 0)
    for y in range(start, side):
        mask.putpixel((0, y), int(190 * ((y - start) / (side - start)) ** 0.8))
    return Image.composite(Image.new("RGB", image.size, (8, 8, 12)), image, mask.resize(image.size))


def _encoded(image) -> bytes:
    out = io.BytesIO()
    image.save(out, "WEBP", quality=90)
    return out.getvalue()
