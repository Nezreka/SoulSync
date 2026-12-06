"""Phase 5 tests: best-available cover art (Apple/Deezer/Qobuz/Tidal/CAA),
anti-upscale detection (single-image + variant comparison, no minimalist false
positives), squareness/ranking, and <=1400px embed + full-res cover.jpg policy."""
from __future__ import annotations

import io
from unittest.mock import MagicMock, patch

import mutagen
import pytest
from PIL import Image, ImageDraw

from core import tag_writer as TW
from core.metadata import art_lookup, art_quality, art_sources, artwork, cover_art
from core.metadata.common import get_mutagen_symbols, save_audio_file
from tests.tagging._harness import CONTAINERS, PNG_1PX, make_audio

ALL = sorted(CONTAINERS)


def _detailed_cover_bytes(size: int, *, fmt: str = "JPEG", quality: int = 92) -> bytes:
    """Render a realistic high-detail synthetic cover (sharp lines, text-like bars,
    and fine checkerboard pattern) natively at ``size x size``."""
    img = Image.new("RGB", (size, size), (24, 28, 40))
    draw = ImageDraw.Draw(img)
    step = max(4, size // 80)
    for y in range(0, size, step):
        for x in range(0, size, step):
            if ((x // step) + (y // step)) % 2 == 0:
                draw.rectangle([x, y, x + step // 2, y + step // 2], fill=(220, 180, 90))
    # Crisp 1-2px diagonal and horizontal hairlines simulating typography / print grain.
    for i in range(0, size, 17):
        draw.line([(0, i), (size - 1, i)], fill=(250, 250, 250), width=1)
        draw.line([(i, 0), (size - 1, size - 1 - i)], fill=(180, 60, 120), width=1)
    buf = io.BytesIO()
    img.save(buf, format=fmt, quality=quality) if fmt == "JPEG" else img.save(buf, format=fmt)
    return buf.getvalue()


def _upscaled_fake_bytes(small_size: int = 300, big_size: int = 2000) -> tuple[bytes, bytes]:
    """Return ``(upscaled_big_bytes, small_bytes)`` where the big image is a pure
    bicubic upscale of the small image."""
    small_bytes = _detailed_cover_bytes(small_size)
    with Image.open(io.BytesIO(small_bytes)) as small:
        big = small.resize((big_size, big_size), Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        big.save(buf, format="JPEG", quality=92)
        return buf.getvalue(), small_bytes


def _solid_cover_bytes(size: int = 2000, color=(250, 250, 250)) -> bytes:
    img = Image.new("RGB", (size, size), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def test_anti_upscale_detects_fake_and_accepts_real_and_minimalist():
    genuine_2000 = _detailed_cover_bytes(2000)
    fake_2000, small_300 = _upscaled_fake_bytes(300, 2000)
    white_album = _solid_cover_bytes(2000, (252, 252, 252))
    donda_black = _solid_cover_bytes(2000, (5, 5, 5))

    assert art_quality.is_upscaled_fake(genuine_2000) is False
    assert art_quality.is_upscaled_fake(fake_2000) is True
    assert art_quality.is_upscaled_fake(fake_2000, compare_bytes=small_300) is True
    assert art_quality.is_upscaled_fake(genuine_2000, compare_bytes=small_300) is False
    # Minimalist solid covers must never be false-rejected.
    assert art_quality.is_upscaled_fake(white_album) is False
    assert art_quality.is_upscaled_fake(donda_black) is False
    # Small native covers aren't claiming to be high-res.
    assert art_quality.is_upscaled_fake(small_300) is False


def test_pick_best_cover_prefers_genuine_square_over_upscaled_and_banner():
    genuine_1800 = _detailed_cover_bytes(1800)
    fake_3000, _ = _upscaled_fake_bytes(300, 3000)
    banner = Image.new("RGB", (2400, 1000), (40, 80, 160))
    buf = io.BytesIO()
    banner.save(buf, format="JPEG", quality=92)
    banner_bytes = buf.getvalue()

    winner = art_quality.pick_best_cover([
        {"source": "bad_upscale", "url": "u1", "data": fake_3000},
        {"source": "banner", "url": "u2", "data": banner_bytes},
        {"source": "deezer", "url": "u3", "data": genuine_1800},
    ], min_px=1000, reject_upscaled=True)
    assert winner is not None
    assert winner["source"] == "deezer"
    assert winner["assessment"]["is_square"] is True
    assert winner["assessment"]["is_upscaled"] is False

    # Graceful fallback: if every candidate is upscaled, still return one rather than None.
    only_fake = art_quality.pick_best_cover([
        {"source": "only", "url": "u1", "data": fake_3000},
    ], reject_upscaled=True)
    assert only_fake is not None
    assert only_fake["source"] == "only"


def test_prepare_embedded_cover_resizes_oversized_and_preserves_small():
    big_2400 = _detailed_cover_bytes(2400)
    out, mime = cover_art.prepare_embedded_cover(big_2400, "image/jpeg", max_px=1400)
    assert mime == "image/jpeg"
    assert cover_art.image_size(out) == (1400, 1400)

    # max_px=0 disables resizing.
    unresized, _ = cover_art.prepare_embedded_cover(big_2400, "image/jpeg", max_px=0)
    assert unresized == big_2400

    # Images already <= max_px pass through byte-for-byte unchanged (preserves PNG_1PX goldens).
    small_out, small_mime = cover_art.prepare_embedded_cover(PNG_1PX, "image/png", max_px=1400)
    assert small_out == PNG_1PX
    assert small_mime == "image/png"

    # Oversized RGBA PNG flattens cleanly onto white and becomes <=1400px JPEG.
    rgba = Image.new("RGBA", (2000, 2000), (20, 120, 220, 128))
    buf = io.BytesIO()
    rgba.save(buf, format="PNG")
    flat_out, flat_mime = cover_art.prepare_embedded_cover(buf.getvalue(), "image/png", max_px=1400)
    assert flat_mime == "image/jpeg"
    assert cover_art.image_size(flat_out) == (1400, 1400)


@pytest.mark.parametrize("container", ALL)
def test_embed_policy_writes_1400_to_file_and_full_res_to_folder_cover(tmp_path, container):
    big_2200 = _detailed_cover_bytes(2200)
    path = make_audio(tmp_path, container)

    # Embed via tag_writer (respects <=1400px policy).
    res = TW.write_tag_fields(str(path), {"title": "Cover Policy"}, cover_data=(big_2200, "image/jpeg"))
    assert res["success"], res

    # Extract embedded picture and confirm it was resized to <=1400px JPEG.
    from core.metadata.art_apply import extract_embedded_art
    embedded_bytes = extract_embedded_art(str(path))
    if container in ("mp3", "flac", "m4a", "aiff"):
        assert embedded_bytes is not None
        assert cover_art.image_size(embedded_bytes) == (1400, 1400)
        assert cover_art.sniff_image_mime(embedded_bytes) == "image/jpeg"
    else:
        # Ogg/Opus stores base64 FLAC Picture in metadata_block_picture.
        import base64
        audio = mutagen.File(str(path))
        pic = get_mutagen_symbols().Picture(base64.b64decode(audio["metadata_block_picture"][0]))
        assert (pic.width, pic.height) == (1400, 1400)

    # Folder cover.jpg written atomically keeps the FULL 2200x2200 resolution.
    cover_path = cover_art.write_cover_sidecar_atomic(str(tmp_path), big_2200)
    with open(cover_path, "rb") as fh:
        sidecar_bytes = fh.read()
    assert sidecar_bytes == big_2200
    assert cover_art.image_size(sidecar_bytes) == (2200, 2200)


def test_qobuz_and_tidal_sources_and_url_upgrades():
    assert "qobuz" in art_sources.ART_CAPABLE_SOURCES
    assert "tidal" in art_sources.ART_CAPABLE_SOURCES
    assert art_sources.effective_art_order(["itunes", "deezer", "qobuz", "tidal", "caa"]) == [
        "itunes", "deezer", "qobuz", "tidal", "caa"
    ]

    assert artwork._upgrade_art_url("https://static.qobuz.com/images/covers/ab/cd/12345_600.jpg").endswith("_org.jpg")
    assert artwork._upgrade_art_url("https://static.qobuz.com/images/covers/ab/cd/12345_230.jpg").endswith("_org.jpg")
    assert artwork._upgrade_art_url("https://resources.tidal.com/images/aa/bb/cc/640x640.jpg").endswith("/origin.jpg")
    assert artwork._upgrade_art_url("https://is1-ssl.mzstatic.com/image/thumb/x/600x600bb.jpg").endswith("/3000x3000bb.jpg")

    fake_qobuz = MagicMock()
    fake_qobuz.search_albums.return_value = [
        {"title": "Wrong Album", "artist": {"name": "Other"}, "image": {"large": "https://static.qobuz.com/x_600.jpg"}},
        {"title": "Discovery", "artist": {"name": "Daft Punk"}, "image": {"large": "https://static.qobuz.com/ok_600.jpg"}},
    ]
    with patch.object(art_lookup, "_qobuz_art_client", return_value=fake_qobuz):
        assert art_lookup._qobuz_art("Daft Punk", "Discovery", {}) == "https://static.qobuz.com/ok_org.jpg"

    fake_tidal = MagicMock()
    fake_tidal.search_albums.return_value = [
        {"title": "Discovery", "artist": "Daft Punk", "cover": "1111-2222-3333"},
    ]
    with patch.object(art_lookup, "_tidal_art_client", return_value=fake_tidal):
        assert art_lookup._tidal_art("Daft Punk", "Discovery", {}) == (
            "https://resources.tidal.com/images/1111/2222/3333/origin.jpg"
        )


def test_min_size_validator_rejects_upscaled_fake_so_next_source_wins():
    fake_2000, _ = _upscaled_fake_bytes(300, 2000)
    genuine_1600 = _detailed_cover_bytes(1600)

    by_url = {
        "https://fake.example/cover.jpg": (fake_2000, "image/jpeg"),
        "https://real.example/cover.jpg": (genuine_1600, "image/jpeg"),
    }
    validate, cache = artwork._min_size_art_validator(
        1000, fetch_fn=lambda u: by_url[u], reject_upscaled=True
    )
    url, src = art_sources.resolve_cover_art(
        ["itunes", "deezer"],
        lambda s: "https://fake.example/cover.jpg" if s == "itunes" else "https://real.example/cover.jpg",
        validate=validate,
    )
    assert src == "deezer"
    assert url == "https://real.example/cover.jpg"
    assert cache[url][0] == genuine_1600
