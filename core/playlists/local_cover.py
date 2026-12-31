"""A playlist cover made here, from the playlist's own album art.

No service, no key, no watermark, and it works offline: the four albums the
playlist leans on most, from the library's artwork cache, as a 2x2 grid (one
album fills the square when there are fewer), washed in a colour taken from
the art so the name reads. A playlist with no album art in the library gets
a gradient picked from its name. The name itself is drawn by the same
``add_name`` the other covers use, so every cover keeps one house style.
That is the collage, the default; the looks that set the name as part of the
picture are in ``cover_designs``.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections import Counter
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("playlists.local_cover")

SIDE = 1000
# hand-picked pairs, dark enough under white type
_GRADIENTS = [
    ((38, 26, 74), (12, 10, 28)), ((10, 54, 72), (6, 16, 28)), ((78, 24, 42), (22, 8, 16)),
    ((20, 66, 46), (6, 22, 16)), ((74, 48, 14), (24, 14, 6)), ((34, 38, 86), (10, 12, 30)),
]


def _library_album_ids(db: Any, playlist: Dict[str, Any], limit: int = 4) -> List[int]:
    """the albums this playlist's library tracks come from, most used first"""
    from core.playlists.cover_art import _active_server_source, _chunks
    lib_ids: List[str] = []
    for row in db.get_mirrored_playlist_tracks(playlist["id"]):
        extra = row.get("extra_data")
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except (ValueError, TypeError):
                extra = None
        extra = extra if isinstance(extra, dict) else {}
        lib_id = str(extra.get("library_track_id") or "").strip()
        if lib_id:
            lib_ids.append(lib_id)
    counts: Counter = Counter()
    if not lib_ids:
        return []
    server = _active_server_source()
    with db._get_connection() as conn:
        for chunk in _chunks(lib_ids):
            marks = ",".join("?" * len(chunk))
            # the media server's own ids answer first, then catalogue ids
            # (the same rule collect_vibe follows)
            server_sql = " AND m.server_source = ?" if server else ""
            mapped = conn.execute(
                "SELECT m.server_id, m.entity_id FROM lib2_media_server_mappings m "
                f"WHERE m.entity_type = 'track' AND m.server_id IN ({marks}){server_sql}",
                [*chunk, *([server] if server else [])]).fetchall()
            by_server = {str(r[0]) for r in mapped}
            track_ids = [int(r[1]) for r in mapped]
            track_ids += [int(v) for v in chunk if str(v).isdigit() and str(v) not in by_server]
            if not track_ids:
                continue
            tmarks = ",".join("?" * len(track_ids))
            for (album_id,) in conn.execute(f"SELECT album_id FROM lib2_tracks WHERE id IN ({tmarks})",
                                            track_ids).fetchall():
                if album_id:
                    counts[int(album_id)] += 1
    return [a for a, _n in counts.most_common(limit * 3)]


def _art(db: Any, album_ids: List[int], limit: int = 4) -> List[bytes]:
    from core.library2.artwork import artwork_file
    out: List[bytes] = []
    for a in album_ids:
        try:
            path = artwork_file(db, "album", a)
            if path.is_file():
                out.append(path.read_bytes())
        except OSError:
            continue
        if len(out) >= limit:
            break
    return out


def _gradient(name: str):
    from PIL import Image
    top, bottom = _GRADIENTS[int(hashlib.sha1((name or "").encode("utf-8")).hexdigest(), 16) % len(_GRADIENTS)]
    strip = Image.new("RGB", (1, SIDE))
    px = strip.load()
    for y in range(SIDE):
        t = y / (SIDE - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return strip.resize((SIDE, SIDE))


def _tint(img) -> tuple:
    """a deep version of the art's own colour, for the wash"""
    small = img.convert("RGB").resize((24, 24))
    pixels = list(small.getdata())
    # skip near-black and near-white: they say nothing about the colour
    vivid = [p for p in pixels if 40 < sum(p) / 3 < 220] or pixels
    r, g, b = (sum(c[i] for c in vivid) // len(vivid) for i in range(3))
    return (r // 3, g // 3, b // 3)


def _pictures(db: Any, playlist: Dict[str, Any]) -> list:
    """the albums' covers, most used first"""
    from PIL import Image
    imgs = []
    for b in _art(db, _library_album_ids(db, playlist)):
        try:
            im = Image.open(io.BytesIO(b))
            im.load()
            imgs.append(im.convert("RGB"))
        except Exception:  # noqa: BLE001 - a broken file just drops out
            continue
    return imgs


def render(db: Any, playlist: Dict[str, Any], design: str = "collage", turn: int = 0) -> bytes:
    """the cover without its name (cover_art draws it). ``turn``: try another,
    led by the next album"""
    from PIL import Image, ImageDraw, ImageOps

    from core.playlists import cover_designs
    imgs = _pictures(db, playlist)
    if cover_designs.known(design) != "collage":
        out = io.BytesIO()
        cover_designs.background(design, imgs, playlist.get("name") or "", turn).save(out, format="PNG")
        return out.getvalue()
    if imgs:
        turn %= len(imgs)
        imgs = imgs[turn:] + imgs[:turn]
    if len(imgs) >= 4:
        canvas = Image.new("RGB", (SIDE, SIDE))
        half = SIDE // 2
        for i, im in enumerate(imgs[:4]):
            canvas.paste(ImageOps.fit(im, (half, half), method=3), ((i % 2) * half, (i // 2) * half))
        tint = _tint(imgs[0])
    elif imgs:
        canvas = ImageOps.fit(imgs[0], (SIDE, SIDE), method=3)
        tint = _tint(imgs[0])
    else:
        canvas = _gradient(playlist.get("name") or "")
        tint = None
    if tint is not None:
        # the art's colour washed from the bottom up, so the name reads
        wash = Image.new("RGBA", (SIDE, SIDE), (0, 0, 0, 0))
        draw = ImageDraw.Draw(wash)
        start = int(SIDE * 0.45)
        for y in range(start, SIDE):
            a = int(220 * ((y - start) / (SIDE - start)) ** 1.4)
            draw.line([(0, y), (SIDE, y)], fill=(*tint, a))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), wash).convert("RGB")
    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=90)
    return out.getvalue()
