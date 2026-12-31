"""Overlay compositor — render a template's layers onto a poster.

render_overlay(base_bytes, definition, values) returns JPEG bytes with the
template's text/badges/logos/shapes burned in. Positions are the same normalized
+ anchored model the editor uses, so the render matches the on-canvas preview.

Pure and testable: the only I/O is fetching remote images for logo/image layers,
and that's injected via `image_loader` (defaults to requests).
"""

from __future__ import annotations

from functools import lru_cache
import io
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from utils.logging_config import get_logger

from .fields import format_field, format_rating_score
from .logos import logo_ref, rating_logo_ref

logger = get_logger("video.overlays.compositor")

# 9-point anchors: fraction of the ELEMENT that pins to (x*W, y*H).
_ANCHOR = {
    "top-left": (0.0, 0.0), "top-center": (0.5, 0.0), "top-right": (1.0, 0.0),
    "mid-left": (0.0, 0.5), "center": (0.5, 0.5), "mid-right": (1.0, 0.5),
    "bottom-left": (0.0, 1.0), "bottom-center": (0.5, 1.0), "bottom-right": (1.0, 1.0),
}

# We BUNDLE Inter (the editor's default/preview face) so the render matches the
# on-canvas preview AND works in a minimal container that ships no system fonts —
# the old code trusted system DejaVu, which is absent in the slim Docker image, so
# every text badge fell back to Pillow's tiny load_default() and rendered invisible.
# Per-family fidelity (Bebas/Anton/Oswald/… as themselves) is a follow-up; for now
# all families use Inter at the nearest bundled weight, which always renders.
_FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")
_INTER_WEIGHTS = {
    400: "Inter-Regular.ttf", 500: "Inter-Medium.ttf", 600: "Inter-SemiBold.ttf",
    700: "Inter-Bold.ttf", 800: "Inter-ExtraBold.ttf", 900: "Inter-Black.ttf",
}
# The display families the editor offers, bundled (OFL) so the render matches
# the on-canvas preview — WYSIWYG type instead of everything-as-Inter.
# (file, is_variable). Variable fonts get their Weight axis set per request
# (Montserrat's default instance is Thin — the axis must ALWAYS be applied);
# single-weight display faces (Archivo Black / Bebas / Anton) ignore weight.
# 'Georgia' renders as Gelasio, its metric-compatible libre twin.
_FAMILY_FILES = {
    "Archivo":         ("ArchivoBlack-Regular.ttf", False),
    "Oswald":          ("Oswald.ttf",               True),
    "Bebas":           ("BebasNeue-Regular.ttf",    False),
    "Anton":           ("Anton-Regular.ttf",        False),
    "RobotoCondensed": ("RobotoCondensed.ttf",      True),
    "Montserrat":      ("Montserrat.ttf",           True),
    "Georgia":         ("Gelasio.ttf",              True),
}


def _inter(wsel: int, px: int):
    """The bundled Inter weight — the always-present fallback."""
    try:
        return ImageFont.truetype(os.path.join(_FONT_DIR, _INTER_WEIGHTS[wsel]), px)
    except Exception:
        logger.warning("bundled Inter weight %s failed to load", wsel, exc_info=True)
        for n in (("DejaVuSans-Bold.ttf" if wsel >= 700 else "DejaVuSans.ttf"), "DejaVuSans.ttf"):
            try:
                return ImageFont.truetype(n, px)
            except Exception:
                continue
    return ImageFont.load_default()


def _font(family: str, weight, px: int):
    px = max(1, int(px))
    w = _as_int(weight, 800)
    fam = str(family or "Inter")
    return _cached_font(fam, w, px)


@lru_cache(maxsize=128)
def _cached_font(fam: str, w: int, px: int):
    # Text fitting tries many pixel sizes. Bound the retained font handles.
    font = None
    spec = _FAMILY_FILES.get(fam)
    if spec is not None:
        fname, variable = spec
        try:
            font = ImageFont.truetype(os.path.join(_FONT_DIR, fname), px)
            if variable:
                # Clamp the weight into the font's actual axis range and set
                # every axis (Weight to our value, others to their default).
                try:
                    values = []
                    for ax in font.get_variation_axes():
                        name = ax.get("name")
                        name = name.decode() if isinstance(name, bytes) else str(name)
                        if "weight" in name.lower() or "wght" in name.lower():
                            values.append(min(max(w, ax["minimum"]), ax["maximum"]))
                        else:
                            values.append(ax["default"])
                    font.set_variation_by_axes(values)
                except Exception:   # noqa: BLE001 - default instance beats no font
                    logger.debug("variation axes failed for %s", fname, exc_info=True)
        except Exception:   # noqa: BLE001 - fall through to Inter
            logger.warning("bundled family %s failed to load", fam, exc_info=True)
            font = None
    if font is None:
        wsel = min(_INTER_WEIGHTS, key=lambda a: abs(a - w))
        font = _inter(wsel, px)
    return font


def _as_int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _as_float(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _hex_rgba(hex_str, alpha=1.0):
    h = str(hex_str or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        n = int(h, 16)
    except ValueError:
        n = 0
    a = max(0, min(255, int(round(_as_float(alpha, 1.0) * 255))))
    return ((n >> 16) & 255, (n >> 8) & 255, n & 255, a)


def _place(x, y, W, H, ew, eh, anchor):
    ax, ay = _ANCHOR.get(anchor, _ANCHOR["center"])
    return int(round(x * W - ax * ew)), int(round(y * H - ay * eh))


def _rounded_mask(w, h, radius):
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    r = int(max(0, min(radius, min(w, h) / 2)))
    if r > 0:
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    else:
        d.rectangle([0, 0, w - 1, h - 1], fill=255)
    return m


def _linear_gradient(w, h, c1, c2, angle):
    """A w×h RGBA linear gradient c1→c2 at `angle` degrees (CSS convention: 180 =
    top→bottom). Built cheaply as a 1-D ramp, rotated, then centre-cropped."""
    w = max(1, w); h = max(1, h)
    diag = int(math.hypot(w, h)) + 2
    ramp = Image.new("RGBA", (1, diag))
    for i in range(diag):
        t = i / (diag - 1) if diag > 1 else 0
        ramp.putpixel((0, i), tuple(int(round(c1[k] + (c2[k] - c1[k]) * t)) for k in range(4)))
    left, top = (diag - w) // 2, (diag - h) // 2
    turn = (180 - _as_float(angle, 180)) % 360
    if turn in (0, 90, 180, 270):
        # A rotated one-pixel ramp is constant along its other axis.
        # Preserve Pillow's RGBA resize rounding before the rotation.
        strip = ramp.resize((2, diag)).crop((0, 0, 1, diag))
        if turn:
            strip = strip.rotate(turn, expand=True)
        if turn in (90, 270):
            return strip.crop((left, 0, left + w, 1)).resize((w, h), Image.NEAREST)
        return strip.crop((0, top, 1, top + h)).resize((w, h), Image.NEAREST)
    grad = ramp.resize((diag, diag))
    grad = grad.rotate(turn, resample=Image.BICUBIC, expand=False)
    return grad.crop((left, top, left + w, top + h))


def _text_tile(layer, W, H, values):
    binding = layer.get("binding")
    if binding:
        text = format_field(binding.get("field"), (values or {}).get(binding.get("field")))
        if text is None:
            return None            # no value → don't render (matches editor placeholder)
    else:
        text = layer.get("text") or ""
    text = str(text)
    if text == "":
        return None
    if layer.get("upper"):
        text = text.upper()
    px = max(1, int(_as_float(layer.get("size"), 0.06) * H))
    font = _font(layer.get("font") or "Inter", layer.get("weight"), px)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    track_px = _as_float(layer.get("tracking"), 0) * px   # letter-spacing (fraction of font size)

    def _text_w(f, t, tp):
        if tp:
            return sum(f.getlength(ch) for ch in t) + tp * max(0, len(t) - 1)
        bb = probe.textbbox((0, 0), t, font=f, anchor="ls")
        return bb[2] - bb[0]

    # Auto-fit: cap the (tracked) glyph width at maxW·W by shrinking the font (matches
    # the editor's canvas-measured shrink). Keeps a long title on the poster.
    max_w = _as_float(layer.get("maxW"), 0)
    if max_w > 0:
        w0 = _text_w(font, text, track_px)
        cap = max_w * W
        if w0 > cap > 0:
            ratio = cap / w0
            px = max(1, int(px * ratio))
            track_px *= ratio
            font = _font(layer.get("font") or "Inter", layer.get("weight"), px)
    # Width hugs the glyphs (tight horizontal box → clean horizontal anchoring), but
    # HEIGHT comes from the font's line metrics (ascent+descent), NOT the glyph-tight
    # bbox. That makes a badge the SAME height for "1080p" and "SD" — content with or
    # without descenders/ascenders stays vertically aligned in the burn, exactly like
    # the editor (which measures the DOM line box). Measure/draw off the baseline
    # (anchor "ls") for a content-independent vertical origin.
    stroke = layer.get("stroke") or {}
    stroke_w = int(round(_as_float(stroke.get("w"), 0) * px)) if stroke.get("enabled") else 0
    stroke_fill = _hex_rgba(stroke.get("color"), 1.0) if stroke_w > 0 else None
    if track_px:
        tw = int(math.ceil(_text_w(font, text, track_px)))   # advance-based; excludes stroke
        left_bearing = 0
        extra = stroke_w                        # tracked path adds its own stroke room on each side
    else:
        l, _t, r, _b = probe.textbbox((0, 0), text, font=font, anchor="ls", stroke_width=stroke_w)
        tw = int(math.ceil(r - l))              # already includes the stroke extent
        left_bearing = l
        extra = 0
    ascent, descent = font.getmetrics()
    th = ascent + descent + 2 * stroke_w   # stroke extends past ascent/descent — keep it in the box
    bg = layer.get("bg") or {}
    pill = bool(bg.get("enabled"))
    padx = int(_as_float(bg.get("padX"), 0) * H) if pill else 0
    pady = int(_as_float(bg.get("padY"), 0) * H) if pill else 0
    shadow = bool(layer.get("shadow"))
    if shadow:
        sdx = _as_float(layer.get("shadowDx"), 0.0) * px
        sdy = _as_float(layer.get("shadowDy"), 0.12) * px
        sblur = max(0.0, _as_float(layer.get("shadowBlur"), 0.3) * px)
        scol = _hex_rgba(layer.get("shadowColor", "#000000"), _as_float(layer.get("shadowOpacity"), 0.55))
        sh = int(math.ceil(max(abs(sdx), abs(sdy)) + sblur * 2)) + 1
    else:
        sh = 0
    tile_w = max(1, tw + 2 * (padx + extra) + sh)
    tile_h = max(1, th + 2 * pady + sh)
    tile = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    if pill:
        bw, bh = tw + 2 * (padx + extra), th + 2 * pady
        radius = max(0, min(int(_as_float(bg.get("radius"), 0) * H), bh // 2))
        d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=radius,
                            fill=_hex_rgba(bg.get("color"), bg.get("opacity", 0.6)))
        _bg_border(tile, bg, bw, bh, radius, H)
    # Hug left (remove the left side-bearing); baseline sits `ascent` below the box top
    # (+ stroke room so the outline isn't clipped at the top).
    bx = padx + extra - left_bearing
    by = pady + ascent + stroke_w

    def _draw(dr, ox, oy, fill, sw=0, sf=None):
        if track_px:
            x = ox
            for ch in text:
                dr.text((x, oy), ch, font=font, fill=fill, anchor="ls", stroke_width=sw, stroke_fill=sf)
                x += font.getlength(ch) + track_px
        else:
            dr.text((ox, oy), text, font=font, fill=fill, anchor="ls", stroke_width=sw, stroke_fill=sf)

    if shadow:
        if sblur > 0.5:
            shl = Image.new("RGBA", tile.size, (0, 0, 0, 0))
            _draw(ImageDraw.Draw(shl), bx + sdx, by + sdy, scol)
            tile = Image.alpha_composite(tile, shl.filter(ImageFilter.GaussianBlur(sblur)))
            d = ImageDraw.Draw(tile)
        else:
            _draw(d, bx + int(round(sdx)), by + int(round(sdy)), scol)
    _draw(d, bx, by, _hex_rgba(layer.get("color"), 1.0), stroke_w, stroke_fill)
    return tile


def _image_tile(layer, W, H, values, image_loader):
    src = (values or {}).get("logo_url") if layer.get("logo") else layer.get("src")
    if not src:
        return None
    try:
        data = image_loader(src)
        if not data:
            return None
        img = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception:
        logger.warning("overlay image load failed for %s", src, exc_info=True)
        return None
    tw = max(1, int(_as_float(layer.get("w"), 0.4) * W))
    scale = tw / img.width if img.width else 1
    th = max(1, int(img.height * scale))
    img = img.resize((tw, th))
    if layer.get("grayscale"):
        a = img.getchannel("A")
        g = ImageOps.grayscale(img)
        img = Image.merge("RGBA", (g, g, g, a))
    radius = int(_as_float(layer.get("radius"), 0) * tw)   # corner radius as fraction of width
    if radius > 0:
        img.putalpha(ImageChops.multiply(img.getchannel("A"), _rounded_mask(tw, th, radius)))
    border = layer.get("border") or {}
    if border.get("enabled"):
        bw = max(1, int(_as_float(border.get("w"), 0.004) * H))
        off = bw / 2
        ImageDraw.Draw(img).rounded_rectangle(
            [off, off, tw - 1 - off, th - 1 - off],
            radius=max(0, radius - bw // 2), outline=_hex_rgba(border.get("color"), 1.0), width=bw)
    return img


def _shape_tile(layer, W, H):
    kind = layer.get("shapeKind") or "rect"
    tw = max(1, int(_as_float(layer.get("w"), 0.5) * W))
    if kind == "line":
        th = max(1, int(_as_float(layer.get("thickness"), 0.006) * H))
    else:
        th = max(1, int(_as_float(layer.get("h"), 0.12) * H))
    fill = layer.get("fill") or {}
    if fill.get("grad"):
        paint = _linear_gradient(tw, th, _hex_rgba(fill.get("c1"), fill.get("a1", 1)),
                                 _hex_rgba(fill.get("c2"), fill.get("a2", 0)), fill.get("dir", 180))
    else:
        paint = Image.new("RGBA", (tw, th), _hex_rgba(fill.get("c1"), fill.get("a1", 1)))
    radius = int(_as_float(layer.get("radius"), 0) * H)
    # build the shape mask by kind
    mask = Image.new("L", (tw, th), 0)
    md = ImageDraw.Draw(mask)
    if kind == "ellipse":
        md.ellipse([0, 0, tw - 1, th - 1], fill=255)
    elif kind == "line":
        md.rounded_rectangle([0, 0, tw - 1, th - 1], radius=th // 2, fill=255)   # rounded caps
    else:
        r = int(max(0, min(radius, min(tw, th) / 2)))
        (md.rounded_rectangle if r > 0 else md.rectangle)(
            [0, 0, tw - 1, th - 1], **({"radius": r, "fill": 255} if r > 0 else {"fill": 255}))
    tile = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    tile.paste(paint, (0, 0), mask)
    # optional border (not on lines)
    border = layer.get("border") or {}
    if border.get("enabled") and kind != "line":
        bw = max(1, int(_as_float(border.get("w"), 0.004) * H))
        bcol = _hex_rgba(border.get("color"), 1.0)
        bd = ImageDraw.Draw(tile)
        off = bw / 2
        box = [off, off, tw - 1 - off, th - 1 - off]
        if kind == "ellipse":
            bd.ellipse(box, outline=bcol, width=bw)
        else:
            r = int(max(0, min(radius, min(tw, th) / 2)))
            bd.rounded_rectangle(box, radius=max(0, r - bw // 2), outline=bcol, width=bw)
    return tile


def _star_points(cx, cy, r_out, r_in, n=5):
    pts = []
    for i in range(n * 2):
        r = r_out if i % 2 == 0 else r_in
        ang = -math.pi / 2 + i * math.pi / n
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


# rating field → its max (so value/max fills the stars correctly)
_RATING_MAX = {"rt": 100.0, "rt_critic": 100.0, "rt_audience": 100.0, "metacritic": 100.0,
               "imdb": 10.0, "tmdb": 10.0, "trakt": 10.0, "tvmaze": 10.0, "anilist": 100.0}


_BG_ALIGN = {"left": 0.0, "center": 0.5, "right": 1.0, "top": 0.0, "middle": 0.5, "bottom": 1.0}


def _bg_align(align):
    """(ax, ay) in 0..1 from a 'h v' align string (e.g. 'left top'); defaults centred."""
    parts = str(align or "center middle").split()
    ax = _BG_ALIGN.get(parts[0] if parts else "center", 0.5)
    ay = _BG_ALIGN.get(parts[1] if len(parts) > 1 else "middle", 0.5)
    return ax, ay


def _bg_wrap(tile, layer, W, H):
    """Wrap a content tile in a rounded-rectangle background — the shared `bg`
    model (enabled/color/opacity/radius/padX/padY + optional line border, fixed
    w/h and content align). No-op when the layer's bg isn't enabled. Lets non-text
    layers (e.g. rating stars, logo badges) sit on a pill."""
    bg = layer.get("bg") or {}
    if not bg.get("enabled"):
        return tile
    padx = int(_as_float(bg.get("padX"), 0) * H)
    pady = int(_as_float(bg.get("padY"), 0) * H)
    cw, ch = tile.size
    # Fixed box size (back_width/back_height) overrides content-hugging when > 0.
    fw, fh = _as_float(bg.get("w"), 0) * W, _as_float(bg.get("h"), 0) * H
    ow = max(1, int(round(fw)) if fw > 0 else cw + 2 * padx)
    oh = max(1, int(round(fh)) if fh > 0 else ch + 2 * pady)
    out = Image.new("RGBA", (ow, oh), (0, 0, 0, 0))
    radius = max(0, min(int(_as_float(bg.get("radius"), 0) * H), oh // 2))
    ImageDraw.Draw(out).rounded_rectangle(
        [0, 0, ow - 1, oh - 1], radius=radius,
        fill=_hex_rgba(bg.get("color", "#000000"), bg.get("opacity", 0.6)))
    # Align content within the box (matters once the box is fixed/larger than it).
    ax, ay = _bg_align(bg.get("align"))
    ix = padx + int(round(ax * (ow - 2 * padx - cw)))
    iy = pady + int(round(ay * (oh - 2 * pady - ch)))
    out.alpha_composite(tile, (max(0, min(ix, ow - cw)), max(0, min(iy, oh - ch))))
    _bg_border(out, bg, ow, oh, radius, H)
    return out


def _bg_border(img, bg, ow, oh, radius, H):
    """Draw the optional back_line border on a background box, inset so it isn't clipped."""
    lw = int(round(_as_float(bg.get("lineW"), 0) * H))
    if not (bg.get("line") and lw > 0):
        return
    inset = lw // 2
    ImageDraw.Draw(img).rounded_rectangle(
        [inset, inset, ow - 1 - inset, oh - 1 - inset], radius=max(0, radius - inset),
        outline=_hex_rgba(bg.get("lineColor", "#ffffff"), 1.0), width=lw)


def _rating_tile(layer, W, H, values):
    """A row of stars filled proportionally to a bound rating (imdb/tmdb/rt/metacritic).
    Skipped when the title has no such rating."""
    field = layer.get("field") or "imdb"
    val = (values or {}).get(field)
    if val is None or val == "":
        return None
    try:
        val = float(val)
    except (TypeError, ValueError):
        return None
    frac = max(0.0, min(1.0, val / _RATING_MAX.get(field, 10.0)))
    n = max(1, int(_as_float(layer.get("stars"), 5)))
    sz = max(4, int(_as_float(layer.get("size"), 0.05) * H))
    gap = int(_as_float(layer.get("gap"), 0.2) * sz)
    r_out, r_in = sz / 2.0, sz * 0.21
    total_w = n * sz + (n - 1) * gap
    track = _hex_rgba(layer.get("emptyColor", "#ffffff"), _as_float(layer.get("emptyOpacity"), 0.28))
    fillc = _hex_rgba(layer.get("color", "#f5c518"), 1.0)   # IMDb gold default

    def _stars(color):
        im = Image.new("RGBA", (total_w, sz), (0, 0, 0, 0))
        dd = ImageDraw.Draw(im)
        for i in range(n):
            dd.polygon(_star_points(i * (sz + gap) + sz / 2.0, sz / 2.0, r_out, r_in), fill=color)
        return im

    tile = _stars(track)
    fill_layer = _stars(fillc)
    reveal = Image.new("L", (total_w, sz), 0)
    ImageDraw.Draw(reveal).rectangle([0, 0, max(0, int(round(frac * total_w)) - 1), sz], fill=255)
    tile.paste(fill_layer, (0, 0), ImageChops.multiply(fill_layer.getchannel("A"), reveal))
    return _bg_wrap(tile, layer, W, H)


def _row_tile(layer, W, H, values):
    """Auto-layout badge row: render each bound field as a badge in the row's shared
    style, flow them left-to-right with a gap, and SKIP any field with no value so the
    bar closes up (no holes). All badges share a style → equal content-independent
    heights → they're level; centre them vertically for safety."""
    style = layer.get("style") or {}
    gap = int(round(_as_float(layer.get("gap"), 0.014) * W))
    tiles = []
    for f in (layer.get("fields") or []):
        child = dict(style)
        child["type"] = "text"
        child["binding"] = {"field": f}
        t = _text_tile(child, W, H, values)
        if t is not None:
            tiles.append(t)
    if not tiles:
        return None
    total_w = sum(t.width for t in tiles) + gap * (len(tiles) - 1)
    max_h = max(t.height for t in tiles)
    out = Image.new("RGBA", (max(1, total_w), max(1, max_h)), (0, 0, 0, 0))
    x = 0
    for t in tiles:
        out.alpha_composite(t, (x, (max_h - t.height) // 2))
        x += t.width + gap
    return out


# A corner ribbon is a FILLED right-triangle "flag" seated flush in a corner
# (right-angle at the corner tip), with its label along the diagonal. One `size`
# knob = leg length as a fraction of the short side, i.e. how far down each edge
# the flag reaches; it stays glued to the corner as it grows.
_FLAG_TRI = {   # triangle vertices inside an L×L tile, right-angle at the poster corner
    "top-right":    lambda L: [(L, 0), (0, 0), (L, L)],
    "top-left":     lambda L: [(0, 0), (L, 0), (0, L)],
    "bottom-right": lambda L: [(L, L), (L, 0), (0, L)],
    "bottom-left":  lambda L: [(0, L), (0, 0), (L, L)],
}
_FLAG_CENTROID = {   # label anchor (fraction of the L×L tile)
    "top-right": (2 / 3, 1 / 3), "top-left": (1 / 3, 1 / 3),
    "bottom-right": (2 / 3, 2 / 3), "bottom-left": (1 / 3, 2 / 3),
}
_FLAG_CSS_ROT = {   # label angle (CSS clockwise), parallel to the corner's diagonal
    "top-left": -45, "top-right": 45, "bottom-left": 45, "bottom-right": -45,
}


def _ribbon_size(layer):
    s = layer.get("size")
    if s is None:
        s = layer.get("dist", 0.2)   # migrate pre-flag ribbons that only stored `dist`
    return _as_float(s, 0.2)


def _ribbon_tile(layer, W, H):
    """A filled corner-flag triangle with its label along the diagonal.
    render_overlay pastes it flush into the corner (no rotation — baked in here)."""
    m = min(W, H)
    L = max(4, int(round(_ribbon_size(layer) * m)))
    corner = layer.get("corner") or "top-right"
    tile = Image.new("RGBA", (L, L), (0, 0, 0, 0))
    verts = _FLAG_TRI.get(corner, _FLAG_TRI["top-right"])(L)
    ImageDraw.Draw(tile).polygon(
        verts, fill=_hex_rgba(layer.get("color", "#d11e2a"), _as_float(layer.get("bandOpacity"), 1.0)))
    text = str(layer.get("text") or "")
    if layer.get("upper"):
        text = text.upper()
    if text:
        band = L / math.sqrt(2)   # perpendicular width of the flag's strip
        px = max(1, int(band * _as_float(layer.get("textScale"), 0.42)))
        font = _font(layer.get("font") or "Inter", layer.get("weight"), px)
        tw = int(ImageDraw.Draw(Image.new("RGBA", (1, 1))).textlength(text, font=font))
        ttile = Image.new("RGBA", (tw + 6, px * 2 + 6), (0, 0, 0, 0))
        ImageDraw.Draw(ttile).text((ttile.width / 2, ttile.height / 2), text, font=font,
                                   fill=_hex_rgba(layer.get("textColor", "#ffffff"), 1.0), anchor="mm")
        ttile = ttile.rotate(-_FLAG_CSS_ROT.get(corner, 45), resample=Image.BICUBIC, expand=True)
        fx, fy = _FLAG_CENTROID.get(corner, _FLAG_CENTROID["top-right"])
        cx, cy = int(fx * L), int(fy * L)
        tile.alpha_composite(ttile, (cx - ttile.width // 2, cy - ttile.height // 2))
    return tile


def _ribbon_placement(layer, W, H):
    """Seat the L×L flag flush in its corner. No rotation — the tile is already oriented."""
    m = min(W, H)
    L = _ribbon_size(layer) * m
    corner = layer.get("corner") or "top-right"
    cx = (L / 2) if "left" in corner else (W - L / 2)
    cy = (L / 2) if "top" in corner else (H - L / 2)
    return cx, cy, 0


def names_airing(definition) -> bool:
    """a template with a rule on the Airing status (#2493). one without it was
    made before Airing existed, and its Returning rules still mean a running
    show: for it, an airing show reads as Returning"""
    from .fields import _status
    for layer in (definition or {}).get("layers") or []:
        w = layer.get("when") if isinstance(layer, dict) else None
        if isinstance(w, dict) and w.get("field") == "status" and _status(w.get("value")) == "Airing":
            return True
    return False


def _passes_when(layer, values, airing_known=True):
    """Conditional visibility: a layer with a `when` rule renders only if the title's
    data satisfies it. Mirrors the editor's whenPasses() exactly. ``airing_known``:
    the template has a rule on Airing (names_airing); without one, Airing is
    Returning, as it was before Airing existed."""
    w = layer.get("when")
    if not w or not w.get("field"):
        return True
    raw = (values or {}).get(w.get("field"))
    has = raw is not None and raw != ""
    op = w.get("op") or "exists"
    want = w.get("value")
    raw_word = raw
    if w.get("field") == "status" and has:
        # one vocabulary on both sides (#2490): 'Returning Series', 'continuing'
        # and 'returning' are the same status, whichever one a rule was saved with
        from .fields import _status
        raw_word = (values or {}).get("status_raw") or raw
        raw, want = _status(raw), (_status(want) or want)
        if raw == "Airing" and not airing_known:
            raw = "Returning"
    if op == "exists":
        return has
    if op == "neq":
        return (not has) or str(raw).lower() != str(want).lower()
    if not has:
        return False
    if op == "eq":
        return str(raw).lower() == str(want).lower()
    if op == "contains":
        # a status rule's text can be the provider's own word ('series') or ours
        return (str(w.get("value")).lower() in str(raw_word).lower()
                or str(want).lower() in str(raw).lower())
    try:
        a, b = float(raw), float(w.get("value"))
    except (TypeError, ValueError):
        return False
    return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}.get(op, True)


def _tile_for(layer, W, H, values, image_loader, logo_loader=None):
    kind = layer.get("type")
    if kind == "text":
        return _text_tile(layer, W, H, values)
    if kind == "row":
        return _row_tile(layer, W, H, values)
    if kind == "rating":
        return _rating_tile(layer, W, H, values)
    if kind == "rating_badge":
        return _rating_badge_tile(layer, W, H, values, logo_loader)
    if kind == "ribbon":
        return _ribbon_tile(layer, W, H)
    if kind == "image":
        return _image_tile(layer, W, H, values, image_loader)
    if kind == "logobadge":
        return _logobadge_tile(layer, W, H, values, logo_loader)
    if kind == "shape":
        return _shape_tile(layer, W, H)
    return None


def _default_loader(url):
    if str(url).startswith("asset://"):
        from .assets import AssetStore
        data = AssetStore.default().read_upload(str(url)[len("asset://"):])
        if data is None:
            raise FileNotFoundError(url)
        return data
    import requests
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return r.content


def _default_logo_loader(pack, name):
    try:
        from .assets import AssetStore
        return AssetStore.default().read_logo(pack, name)
    except Exception:
        return None


def _logobadge_tile(layer, W, H, values, logo_loader):
    """A field value shown as a brand logo from a drop-in pack, scaled to `w`
    (fraction of poster width) and optionally seated on the bg pill. Falls back to
    a formatted text badge when no matching logo file is present."""
    field = layer.get("field") or ""
    value = (values or {}).get(field)
    ref = logo_ref(field, value)
    data = None
    # a status logo dropped in under the provider's own word
    # ('returning_series.png') still matches after #2490's one word
    refs = [ref]
    if field == "status" and (values or {}).get("status_raw"):
        refs.append(logo_ref(field, values["status_raw"]))
    for cand in refs:
        if not cand or not logo_loader:
            continue
        try:
            data = logo_loader(cand[0], cand[1])
        except Exception:
            data = None
        if data:
            break
    if data:
        try:
            img = Image.open(io.BytesIO(data)).convert("RGBA")
            tw = max(1, int(_as_float(layer.get("w"), 0.12) * W))
            if img.width:
                img = img.resize((tw, max(1, round(img.height * tw / img.width))), Image.LANCZOS)
            return _bg_wrap(img, layer, W, H)
        except Exception:
            logger.warning("logo badge image failed (%s=%s)", field, value, exc_info=True)
    # No pack / no match → render the value as a styled text badge instead.
    text = format_field(field, value)
    if not text:
        return None
    return _text_tile({**layer, "text": text}, W, H, values)


# Built-in crisp fallback emblems for rating providers when the Kometa PNG pack
# isn't installed yet (#2327). Installing the pack replaces these with the
# official PNGs automatically via logo_loader("rating", name).
_RATING_FALLBACK_STYLE = {
    "imdb": ("IMDb", (245, 197, 24, 255), (16, 16, 16, 255), 1.9),
    "tmdb": ("TMDB", (1, 180, 228, 255), (13, 37, 63, 255), 1.95),
    "metacritic": ("MC", (102, 204, 51, 255), (16, 16, 16, 255), 1.3),
    "trakt": ("Trakt", (237, 28, 36, 255), (255, 255, 255, 255), 1.85),
    "tvmaze": ("TVm", (60, 148, 139, 255), (255, 255, 255, 255), 1.75),
    "anilist": ("AL", (2, 169, 255, 255), (11, 22, 34, 255), 1.3),
    "rt_fresh": ("RT", (250, 50, 10, 255), (255, 255, 255, 255), 1.15),
    "rt_rotten": ("RT", (90, 180, 45, 255), (255, 255, 255, 255), 1.15),
    "rt_aud_fresh": ("POP", (245, 197, 24, 255), (20, 20, 20, 255), 1.15),
    "rt_aud_rotten": ("POP", (110, 170, 55, 255), (20, 20, 20, 255), 1.15),
}


def _builtin_rating_logo(logo_name: str, logo_h: int) -> Image.Image:
    """Clean vector-drawn provider badge at `logo_h` pixels tall."""
    h = max(12, int(logo_h))
    label, bg_rgba, fg_rgba, aspect = _RATING_FALLBACK_STYLE.get(
        logo_name, ("★", (245, 197, 24, 255), (16, 16, 16, 255), 1.2)
    )
    w = max(h, int(round(h * aspect)))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if logo_name in ("rt_fresh", "rt_rotten"):
        # tomato / splat circle + green leaf
        pad = max(1, h // 10)
        d.ellipse([pad, pad + h // 8, w - pad, h - pad], fill=bg_rgba)
        d.polygon([(w // 2, pad), (w // 2 - h // 5, pad + h // 4), (w // 2 + h // 5, pad + h // 4)],
                  fill=(65, 175, 55, 255))
        return img
    if logo_name in ("rt_aud_fresh", "rt_aud_rotten"):
        # popcorn bucket (red/white stripes + yellow top; tilted green tint when rotten)
        pad = max(1, h // 10)
        d.rounded_rectangle([pad + w // 8, h // 3, w - pad - w // 8, h - pad],
                            radius=max(2, h // 10), fill=(220, 42, 34, 255))
        d.ellipse([pad, pad, w - pad, h // 2 + h // 8], fill=bg_rgba)
        return img
    rad = max(2, int(round(h * 0.22)))
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=rad, fill=bg_rgba)
    fpx = max(8, int(round(h * 0.54)))
    font = _font("Inter", 900, fpx)
    bbox = d.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((w - tw) / 2 - bbox[0], (h - th) / 2 - bbox[1]), label, font=font, fill=fg_rgba)
    return img


def _rating_badge_tile(layer, W, H, values, logo_loader):
    """Native rating provider logo + dynamic score badge (#2327).
    Supports horizontal and vertical layouts, percentage/decimal/numeric score
    formatting, official Kometa logo packs with built-in fallback marks, and
    auto-hides cleanly when rating data is unavailable."""
    provider = str(layer.get("provider") or layer.get("field") or "imdb").strip().lower()
    vals = values or {}
    raw = vals.get(provider)
    if raw is None and provider == "rt_critic":
        raw = vals.get("rt")
    elif raw is None and provider == "rt":
        raw = vals.get("rt_critic")
    score_text = format_rating_score(provider, raw, layer.get("format") or "auto")
    if not score_text:
        return None
    ref = rating_logo_ref(provider, raw)
    if not ref:
        return None

    px = max(8, int(round(_as_float(layer.get("size"), 0.036) * H)))
    logo_scale = max(0.5, min(3.0, _as_float(layer.get("logoScale"), 1.15)))
    logo_h = max(12, int(round(px * logo_scale)))
    gap = max(0, int(round(_as_float(layer.get("gap"), 0.010) * H)))
    layout = str(layer.get("layout") or "horizontal").strip().lower()

    # Load official PNG from Kometa pack if installed, else built-in crisp mark
    logo_img = None
    if logo_loader:
        try:
            data = logo_loader(ref[0], ref[1])
        except Exception:
            data = None
        if data:
            try:
                loaded = Image.open(io.BytesIO(data)).convert("RGBA")
                if loaded.height > 0:
                    lw = max(1, int(round(loaded.width * logo_h / loaded.height)))
                    logo_img = loaded.resize((lw, logo_h), Image.LANCZOS)
            except Exception:
                logger.warning("rating logo image failed (%s/%s)", ref[0], ref[1], exc_info=True)
    if logo_img is None:
        logo_img = _builtin_rating_logo(ref[1], logo_h)

    font = _font(layer.get("font") or "Inter", layer.get("weight", 800), px)
    color = _hex_rgba(layer.get("color", "#ffffff"), 1.0)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    tb = probe.textbbox((0, 0), score_text, font=font)
    tw, th = max(1, tb[2] - tb[0]), max(1, tb[3] - tb[1])
    text_tile = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(text_tile).text((-tb[0], -tb[1]), score_text, font=font, fill=color)

    if layout == "vertical":
        cw = max(logo_img.width, text_tile.width)
        ch = logo_img.height + gap + text_tile.height
        content = Image.new("RGBA", (max(1, cw), max(1, ch)), (0, 0, 0, 0))
        content.alpha_composite(logo_img, ((cw - logo_img.width) // 2, 0))
        content.alpha_composite(text_tile, ((cw - text_tile.width) // 2, logo_img.height + gap))
    else:
        cw = logo_img.width + gap + text_tile.width
        ch = max(logo_img.height, text_tile.height)
        content = Image.new("RGBA", (max(1, cw), max(1, ch)), (0, 0, 0, 0))
        content.alpha_composite(logo_img, (0, (ch - logo_img.height) // 2))
        content.alpha_composite(text_tile, (logo_img.width + gap, (ch - text_tile.height) // 2))

    # Default to a clean dark pill background if bg wasn't explicitly set
    if "bg" not in layer:
        layer = {**layer, "bg": {"enabled": True, "color": "#11141a", "opacity": 0.84,
                                 "radius": 0.014, "padX": 0.016, "padY": 0.010}}
    return _bg_wrap(content, layer, W, H)


# Representative values so a gallery thumbnail's dynamic badges render something.
_THUMB_SAMPLE = {
    "resolution": "2160p", "hdr": "HDR", "video_codec": "hevc", "audio_codec": "atmos",
    "source": "bluray", "imdb": 8.4, "rt": 92, "rt_audience": 89, "metacritic": 81, "tmdb": 8.1,
    "trakt": 8.2, "tvmaze": 8.0, "anilist": 86,
    "content_rating": "PG-13", "status": "Returning", "year": 2021, "runtime": 148,
    "season_count": 4, "episode_count": 62, "title": "Example", "network": "HBO", "studio": "A24",
    "genre": "Sci-Fi",
}


def _neutral_base(w: int, h: int) -> bytes:
    """A dark vertical-gradient poster to preview a template against (no title art)."""
    img = Image.new("RGB", (w, h))
    top, bot = (38, 38, 49), (16, 16, 22)
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        row = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        for x in range(w):
            px[x, y] = row
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)
    return out.getvalue()


def _thumb_loader(url):
    """Thumbnail image loader: resolve uploaded asset:// files from disk, skip
    external http (a gallery preview shouldn't block on the network)."""
    if str(url).startswith("asset://"):
        from .assets import AssetStore
        return AssetStore.default().read_upload(str(url)[len("asset://"):])
    return None


def render_template_thumbnail(definition: dict, *, size=(300, 450), image_loader=None) -> bytes:
    """Render a template onto a neutral poster for the gallery. Dynamic badges use
    representative sample values so they show real-looking text."""
    return render_overlay(_neutral_base(size[0], size[1]), definition, _THUMB_SAMPLE,
                          image_loader=image_loader or _thumb_loader)


def render_overlay(base_bytes: bytes, definition: dict, values: dict | None = None,
                   *, image_loader=None, logo_loader=None) -> bytes:
    """Composite a template's layers onto poster art. Returns JPEG bytes at the
    base image's native resolution."""
    image_loader = image_loader or _default_loader
    logo_loader = logo_loader or _default_logo_loader
    canvas = Image.open(io.BytesIO(base_bytes)).convert("RGBA")
    W, H = canvas.size
    layers = (definition or {}).get("layers") or []
    airing_known = names_airing(definition)
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("hidden"):
            continue
        if not _passes_when(layer, values, airing_known):
            continue
        try:
            tile = _tile_for(layer, W, H, values, image_loader, logo_loader)
        except Exception:
            logger.warning("overlay layer render failed (%s)", layer.get("type"), exc_info=True)
            tile = None
        if tile is None:
            continue
        opacity = _as_float(layer.get("opacity"), 1.0)
        if opacity < 1.0:
            tile.putalpha(tile.getchannel("A").point(lambda a, o=opacity: int(a * o)))
        # Anchor the un-rotated box, then rotate around its centre (matches the
        # editor's transform-origin:center). CSS rotate() is clockwise; PIL is CCW,
        # so negate. expand=True grows the tile; re-centre it on the same point.
        ew0, eh0 = tile.size
        if layer.get("type") == "ribbon":
            cx, cy, rot = _ribbon_placement(layer, W, H)
        else:
            ax, ay = _ANCHOR.get(layer.get("anchor") or "center", _ANCHOR["center"])
            cx = _as_float(layer.get("x"), 0.5) * W - ax * ew0 + ew0 / 2
            cy = _as_float(layer.get("y"), 0.5) * H - ay * eh0 + eh0 / 2
            rot = _as_float(layer.get("rotation"), 0.0)
        if rot:
            tile = tile.rotate(-rot, resample=Image.BICUBIC, expand=True)
        ew, eh = tile.size
        left, top = int(round(cx - ew / 2)), int(round(cy - eh / 2))
        stamp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        stamp.paste(tile, (left, top), tile)   # paste clips to canvas bounds
        canvas = Image.alpha_composite(canvas, stamp)
    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="JPEG", quality=92)
    return out.getvalue()
