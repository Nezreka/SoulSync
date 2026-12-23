"""pack.py: the Soul City pack the TV apps draw (core/screensaver/roku_pack.py).

Takes bake_world.mjs's tiles and the web's art and writes the pack served at
/static/screensaver/roku/: the tiles cropped, every sprite cut from the web's
sheets at the size the web draws it, both at fhd (1:1 scene pixels) and hd
(2/3, for 720p), the city's mood as a wav, city.json (the index the apps
read) and pack.json (its manifest: the version and every file's sha256).

The version is core/screensaver/roku_pack.source_fingerprint(): a hash of
everything the pack is made from, so it only changes when the city does.

usage:
  python scripts/screensaver_pack/pack.py <soulsync checkout> <bake dir> <pack dir> [--release <dir>]

--release also writes the release assets: soulsync-roku-city.zip (the pack)
and soulsync-roku-city.json (pack.json plus the zip's own sha256), what a
source install downloads. needs pillow and numpy.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import sys
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HD = 2 / 3  # 720p rokus draw the 1080p scene at 2/3
SS = 4  # supersampling for procedural shapes

# ── colours ───────────────────────────────────────────────────────────


def rgba(color: str) -> tuple[float, float, float, float]:
    """'#rrggbb' or '#rrggbbaa' (the web's notation) to floats 0..1"""
    h = color.lstrip('#')
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
    return r, g, b, a


# ── a premultiplied float canvas, the parts of canvas 2d the web uses ─


class Canvas:
    def __init__(self, w: int, h: int, ox: float = 0, oy: float = 0):
        self.w, self.h = w, h
        self.ox, self.oy = ox, oy  # scene point drawn at pixel (0, 0)
        self.px = np.zeros((h, w, 4), np.float32)  # premultiplied rgba

    def _grid(self):
        ys, xs = np.mgrid[0 : self.h, 0 : self.w].astype(np.float32)
        return xs + 0.5 + self.ox, ys + 0.5 + self.oy

    def over(self, src: np.ndarray, alpha: float = 1.0):
        """source-over a premultiplied layer the canvas's size"""
        src = src * alpha
        self.px = src + self.px * (1 - src[..., 3:4])

    def fill(self, cover: np.ndarray, color):
        """cover (0..1 per pixel) filled with one colour, or a per-pixel colour array"""
        if isinstance(color, str):
            r, g, b, a = rgba(color)
            col = np.array([r * a, g * a, b * a, a], np.float32)
            layer = cover[..., None] * col
        else:
            layer = cover[..., None] * color
        self.over(layer)

    def glow(self, cx, cy, r, color, sx=1.0, sy=1.0, alpha=1.0):
        """ctx radial gradient color -> color@0 over radius r (scaled by sx, sy)"""
        xs, ys = self._grid()
        d = np.sqrt(((xs - cx) / (r * sx)) ** 2 + ((ys - cy) / (r * sy)) ** 2)
        cover = np.clip(1 - d, 0, 1) * alpha
        self.fill(cover, color)

    def _mask(self, draw_fn) -> np.ndarray:
        img = Image.new('L', (self.w * SS, self.h * SS), 0)
        draw_fn(ImageDraw.Draw(img), lambda x, y: ((x - self.ox) * SS, (y - self.oy) * SS))
        img = img.resize((self.w, self.h), Image.Resampling.BOX)
        return np.asarray(img, np.float32) / 255

    def oval(self, cx, cy, rx, ry, color, alpha=1.0):
        m = self._mask(lambda d, p: d.ellipse([*p(cx - rx, cy - ry), *p(cx + rx, cy + ry)], fill=255))
        self.fill(m * alpha, color)

    def poly(self, pts, color, alpha=1.0):
        m = self._mask(lambda d, p: d.polygon([p(x, y) for x, y in pts], fill=255))
        if isinstance(color, np.ndarray):
            self.fill(m * alpha, color)
        else:
            self.fill(m * alpha, color)

    def vwash(self, y0, y1, *colors) -> np.ndarray:
        """per-pixel premultiplied colours of a vertical linear gradient"""
        _, ys = self._grid()
        t = np.clip((ys - y0) / (y1 - y0), 0, 1)
        stops = [rgba(c) for c in colors]
        n = len(stops) - 1
        out = np.zeros((self.h, self.w, 4), np.float32)
        seg = np.minimum((t * n).astype(int), n - 1)
        f = t * n - seg
        for i in range(n):
            a, b = np.array(stops[i]), np.array(stops[i + 1])
            sel = seg == i
            mix = a + (b - a) * f[..., None]
            out[sel] = mix[sel]
        out[..., :3] *= out[..., 3:4]
        return out

    def image(self, img: Image.Image, x, y, w, h, alpha=1.0):
        """draw an rgba image into the box (scene coords)"""
        x0, y0 = x - self.ox, y - self.oy
        tw, th = max(1, round(w)), max(1, round(h))
        res = img.resize((tw, th), Image.Resampling.LANCZOS)
        layer = Image.new('RGBA', (self.w, self.h), (0, 0, 0, 0))
        px, py = round(x0), round(y0)
        # alpha_composite takes no negative offset: crop what hangs off the top/left
        res = res.crop((max(0, -px), max(0, -py), res.width, res.height))
        layer.alpha_composite(res, (max(0, px), max(0, py)))
        a = np.asarray(layer, np.float32) / 255
        a[..., :3] *= a[..., 3:4]
        self.over(a, alpha)

    def pil(self) -> Image.Image:
        px = self.px.copy()
        a = px[..., 3:4]
        px[..., :3] = np.where(a > 1e-6, px[..., :3] / np.maximum(a, 1e-6), 0)
        return Image.fromarray(np.clip(px * 255 + 0.5, 0, 255).astype(np.uint8), 'RGBA')


def save(img: Image.Image, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, compress_level=6)


def both_scales(img: Image.Image, root: Path, rel: str) -> dict:
    """write fhd and hd copies, return the size the roku draws it at"""
    save(img, root / 'fhd' / rel)
    hd = img.resize((max(1, round(img.width * HD)), max(1, round(img.height * HD))), Image.Resampling.LANCZOS)
    save(hd, root / 'hd' / rel)
    return {'w': img.width, 'h': img.height}


def mirror(img: Image.Image) -> Image.Image:
    return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)


# ── the server pack ───────────────────────────────────────────────────


def pack_tiles(bake: Path, out: Path) -> list[dict]:
    meta = json.loads((bake / 'raw' / 'bake.json').read_text())
    tiles = []
    for m in meta['made']:
        img = Image.open(bake / 'raw' / m['file']).convert('RGBA')
        box = img.getchannel('A').point(lambda a: 255 if a > 2 else 0).getbbox()
        if not box:
            continue  # nothing on this layer here (water away from the bays)
        x0, y0, x1, y1 = box
        crop = img.crop(box)
        rel = f"tiles/{m['file']}"
        both_scales(crop, out, rel)
        tiles.append({'i': m['tile'], 'layer': m['layer'], 'variant': m['variant'], 'file': rel, 'x': x0, 'y': y0, 'w': x1 - x0, 'h': y1 - y0})
    return tiles


def cut(sheet: Image.Image, rect) -> Image.Image:
    sx, sy, sw, sh = rect
    return sheet.crop((sx, sy, sx + sw, sy + sh))


def sprite(img: Image.Image, width: float, out: Path, rel: str) -> dict:
    """the cutout at the width the web draws it (cutout(): height follows)"""
    h = width * img.height / img.width
    res = img.resize((max(1, round(width)), max(1, round(h))), Image.Resampling.LANCZOS)
    return both_scales(res, out, rel)


def pack_vehicle(sheet: Image.Image, rect, width: float, dir_: int, out: Path, rel: str) -> dict:
    """journey.ts traffic(): the car with its shadow, its pool of light on the
    road, its head- and tail-lights, baked as one sprite. the web draws it in
    a frame mirrored by -dir; the anchor is the car's ground point."""
    sx, sy, sw, sh = rect
    height = width * sh / sw
    # the car's local frame: x from -1.3w to 0.7w, y from -height-30 to +12
    left, right = -1.32 * width, 0.72 * width
    top, bottom = -height - 32, 12
    c = Canvas(math.ceil(right - left), math.ceil(bottom - top), left, top)
    c.oval(0, -2, width * 0.5, 6, '#09061699')
    c.glow(-width * 0.68, 0, width * 0.61, '#ffdc9649', 1, 0.075)
    c.image(cut(sheet, rect), -width / 2, -height, width, height)
    c.glow(-width * 0.46, -19, 40, '#ffeab899')
    c.oval(-width * 0.46, -19, 3, 3, '#fff5d3')
    c.glow(width * 0.46, -20, 21, '#ff414691')
    img = c.pil()
    ax = -left
    if -dir_ < 0:  # c.scale(-dir, 1) mirrors the dir > 0 lane
        img = mirror(img)
        ax = img.width - ax
    size = both_scales(img, out, rel)
    size.update({'ax': round(ax, 1), 'ay': round(-top, 1)})
    return size


def lit_part(img: Image.Image, key: str, out: Path) -> dict:
    """the part of a light mask with any light in it, as its own file and where
    it sits in the whole mask (0..1). a mask covers its whole tile and is nearly
    all empty: five a tile, drawn screen high, were most of what a roku drew
    (15 frames a second at the coast, 30 without them). snapped to 3 px so the
    2/3 copy lands on whole pixels, with an empty edge left round the light"""
    box = img.getchannel('A').point(lambda a: 255 if a > 2 else 0).getbbox()
    if not box:
        return {'w': 0, 'h': 0}
    x0, y0 = (max(0, (v - 3) // 3 * 3) for v in box[:2])
    x1, y1 = (min(edge, -(-(v + 3) // 3) * 3) for v, edge in zip(box[2:], img.size, strict=True))
    rel = f'sprites/lit/{key}.png'
    both_scales(img.crop((x0, y0, x1, y1)), out, rel)
    return {'file': rel, 'x': round(x0 / img.width, 5), 'y': round(y0 / img.height, 5),
            'w': round((x1 - x0) / img.width, 5), 'h': round((y1 - y0) / img.height, 5)}


def pack_actors(bake: Path, out: Path, actors: dict) -> dict:
    sprites = {}
    for key, origin in actors.items():
        img = Image.open(bake / 'raw' / f'{key}.png').convert('RGBA')
        if key.startswith('emit-'):
            # The transparent extent encodes the parent's coordinate system.
            rel = f'sprites/{key}.png'
            sprites[key] = {'file': rel, **both_scales(img, out, rel)}
            if not key.startswith('emit-motion-'):
                sprites[key]['lit'] = lit_part(img, key, out)
            continue
        box = img.getchannel('A').getbbox()
        if not box and ('rooms-' in key or key.startswith('shops-')):
            box = (0, 0, 2, 2)
        if not box:
            raise ValueError(f'empty city sprite: {key}')
        rel = f'sprites/{key}.png'
        sprites[key] = {'file': rel, **both_scales(img.crop(box), out, rel),
                        'ax': origin['ax'] - box[0], 'ay': origin['ay'] - box[1]}
    return sprites


def pack_sprites(checkout: Path, out: Path) -> dict:
    art = checkout / 'webui' / 'static' / 'screensaver'
    plan = json.loads((art / 'journey.json').read_text())
    sheets: dict[str, Image.Image] = {}

    def sheet(name):
        if name not in sheets:
            sheets[name] = Image.open(art / f'{name}.png').convert('RGBA')
        return sheets[name]

    s: dict = {}
    # traffic: every vehicle the deal can hand each lane
    lanes = plan['lanes']
    for li, lane in enumerate(lanes):
        d = 1 if lane['speed'] > 0 else -1
        for name in ('fleet', 'commuters', 'workday', 'visitors'):
            if name == 'visitors' and d < 0:
                continue  # visitors only pass in the dir > 0 lane
            for idx, rect in enumerate(plan[name]):
                width = lane['width'] * plan['sizes'][name][idx]
                rel = f'sprites/car-{li}-{name}-{idx}.png'
                s[f'car-{li}-{name}-{idx}'] = {'file': rel, **pack_vehicle(sheet(name), rect, width, d, out, rel)}
    # sky traffic (skyPass ids 0..3: jet, satellite, blimp, dragon), journey.ts skyTraffic()
    for i, rect in enumerate(plan['skyTraffic']):
        width = [118, 49, 184, 132][i]
        img = cut(sheet('parks'), rect if i != 3 else [1244, 752, 518, 110])
        rel = f'sprites/sky-{i}.png'
        s[f'sky-{i}'] = {'file': rel, **sprite(img, width, out, rel)}
    # the banner pass (city-life banner()): flying car, balloon, biplane
    for key, rect, width in (('cameo-car', plan['cameos'][1], 136), ('cameo-balloon', plan['cameos'][3], 78), ('biplane', plan['county'][5], 150)):
        sheet_name = 'county' if key == 'biplane' else 'cameos'
        rel = f'sprites/{key}.png'
        s[key] = {'file': rel, **sprite(cut(sheet(sheet_name), rect), width, out, rel)}
    # the ufo and the herd (city-life herd())
    rel = 'sprites/ufo.png'
    s['ufo'] = {'file': rel, **sprite(cut(sheet('county'), plan['county'][4]), 191, out, rel)}
    for idx in range(6):
        rect = plan['herd'][idx] if idx < 3 else plan['county'][idx - 3]
        img = cut(sheet('herd' if idx < 3 else 'county'), rect)
        size = [87, 81, 59, 89, 63, 84][idx]
        for flip in (False, True):
            rel = f'sprites/cow-{idx}{"-m" if flip else ""}.png'
            s[f'cow-{idx}{"-m" if flip else ""}'] = {'file': rel, **sprite(mirror(img) if flip else img, size, out, rel)}
    # street finds (streetFind()): curios then keepsakes from index 3
    n_curios = len(plan['curios'])
    for k in range(len(plan['find']['city'])):
        if k >= n_curios + len(plan['keepsakes']) - 3:
            break  # additional illustrated finds come from pack_actors
        width = plan['curioSizes'][k]
        img = cut(sheet('curios'), plan['curios'][k]) if k < n_curios else cut(sheet('keepsakes'), plan['keepsakes'][k - n_curios + 3])
        rel = f'sprites/find-{k}.png'
        s[f'find-{k}'] = {'file': rel, **sprite(img, width, out, rel)}
    # the express (railway()): engine and coach
    rail = plan['railway']
    for key, rect, width in (('engine', rail['engine'], 356), ('coach', rail['coach'], 380)):
        rel = f'sprites/{key}.png'
        s[key] = {'file': rel, **sprite(cut(sheet('railway'), rect), width, out, rel)}
    # the castle hill: castle at 0.8 over its foothill at 0.91, one sprite.
    # both centre on `hill`; the castle's base sits 170 above the foothill's
    castle = cut(sheet('railway'), rail['castle'])
    foot = cut(sheet('parks'), plan['parks'][1])
    cw, ch = 1390, 1390 * castle.height / castle.width
    fw, fh = 1780, 1780 * foot.height / foot.width
    track = rail['track']
    top = min(track - 155 - ch, track + 15 - fh)
    c = Canvas(math.ceil(fw), math.ceil(track + 15 - top), -fw / 2, top)
    c.image(castle, -cw / 2, track - 155 - ch, cw, ch, alpha=0.8)
    c.image(foot, -fw / 2, track + 15 - fh, fw, fh, alpha=0.91)
    rel = 'sprites/castle.png'
    s['castle'] = {'file': rel, 'top': round(top, 1), **both_scales(c.pil(), out, rel)}
    # the cove cabin (stamp: left = cabin - 192, bottom = track + 6, width 1030)
    rel = 'sprites/cove.png'
    s['cove'] = {'file': rel, **sprite(Image.open(art / 'cove.png').convert('RGBA'), 1030, out, rel)}
    rel = 'sprites/winter-cove.png'
    s['winter-cove'] = {'file': rel, **sprite(sheet('fest-cove'), 1030, out, rel)}
    # the lighthouse (stamp light: left a - 134, bottom 712, width 324), the
    # liner (harbor: left a - 398, bottom 738, width 796), the sea serpent
    for key, width in (('light', 324), ('harbor', 796), ('serpent', 166)):
        rel = f'sprites/{key}.png'
        s[key] = {'file': rel, **sprite(Image.open(art / f'{key}.png').convert('RGBA'), width, out, rel)}
    # Keep the winter paintings on the same moving planes as their summer
    # counterparts. Bake the apron behind the train into the castle sprite.
    frames = json.loads((art / 'festive.json').read_text())['frames']
    for key, width in (('engine', 356), ('coach', 380), ('light', 215), ('harbor', 796)):
        atlas = 'coast' if key in ('light', 'harbor') else 'winter'
        img = cut(sheet(f'fest-{atlas}'), frames[atlas][key])
        rel = f'sprites/winter-{key}.png'
        s[f'winter-{key}'] = {'file': rel, **sprite(img, width, out, rel)}
    castle = cut(sheet('fest-winter'), frames['winter']['castle'])
    forest = cut(sheet('fest-coast'), frames['coast']['forest'])
    ch = cw * castle.height / castle.width
    top = track - 155 - ch
    c = Canvas(1780, math.ceil(track + 34 - top), -890, top)
    c.image(castle, -cw / 2, top, cw, ch)
    c.image(foot, -890, track + 15 - fh, 1780, fh)
    height = 1520 * forest.height / forest.width
    c.image(forest, -760, track + 34 - height, 1520, height)
    rel = 'sprites/winter-castle.png'
    s['winter-castle'] = {'file': rel, 'top': round(top, 1), **both_scales(c.pil(), out, rel)}

    # Roku can slide the two alternating rows independently without doing
    # any pixel work on its render thread.
    for hull in ('harbor', 'winter-harbor'):
        with Image.open(out / 'fhd' / s[hull]['file']) as source:
            rows = np.array(source.convert('RGBA'))[:-73:-1].copy()
        for band in range(2):
            pixels = rows.copy()
            for y, row in enumerate(pixels):
                fade = 0.45 * (1 - y / len(rows)) if (y // 3) % 2 == band else 0
                row[:, 3] = row[:, 3] * fade
            rel = f'sprites/wake-{hull}-{band}.png'
            s[f'wake-{hull}-{band}'] = {'file': rel, **both_scales(Image.fromarray(pixels), out, rel)}
    # far planes: towers (parallax 0.56) and the ridge (both directions)
    towers = Image.open(art / 'towers.png').convert('RGBA')
    rel = 'sprites/towers.png'
    s['towers'] = {'file': rel, **sprite(towers, 1240, out, rel)}  # drawn up to 2470: the far plane is soft anyway
    ridge = Image.open(art / 'ridge.png').convert('RGBA')
    ridge = ridge.crop((32, 0, ridge.width - 32, ridge.height))
    for key, img in (('ridge', ridge), ('ridge-m', mirror(ridge))):
        rel = f'sprites/{key}.png'
        s[key] = {'file': rel, **sprite(img, 1170, out, rel)}  # drawn at 1860 / 2340
    cirrus = Image.open(art / 'cirrus.png').convert('RGBA')
    for key, img in (('cirrus', cirrus), ('cirrus-m', mirror(cirrus))):
        rel = f'sprites/{key}.png'
        s[key] = {'file': rel, **sprite(img, 680, out, rel)}
    return s


def noise(i: float) -> float:
    """city-life noise(), in doubles like the web (a roku's floats are single:
    its own sin() would roll different animals than the bake did)"""
    return (math.sin(i * 91.172) * 9283) % 1


def ramp_events(plan: dict, seed: int) -> dict:
    """what the bake decided that the roku must match: city-life herd()'s
    saucer visit, one per lap, on the bake's own lap (0)"""
    spacing, route = plan['block'], plan['route']
    out = {}
    for i, d in enumerate(route):
        if d != 'valley':
            continue
        if noise(i * 43 + seed + 7) >= 0.68:
            continue  # no visit this lap: the cow stays in the bake
        key = 0 * 5 + 3 + 0 + seed  # lap 0, field k = 1, first cow
        idx = key % 6
        out['herd'] = {
            'x': i * spacing + 1440 + 1030,  # u = x + 1440 k + 1030 + 126 n
            'y': round(851 + noise(key + 32) * 39, 2),
            'id': idx,
            'size': [87, 81, 59, 89, 63, 84][idx],
            'flip': key % 2 == 1,
            'district': i,
        }
    return out


def plan_subset(checkout: Path) -> dict:
    art = checkout / 'webui' / 'static' / 'screensaver'
    plan = json.loads((art / 'journey.json').read_text())
    keep = ('route', 'block', 'buffer', 'speed', 'motion', 'lanes', 'railway', 'findPeriod', 'findStart', 'findDuration', 'coastOverlap', 'beaconPeriod', 'curioSizes', 'transitions', 'boatSizes', 'herd', 'lamps')
    sub = {k: plan[k] for k in keep}
    sub['find'] = plan['find']['city']
    sub['sizes'] = plan['sizes']
    sub['herdRects'] = [plan['herd'][i] if i < 3 else plan['county'][i - 3] for i in range(6)]
    return sub


def pad(checkout: Path, out: Path) -> str | None:
    """the city's mood (audio.ts), rendered once: the scene's chords, each
    note two triangle voices detuned -4 and +3 cents, 9 s a chord with
    2.5 s crossfades, through a 900 Hz lowpass, at the web's ceiling
    (0.055 x the scene's volume). one 36 s loop; the score's motifs are
    not in it. a wav, since a roku plays pcm without a decoder"""
    import wave

    art = checkout / 'webui' / 'static' / 'screensaver'
    scenes = json.loads((art / 'manifest.json').read_text())['scenes']
    city = next((sc for sc in scenes if sc.get('id') == 'city'), None)
    if not city or not city.get('audio'):
        return None
    audio = city['audio']
    chords = audio['chords']
    rate, chord_s, fade_s = 22050, 9.0, 2.5
    total = int(rate * chord_s * len(chords))
    t = np.arange(total + int(rate * fade_s)) / rate
    mix = np.zeros_like(t)
    for at, freqs in enumerate(chords):
        start = at * chord_s
        env = np.clip((t - start) / fade_s, 0, 1) * np.clip((start + chord_s + fade_s - t) / fade_s, 0, 1)
        env[t < start] = 0
        tone = np.zeros_like(t)
        for f in freqs:
            for cents in (-4, 3):
                ph = (f * 2 ** (cents / 1200) * t) % 1
                tone += 4 * np.abs(ph - 0.5) - 1  # triangle
        mix += tone * env
    # the last chord's fade-out lands on the loop's start
    tail = mix[total:]
    mix = mix[:total]
    mix[: len(tail)] += tail
    # a two-pole lowpass at 900 hz, q 0.4 (the web's biquad)
    w0 = 2 * math.pi * 900 / rate
    alpha = math.sin(w0) / (2 * 0.4)
    b0, b1, b2 = (1 - math.cos(w0)) / 2, 1 - math.cos(w0), (1 - math.cos(w0)) / 2
    a0, a1, a2 = 1 + alpha, -2 * math.cos(w0), 1 - alpha
    y = np.zeros_like(mix)
    x1 = x2 = y1 = y2 = 0.0
    # run the loop's last second through first, so its start has settled
    lead = mix[-rate:]
    for x in lead.tolist():
        v = (b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2) / a0
        x2, x1, y2, y1 = x1, x, y1, v
    for i, x in enumerate(mix.tolist()):
        v = (b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2) / a0
        x2, x1, y2, y1 = x1, x, y1, v
        y[i] = v
    y *= 0.055 * float(audio.get('volume', 0.5))
    pcm = np.clip(y * 32767, -32768, 32767).astype('<i2')
    rel = 'audio/city-pad.wav'
    (out / 'audio').mkdir(parents=True, exist_ok=True)
    with wave.open(str(out / rel), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())
    return rel


def hashf(i: float) -> float:
    return (math.sin(i * 73.41 + 97) * 19373) % 1


def _roku_pack(checkout: Path):
    """core/screensaver/roku_pack.py by its path: nothing else of the app loads"""
    import importlib.util

    spec = importlib.util.spec_from_file_location('roku_pack', checkout / 'core' / 'screensaver' / 'roku_pack.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def manifest(out: Path, version: str) -> dict:
    files = {}
    for p in sorted(out.rglob('*')):
        if p.is_file() and p.name != 'pack.json':
            rel = p.relative_to(out).as_posix()
            files[rel] = {'sha256': sha256(p), 'size': p.stat().st_size}
    man = {'version': version, 'files': files}
    (out / 'pack.json').write_text(json.dumps(man, separators=(',', ':')))
    return man


def release_assets(out: Path, man: dict, dest: Path, rp) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest / rp.ZIP_ASSET
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_STORED) as zf:  # pngs and wav don't shrink
        for rel in sorted(man['files']) + ['pack.json']:
            zf.write(out / rel, rel)
    release = dict(man, zip={'name': rp.ZIP_ASSET, 'sha256': sha256(zpath), 'size': zpath.stat().st_size})
    (dest / rp.MANIFEST_ASSET).write_text(json.dumps(release, separators=(',', ':')))


def main(argv):
    args = [a for a in argv[1:] if not a.startswith('--')]
    if len(args) < 3:
        print(__doc__)
        return 2
    checkout, bake, out = Path(args[0]), Path(args[1]), Path(args[2])
    release_dir = Path(argv[argv.index('--release') + 1]) if '--release' in argv else None
    if release_dir is not None and str(release_dir) in args:
        args.remove(str(release_dir))
    rp = _roku_pack(checkout)
    version = rp.source_fingerprint(checkout)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    meta = json.loads((bake / 'raw' / 'bake.json').read_text())
    plan = json.loads((checkout / 'webui/static/screensaver/journey.json').read_text())
    pack = {
        # the layout the apps read; they show their update note on another
        'format': rp.PACK_FORMAT,
        'version': version,
        'tile': meta['tile'],
        'tiles': meta['tiles'],
        'seed': meta['seed'],
        'frozen': meta['frozen'],
        'plan': plan_subset(checkout),
        'events': ramp_events(plan, meta['seed']),
        'layers': pack_tiles(bake, out),
        'sprites': {**pack_sprites(checkout, out), **pack_actors(bake, out, meta['actors'])},
        'seasons': meta['seasons'],
        'visitors': meta.get('visitors', {}),
        'motion': meta.get('motion', []),
        'chimneys': meta['chimneys'],
        'audio': pad(checkout, out),
    }
    (out / 'city.json').write_text(json.dumps(pack, separators=(',', ':')))
    man = manifest(out, version)
    if release_dir is not None:
        release_assets(out, man, release_dir, rp)
    total = sum(f['size'] for f in man['files'].values())
    print(f"pack {version}: {len(pack['layers'])} tiles, {len(pack['sprites'])} sprites, {total / 1e6:.1f} MB in {out}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
