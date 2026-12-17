"""YouTube download worker — the fulfillment lane for wished YouTube videos.

Model B (Boulder): YouTube grabs flow through the SAME ``video_downloads`` queue +
history as movies/TV, so the Downloads page, live progress, and History modal all work
for YouTube for free. But the mechanism is different — there's no slskd transfer to poll;
yt-dlp fetches the stream directly. So this worker owns a YouTube download end to end:

    pick stream (quality profile → yt-dlp format) → download into the library, organised
    as a Plex "TV by date" show (channel/Season YEAR/channel - DATE - title) → mark the
    row completed + archive it to history → remove the video from the wishlist.

The slskd ``download_monitor`` simply SKIPS ``source='youtube'`` rows (they have no
transfer to match), so this lane never disturbs the movie/TV pipeline.

The orchestration (``process_youtube_download``) is PURE — the actual yt-dlp run and all
DB writes are injected seams — so the lifecycle (dest planning, completion → archive +
unwish, failure → archive, no unwish) is unit-tested without a network or a DB. Production
(``run_youtube_download``) lazily binds the real calls and runs it on a worker thread.

Isolated: imports only sibling ``core.video`` modules; nothing from the music side.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import threading
import time
from typing import Any, Callable, Dict, Optional

from core.video import organization, youtube_quality
from core.video.youtube_quality import format_selection

from utils.logging_config import get_logger

logger = get_logger("video.youtube_download")   # NOT bare getLogger — that never reaches app.log

try:
    import yt_dlp
except Exception:   # noqa: BLE001 - optional at import; absence handled at call time
    yt_dlp = None


def youtube_fields_from_download(dl: Dict[str, Any]) -> Dict[str, Any]:
    """Organising fields for a YouTube download row. The channel/video-title/date that
    ``render_path('youtube', …)`` needs ride in ``search_ctx`` (a generic JSON column);
    fall back to the row's own columns when absent."""
    ctx = dl.get("search_ctx")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except (ValueError, TypeError):
            ctx = {}
    if not isinstance(ctx, dict):
        ctx = {}
    return {
        "channel": ctx.get("channel") or dl.get("title"),
        "title": ctx.get("video_title") or dl.get("title"),
        "published_at": ctx.get("published_at") or dl.get("year"),
        "youtube_id": dl.get("media_id"),
        # for the CHANNEL-level sidecars (poster/fanart/tvshow.nfo): the row's
        # poster_url is the channel avatar on youtube rows, channel_id keys the
        # remembered channel meta (banner/description)
        "channel_id": ctx.get("channel_id"),
        "poster_url": dl.get("poster_url"),
    }


def quality_override_from_download(dl: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A per-channel quality override stashed in the row's ``search_ctx`` at enqueue time,
    or None (use the global YouTube quality profile)."""
    ctx = dl.get("search_ctx")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except (ValueError, TypeError):
            ctx = {}
    ctx = ctx if isinstance(ctx, dict) else {}
    q = ctx.get("quality")
    return q if isinstance(q, dict) else None


def plan_destination(dl: Dict[str, Any], settings: Dict[str, Any], container: str) -> Dict[str, str]:
    """Where this video lands in the library: ``{dir, filename, path}`` under the youtube
    root (``target_dir``), organised by the youtube template. Pure."""
    ext = "." + str(container or "mp4").lstrip(".")
    return organization.render_path("youtube", dl.get("target_dir"),
                                    youtube_fields_from_download(dl), settings, ext)


def media_embed_opts(settings: Optional[Dict[str, Any]]) -> dict:
    """Extra yt-dlp options from the organization settings — SponsorBlock chapter
    marking/removal and embedded subtitles (ytdl-sub parity). Pure; {} = nothing on."""
    settings = settings or {}
    out: Dict[str, Any] = {}
    pps = []
    sb = str(settings.get("youtube_sponsorblock") or "off").lower()
    if sb in ("mark", "remove"):
        pps.append({"key": "SponsorBlock",
                    "categories": ["sponsor", "selfpromo", "interaction", "intro", "outro"]})
        if sb == "remove":
            # cut the hard-sell segments; intros/outros stay (chapters only)
            pps.append({"key": "ModifyChapters",
                        "remove_sponsor_segments": ["sponsor", "selfpromo", "interaction"]})
        else:
            pps.append({"key": "ModifyChapters",
                        "sponsorblock_chapter_title": "[SponsorBlock] %(category_names)l"})
    if settings.get("youtube_embed_subs"):
        langs = [x.strip() for x in str(settings.get("subtitle_langs") or "en").split(",")
                 if x.strip()]
        out.update({"writesubtitles": True, "subtitleslangs": langs or ["en"]})
        pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})
    if pps:
        out["postprocessors"] = pps
    return out


def ydl_download_opts(profile: Any, dest_dir: str, dest_stem: str,
                      *, progress_hook: Optional[Callable] = None, postprocess_hook: Optional[Callable] = None,
                      cookie_opts: Optional[dict] = None, extra_opts: Optional[dict] = None) -> dict:
    """The yt-dlp options dict for one download: format selection from the quality profile,
    a fixed output path (dir + stem + yt-dlp's own ext), polite defaults. Pure."""
    sel = format_selection(profile)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 3,
        "format": sel["format"],
        "format_sort": sel["format_sort"],
        "merge_output_format": sel["merge_output_format"],
        "paths": {"home": str(dest_dir or "")},
        "outtmpl": dest_stem + ".%(ext)s",
        # sidecars: the episode thumbnail (→ '<name>-thumb.jpg' on import) + the metadata
        # json we mine for the .nfo (description / duration). ffmpeg (already needed to merge)
        # normalises the thumbnail to jpg.
        "writethumbnail": True,
        "writeinfojson": True,
        # FFmpegMetadata embeds title/upload date/description into the container —
        # Plex's Local Media Assets shows the EMBEDDED title on episodes (the
        # filename-derived title only works on the Personal Media agent), and
        # Jellyfin/Kodi read it too. ffmpeg is already required for the merge.
        "postprocessors": [{"key": "FFmpegMetadata"},
                           {"key": "FFmpegThumbnailsConvertor", "format": "jpg"}],
    }
    if extra_opts:
        extra = dict(extra_opts)
        pps = extra.pop("postprocessors", [])
        # Chapter surgery (SponsorBlock/ModifyChapters) must run BEFORE the
        # metadata embed; subtitle embedding after. Same ordering yt-dlp's own
        # --sponsorblock-remove flag produces.
        chapter = [p for p in pps if p.get("key") in ("SponsorBlock", "ModifyChapters")]
        after = [p for p in pps if p.get("key") not in ("SponsorBlock", "ModifyChapters")]
        opts["postprocessors"] = chapter + opts["postprocessors"] + after
        opts.update(extra)
    if cookie_opts:
        opts.update(cookie_opts)
    if progress_hook:
        opts["progress_hooks"] = [progress_hook]
    if postprocess_hook:
        opts["postprocessor_hooks"] = [postprocess_hook]   # fires while ffmpeg merges/converts
    return opts


def _stem_and_container(dest: Dict[str, str], container: str) -> tuple:
    """(filename stem, final ext) — strip the ext render_path put on the filename so
    yt-dlp can own the extension during the merge."""
    fn = dest.get("filename") or "download"
    cont = str(container or "mp4").lstrip(".")
    stem = fn[:-(len(cont) + 1)] if fn.lower().endswith("." + cont.lower()) else os.path.splitext(fn)[0]
    return stem or "download", cont


def download_one(video_id: Any, dest_dir: str, dest_stem: str, profile: Any, container: str,
                 *, ydl_factory=None, progress_hook=None, postprocess_hook=None, cookie_opts=None,
                 extra_opts=None) -> Dict[str, Any]:
    """Run yt-dlp for ONE video into ``dest_dir/dest_stem.ext``. Returns
    ``{ok, dest_path|None, error|None, title|None, published_at|None}`` — the
    extractor's own title/date ride along because they're AUTHORITATIVE (an
    enqueue-time context can lose the title; the extractor never does). The
    yt-dlp class is injectable for tests."""
    vid = str(video_id or "").strip()
    if not vid:
        return {"ok": False, "dest_path": None, "error": "No video id"}
    factory = ydl_factory or (yt_dlp.YoutubeDL if yt_dlp else None)
    if factory is None:
        return {"ok": False, "dest_path": None, "error": "yt-dlp unavailable"}
    opts = ydl_download_opts(profile, dest_dir, dest_stem, progress_hook=progress_hook,
                             postprocess_hook=postprocess_hook, cookie_opts=cookie_opts,
                             extra_opts=extra_opts)
    url = vid if vid.startswith("http") else "https://www.youtube.com/watch?v=" + vid
    info = {}
    try:
        with factory(opts) as ydl:
            info = ydl.extract_info(url, download=True) or {}
    except Exception as e:   # noqa: BLE001 - any yt-dlp failure → a failed download, not a crash
        logger.info("youtube download failed for %s: %s", vid, e)
        return {"ok": False, "dest_path": None, "error": str(e)}
    dest_path = os.path.join(str(dest_dir or ""), dest_stem + "." + str(container or "mp4").lstrip("."))
    up = str(info.get("upload_date") or "")          # yt-dlp: YYYYMMDD
    published = f"{up[0:4]}-{up[4:6]}-{up[6:8]}" if len(up) == 8 and up.isdigit() else None
    return {"ok": True, "dest_path": dest_path, "error": None,
            "title": info.get("title"), "published_at": published,
            "duration": info.get("duration")}


def authoritative_download_fields(dl: Dict[str, Any], res: Dict[str, Any]) -> Dict[str, Any]:
    """Fold yt-dlp's extracted title/date back into the row — the extractor is
    the last word, and a changed row makes the caller RE-PLAN the organised
    path (rename), so the file, sidecars, AND history snapshot all agree.

    Title: filled only when the enqueue-time context lost it (an upstream
    title-parser change can blank every scanned title — files then land as
    '$channel - $date -').

    Date: the extractor's upload_date ALWAYS overrides a differing context
    date. The channel scan estimates dates from YouTube's relative labels
    ('1 month ago' → today − 30.44d), month-level precision at best — and
    that estimate used to mint the canonical episode number (season=year,
    episode=MMDD): five backlog videos all labelled '1 month ago' landed as
    five colliding e0617 files (the GMM incident). Pure."""
    ctx = dl.get("search_ctx")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except (ValueError, TypeError):
            ctx = {}
    ctx = dict(ctx) if isinstance(ctx, dict) else {}

    changed = False
    out_title = None
    title = (res or {}).get("title")
    if title and not str(ctx.get("video_title") or "").strip():
        ctx["video_title"] = title
        out_title = title
        changed = True

    real_date = str((res or {}).get("published_at") or "")[:10]
    if real_date and str(ctx.get("published_at") or "")[:10] != real_date:
        ctx["published_at"] = real_date
        changed = True

    if not changed:
        return dl
    updated = dict(dl, search_ctx=json.dumps(ctx))
    if out_title:
        updated["title"] = out_title
    return updated


_MOVE_CHUNK = 8 * 1024 * 1024   # 8 MiB — smooth progress without syscall spam

# A media server or scanner reading the library share can hold a fresh file for
# a moment (Windows WinError 32 on SMB). That clears in seconds, so the final
# rename waits it out instead of failing a finished download.
_IN_USE_RETRIES = 5
_IN_USE_WAIT_S = 1.0


def _file_in_use(e: BaseException) -> bool:
    return getattr(e, "winerror", None) in (32, 33) or getattr(e, "errno", None) == errno.EBUSY


def _replace(src: str, dest: str, *, sleep: Callable[[float], None] = time.sleep) -> None:
    """``os.replace`` that waits out a file briefly held by another program."""
    for i in range(_IN_USE_RETRIES):
        try:
            os.replace(src, dest)
            return
        except OSError as e:
            if not _file_in_use(e) or i == _IN_USE_RETRIES - 1:
                raise
            sleep(_IN_USE_WAIT_S * (i + 1))


def _default_move(src: str, dest: str, on_progress: Optional[Callable[[int], None]] = None) -> None:
    """Move a finished staged file into the library, creating the target folders.

    Same-filesystem is an instant atomic rename (``on_progress`` jumps straight to 100).
    Across filesystems (a separate download drive vs library drive) it's a real multi-GB
    copy — done in chunks, reporting percent through ``on_progress`` so the card can show a
    live 'Moving X%' bar. The copy lands on a ``.part`` sidecar and is atomically renamed into
    place, so Plex/Jellyfin never ingest a half-written file, then the staged source is removed."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    try:
        _replace(src, dest)                         # atomic + instant when src/dest share a filesystem
        if on_progress:
            on_progress(100)
        return
    except OSError as e:
        if getattr(e, "errno", None) != errno.EXDEV:
            raise                                   # a real error (perms/space/missing) — not cross-device
    # Cross-device: chunked copy → .part → atomic rename → drop the source.
    try:
        total = os.path.getsize(src)
    except OSError:
        total = 0
    tmp = dest + ".part"
    copied = 0
    try:
        with open(src, "rb") as fsrc, open(tmp, "wb") as fdst:
            while True:
                chunk = fsrc.read(_MOVE_CHUNK)
                if not chunk:
                    break
                fdst.write(chunk)
                copied += len(chunk)
                if on_progress and total:
                    on_progress(min(99, int(copied * 100 / total)))   # 100 only once it's in place
        # mtime is a courtesy. nfs/smb/unraid shares can refuse the metadata
        # step (errno 524 on an nfs4 acl xattr, #1713) after the data landed.
        try:
            shutil.copystat(src, tmp)
        except OSError as e:
            logger.info("youtube import: kept the copy of %s without its timestamps/permissions (%s)",
                        os.path.basename(dest), e)
        # Verify the copy before the atomic rename — a silently short copy (SMB
        # hiccup that didn't raise) must never be promoted to the real name.
        if total > 0:
            try:
                tmp_size = os.path.getsize(tmp)
            except OSError:
                tmp_size = -1
            if tmp_size != total:
                raise OSError("short copy: %d of %d bytes for %s"
                              % (tmp_size, total, os.path.basename(dest)))
        _replace(tmp, dest)                         # atomic rename into the library (same fs now)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)                      # never leave a half-written .part behind
        except OSError:
            pass
        raise
    os.remove(src)                                  # copy verified in place — remove the staged original
    if on_progress:
        on_progress(100)


def build_episode_nfo(fields: Dict[str, Any], *, description: Any = None, runtime: Any = None) -> str:
    """A Jellyfin/Kodi/Plex ``<episodedetails>`` sidecar for a YouTube 'episode'. Pure — the
    description/runtime come from yt-dlp's info json. season = upload year, episode = MMDD
    (Plex 'by date' matches on ``<aired>``; the numbers help Jellyfin/Kodi)."""
    from xml.sax.saxutils import escape
    date = str(fields.get("published_at") or "")[:10]
    year = date[:4]
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<episodedetails>',
           '  <title>%s</title>' % escape(str(fields.get("title") or fields.get("channel") or "Video"))]
    if year.isdigit():
        out.append('  <season>%s</season>' % year)
    if len(date) == 10 and date[5:7].isdigit() and date[8:10].isdigit():
        out.append('  <episode>%d</episode>' % int(date[5:7] + date[8:10]))
    if description:
        out.append('  <plot>%s</plot>' % escape(str(description)))
    if date:
        out.append('  <aired>%s</aired>' % escape(date))
    if fields.get("channel"):
        out.append('  <studio>%s</studio>' % escape(str(fields["channel"])))
    if fields.get("youtube_id"):
        out.append('  <uniqueid type="youtube" default="true">%s</uniqueid>' % escape(str(fields["youtube_id"])))
    try:
        if runtime:
            out.append('  <runtime>%d</runtime>' % round(float(runtime) / 60))
    except (TypeError, ValueError):
        pass
    out.append('</episodedetails>')
    return "\n".join(out) + "\n"


def _silent_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _default_sidecars(staged_video: str, final_video: str, fields: Dict[str, Any],
                      settings: Dict[str, Any],
                      channel_meta_lookup: Optional[Callable[[str], Any]] = None,
                      channel_videos_lookup: Optional[Callable[[str], Any]] = None) -> None:
    """Place the YouTube episode's sidecars next to the imported video — gated by the SAME
    post-processing toggles as the movie/TV side: ``save_artwork`` → episode art in BOTH
    server conventions (``<name>.jpg`` for Plex Local Media Assets, ``<name>-thumb.jpg``
    for Jellyfin/Kodi), ``write_nfo`` → ``<name>.nfo`` (metadata). yt-dlp dropped a
    thumbnail + ``.info.json`` next to the staged video; we always clean those up (move the
    wanted ones into the library, delete the rest), so nothing litters the download folder
    when a toggle is off. Also seeds the CHANNEL folder's show-level assets (poster/fanart/
    tvshow.nfo) once. Best-effort — never fails the grab."""
    settings = settings if isinstance(settings, dict) else {}
    want_thumb, want_nfo = bool(settings.get("save_artwork")), bool(settings.get("write_nfo"))
    try:
        src_dir, src_stem = os.path.dirname(staged_video), os.path.splitext(os.path.basename(staged_video))[0]
        dst_dir, dst_stem = os.path.dirname(final_video), os.path.splitext(os.path.basename(final_video))[0]
        # thumbnail: episode art in both conventions when wanted (Plex reads the
        # SAME-STEM jpg, Jellyfin/Kodi read -thumb — two cheap copies, both servers
        # happy), else discard the staged copy
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            src_thumb = os.path.join(src_dir, src_stem + ext)
            if os.path.exists(src_thumb):
                if want_thumb:
                    os.makedirs(dst_dir or ".", exist_ok=True)
                    art_ext = ".jpg" if ext == ".jpeg" else ext
                    plex_thumb = os.path.join(dst_dir, dst_stem + art_ext)
                    shutil.move(src_thumb, plex_thumb)
                    try:
                        shutil.copy2(plex_thumb, os.path.join(dst_dir, dst_stem + "-thumb" + art_ext))
                    except OSError:
                        pass
                else:
                    _silent_remove(src_thumb)
                break
        # info json → mine for the nfo (when wanted), then always drop it
        info = {}
        info_path = os.path.join(src_dir, src_stem + ".info.json")
        if os.path.exists(info_path):
            try:
                with open(info_path, encoding="utf-8") as f:
                    info = json.load(f)
            except (ValueError, OSError):
                info = {}
            _silent_remove(info_path)
        if want_nfo:
            os.makedirs(dst_dir or ".", exist_ok=True)
            with open(os.path.join(dst_dir, dst_stem + ".nfo"), "w", encoding="utf-8") as f:
                f.write(build_episode_nfo(fields, description=info.get("description"), runtime=info.get("duration")))
        _ensure_channel_assets(final_video, fields, settings, channel_meta_lookup, channel_videos_lookup)
    except Exception:   # noqa: BLE001 - sidecars are a nice-to-have, never fatal to the grab
        logger.exception("youtube sidecars failed for %s", final_video)


def _maxres_url(thumb_url: Any) -> Optional[str]:
    """i.ytimg thumbnail → its maxresdefault variant (the UI's ytHiRes mirror)."""
    m = re.search(r"/vi/([^/]+)/", str(thumb_url or ""))
    return ("https://i.ytimg.com/vi/" + m.group(1) + "/maxresdefault.jpg") if m else None


def _season_hero_bytes(fields: Dict[str, Any], year: str,
                       channel_videos_lookup: Optional[Callable[[str], Any]] = None) -> Optional[bytes]:
    """The image the in-app channel page shows for this year-season: the year's
    NEWEST video's thumbnail, maxres first (exact ytGroupByYear rule). Fallbacks:
    the raw thumb, then the imported video's own thumbnail."""
    candidates = []
    cid = str(fields.get("channel_id") or "").strip()
    if cid and channel_videos_lookup is not None:
        try:
            vids = channel_videos_lookup(cid) or []
        except Exception:   # noqa: BLE001 - the cache is a bonus
            vids = []
        for v in vids:      # newest-first from the cache, same as the UI
            if not isinstance(v, dict) or not v.get("thumbnail_url"):
                continue
            if str(v.get("published_at") or "").startswith(year):
                mx = _maxres_url(v["thumbnail_url"])
                if mx:
                    candidates.append(mx)
                candidates.append(v["thumbnail_url"])
                break
    # last resort: the video being imported (a real frame from the year too)
    mx = _maxres_url(fields.get("poster_url"))
    if mx:
        candidates.append(mx)
    if fields.get("poster_url"):
        candidates.append(fields["poster_url"])
    for url in candidates:
        data = _fetch_bytes(url)
        if data:
            return data
    return None


def _fetch_bytes(url: Any, timeout: int = 15) -> Optional[bytes]:
    """Best-effort in-memory fetch of an ABSOLUTE http(s) url (video thumbs for
    the season-poster backdrop). None on anything less than a clean 2xx read."""
    u = str(url or "")
    if not (u.startswith("http://") or u.startswith("https://")):
        return None
    try:
        import urllib.request
        req = urllib.request.Request(u, headers={"User-Agent": "SoulSync"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:   # noqa: BLE001 - a missing thumb just means the avatar backdrop
        return None


def _channel_dir_of(final_video: str, channel: Any) -> Optional[str]:
    """The ancestor directory named after the channel — template-agnostic (works for
    the default channel/Season YYYY/ layout AND custom depths). None when the user's
    template doesn't give the channel its own folder (flat layouts get no show assets)."""
    from core.video.organization import sanitize
    want = sanitize(channel)
    if not want:
        return None
    d = os.path.dirname(os.path.abspath(final_video))
    for _ in range(6):
        if os.path.basename(d) == want:
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def _ensure_channel_assets(final_video: str, fields: Dict[str, Any], settings: Dict[str, Any],
                           channel_meta_lookup: Optional[Callable[[str], Any]] = None,
                           channel_videos_lookup: Optional[Callable[[str], Any]] = None) -> None:
    """Seed the CHANNEL folder's show-level assets so servers index it like a real
    show: ``poster.jpg`` (channel avatar — rides the download row), ``fanart.jpg``
    (channel banner, via the remembered channel meta) and ``tvshow.nfo``. Reuses the
    movie/TV sidecar writer, so it's idempotent (existing files are never refetched)
    and each file is independently best-effort."""
    channel_dir = _channel_dir_of(final_video, fields.get("channel"))
    if not channel_dir:
        return

    def _http(u):
        u = str(u or "")
        return u if u.startswith("http://") or u.startswith("https://") else ""

    meta: Dict[str, Any] = {"title": fields.get("channel")}
    cid = str(fields.get("channel_id") or "").strip()
    if cid and channel_meta_lookup is not None:
        try:
            remembered = channel_meta_lookup(cid) or {}
        except Exception:   # noqa: BLE001 - the lookup is a bonus, not a dependency
            remembered = {}
        if isinstance(remembered, dict):
            # the AVATAR is the channel poster. The download row's poster_url is
            # the VIDEO thumbnail (every enqueue path) — never use it here, and
            # never hand the fetcher a relative/proxied URL.
            if _http(remembered.get("avatar_url")):
                meta["poster_url"] = remembered["avatar_url"]
            if _http(remembered.get("banner_url")):
                meta["backdrop_url"] = remembered["banner_url"]
            if remembered.get("description"):
                meta["overview"] = remembered["description"]
    from core.video import sidecars as _sidecars
    from core.video.importer import real_fs
    fs = real_fs()
    _sidecars.write(channel_dir, "youtube_channel", meta, settings, fs)
    # season folder poster (the year folder between channel and file, when the
    # template has one). A COMPOSED per-year card — blurred-avatar backdrop,
    # circular avatar, the big year — so seasons are visually distinct from the
    # channel poster (Boulder: the plain avatar copy made them identical).
    # Render trouble falls back to the avatar copy; either way art lands.
    season_dir = os.path.dirname(os.path.abspath(final_video))
    if settings.get("save_artwork") and meta.get("poster_url") and \
            os.path.normpath(season_dir) != os.path.normpath(channel_dir):
        try:
            fs.makedirs(season_dir)   # pre-move seeding: the dir may not exist yet
            year = str(fields.get("published_at") or "")[:4]
            # Plex reads season art from the SHOW folder as season<NN>-poster.jpg
            # (Boulder's screenshots: the in-season poster.jpg was never read —
            # the cards were Plex's automatic show-poster crop). Jellyfin/Kodi
            # read poster.jpg inside the season folder. Write BOTH.
            targets = [os.path.join(season_dir, "poster.jpg")]
            if year.isdigit():
                targets.append(os.path.join(channel_dir, "season%s-poster.jpg" % year))
            missing = [t for t in targets if not os.path.isfile(t)]
            if missing:
                chan_poster = os.path.join(channel_dir, "poster.jpg")
                data = None
                if year.isdigit():
                    try:
                        from core.video.collections.poster_gen import render_season_poster
                        # hero = the SAME image the channel page shows for this
                        # year (its newest video's thumb, maxres first)
                        hero = _season_hero_bytes(fields, year, channel_videos_lookup)
                        if hero is None and os.path.isfile(chan_poster):
                            with open(chan_poster, "rb") as f:
                                hero = f.read()
                        if hero:
                            data = render_season_poster(hero, year, str(fields.get("channel") or ""))
                    except Exception:   # noqa: BLE001 - fall back to the avatar copy
                        data = None
                for target in missing:
                    if data:
                        with open(target, "wb") as f:
                            f.write(data)
                        logger.info("season poster: composed %s (hero=year's newest thumb)", target)
                    else:
                        fs.save_url(meta["poster_url"], target)
                        logger.info("season poster: render unavailable — plain avatar copy at %s", target)
            else:
                logger.info("season poster: keeping existing %s (delete to regenerate)",
                            " + ".join(targets))
        except Exception:   # noqa: BLE001 - season art is a nicety
            pass


def _publish_event(event_type: str, dl: Dict[str, Any], error: Any = None,
                   dest_path: Any = None, owners: Any = None) -> None:
    """Relay a terminal YouTube outcome to the automation event bus — same
    variable shape as the movie/TV monitor's payload (best-effort)."""
    try:
        from core.video.download_events import owned, publish
        f = youtube_fields_from_download(dl)
        data = {"kind": "youtube", "title": f.get("title") or dl.get("title") or "",
                "year": str(f.get("published_at") or "")[:4],
                "season": "", "episode": "",
                "channel": f.get("channel") or "",
                "quality": dl.get("quality_label") or "",
                "source": "youtube", "dest_path": dest_path or ""}
        if error is not None:
            data["error"] = str(error)
        # who grabbed it, else whose wishlist wanted it
        publish(event_type, owned(data, owners))
    except Exception:   # noqa: BLE001 - events must never disturb the pipeline
        logger.exception("youtube download %s: event publish failed", dl.get("id"))


def _drop_replaced_broken_file(dl: Dict[str, Any], dest_path: Any) -> None:
    """A "download again" from the broken-files repair job names the broken
    library file in ``search_ctx.replace_path``. The new file was verified before
    it was filed; usually it lands on the same path and already replaced the
    broken one. When the name changed, the old file goes now, and only if it is
    still broken (it is re-checked; a file someone fixed by hand stays)."""
    ctx = dl.get("search_ctx")
    try:
        ctx = json.loads(ctx) if isinstance(ctx, str) else (ctx or {})
    except (ValueError, TypeError):
        ctx = {}
    old = (ctx or {}).get("replace_path") if isinstance(ctx, dict) else None
    if not old or not dest_path or os.path.normcase(os.path.abspath(old)) == \
            os.path.normcase(os.path.abspath(str(dest_path))) or not os.path.isfile(old):
        return
    from core.video.media_integrity import check_structure
    if check_structure(old):
        _silent_remove(old)
        logger.info("youtube download %s: removed the broken file it replaced: %s",
                    dl.get("id"), old)


def process_youtube_download(
    dl: Dict[str, Any],
    *,
    profile: Any,
    settings: Dict[str, Any],
    download: Callable = download_one,
    update_row: Callable[..., Any],
    archive: Callable[[Dict[str, Any], Dict[str, Any]], Any],
    clear_wishlist: Callable[[Any], Any],
    stage_dir: Optional[str] = None,
    move: Callable[..., Any] = _default_move,
    sidecars: Callable[[str, str, Dict[str, Any], Dict[str, Any]], Any] = _default_sidecars,
    channel_assets: Callable[..., Any] = _ensure_channel_assets,
    progress_hook: Optional[Callable] = None,
    postprocess_hook: Optional[Callable] = None,
    cookie_opts: Optional[dict] = None,
    now: Optional[Callable[[], str]] = None,
    owners: Any = None,
    ffmpeg_ok: Optional[Callable[[], Optional[bool]]] = None,
    verify: Optional[Callable[..., Optional[str]]] = None,
) -> Dict[str, Any]:
    """Fulfil one queued YouTube download. PURE — all I/O injected.
    ``owners``: whose download it is, for the events (read by the caller).

    Pipeline (same shape as the movie/TV lane): download into ``stage_dir`` (the shared
    download folder) → flip to 'importing' → MOVE into the organised library path → completed.
    When ``stage_dir`` is None it downloads straight into the library (legacy fallback, e.g.
    no download folder configured), skipping the move.

    On success: row → completed (with dest_path), snapshot to history, and remove the video
    from the wishlist (it's in the library now; history is the permanent record). On
    failure: row → failed + a history snapshot; the wishlist row is LEFT so a later scan/run
    can retry. Returns a small result dict."""
    now = now or (lambda: "")
    settings = settings if isinstance(settings, dict) else {}
    container = format_selection(profile)["merge_output_format"]
    dest = plan_destination(dl, settings, container)        # the FINAL organised library path
    stem, cont = _stem_and_container(dest, container)
    # Download target: the staging folder when set, else straight to the library. Either way
    # do NOT write the organised DIR back to target_dir — it's the youtube ROOT, and
    # plan_destination re-derives the channel/season folders under it; clobbering it re-nests
    # on a re-run (the orphan reaper re-queues an interrupted download).
    dl_dir = stage_dir if stage_dir else dest.get("dir")
    update_row(dl.get("id"), status="downloading", progress=0, filename=dest.get("filename"))

    def _fetch():
        return download(dl.get("media_id"), dl_dir, stem, profile, cont,
                        progress_hook=progress_hook, postprocess_hook=postprocess_hook,
                        cookie_opts=cookie_opts, extra_opts=media_embed_opts(settings))

    res = _fetch()

    # A "successful" download can still be a broken file (Dec 17: a collision
    # left an mp4 whose mdat size was garbage, filed into the library, and the
    # Shield refused it). Check it before it is filed: a broken result is
    # downloaded again once, and if it is still broken it fails here and is
    # never filed.
    if res.get("ok"):
        if verify is None:
            from core.video.media_integrity import verify_download as verify
        cut = str(settings.get("youtube_sponsorblock") or "").lower() == "remove"
        for attempt in (1, 2):
            built = res.get("dest_path") or os.path.join(dl_dir or "", stem + "." + cont)
            if not os.path.isfile(built):
                break                       # nothing to judge; the move reports it
            try:
                problem = verify(built, res.get("duration"), cut=cut)
            except Exception:   # noqa: BLE001 - a checker bug must not fail good downloads
                logger.exception("youtube download %s: integrity check failed to run", dl.get("id"))
                problem = None
            if not problem:
                break
            logger.warning("youtube download %s: %s came out broken (%s)%s", dl.get("id"),
                           os.path.basename(built), problem,
                           ", downloading it again" if attempt == 1 else "")
            _silent_remove(built)           # ours, just written, broken: never filed
            if attempt == 1:
                res = _fetch()
                if not res.get("ok"):
                    break
            else:
                res = {"ok": False, "error": "broken download: %s" % problem}

    if not res.get("ok"):
        raw = res.get("error") or "Download failed"
        # Say what actually went wrong. A raw yt-dlp line ("ERROR: unable to download
        # video data: HTTP Error 403: Forbidden", five times, five channels) tells you
        # nothing you can act on; the classified reason names the cause — and for 403
        # names the fix, because that one is almost always a stale yt-dlp. The RAW text
        # is kept in the archived row: the strike weighting reads it, so replacing it
        # here would break the "not released yet doesn't count" rule.
        from core.youtube_errors import (BROKEN_FILE, POSTPROCESS, classify, human_reason,
                                         plain_error)
        # Only an ffmpeg step failing asks whether ffmpeg works, and only then
        # may the message blame it (probed once, cached).
        ff = None
        if classify(raw) == POSTPROCESS:
            probe = ffmpeg_ok
            if probe is None:
                from core.ffmpeg_probe import ffmpeg_works as probe
            try:
                ff = probe()
            except Exception:   # noqa: BLE001 - a probe never changes the outcome
                ff = None
        err = human_reason(raw, ffmpeg_ok=ff) or plain_error(raw)
        if classify(raw) == BROKEN_FILE:
            err = "%s (%s)" % (err, plain_error(raw)[len("broken download: "):])
        completed = now()
        update_row(dl.get("id"), status="failed", error=err, completed_at=completed)
        archive(dl, {"status": "failed", "error": raw, "completed_at": completed})
        _publish_event("video_download_failed", dl, error=err, owners=owners)
        return {"status": "failed", "error": err}

    # The extractor's metadata is authoritative: a titleless row re-plans its
    # destination with the REAL title, and a scan-ESTIMATED date ('1 month
    # ago' → ±weeks) is replaced by the real upload date — the episode number
    # is MMDD, so a wrong date is a wrong (and colliding) episode number.
    fixed = authoritative_download_fields(dl, res)
    replanned = fixed is not dl
    if replanned:
        dl = fixed
        dest = plan_destination(dl, settings, container)

    staged_path = res.get("dest_path") or os.path.join(dl_dir or "", stem + "." + cont)
    final_path = dest.get("path") or staged_path

    # Staged build → post-process into the library (the visible 'importing'
    # phase). An UNSTAGED download moves only when the title fix re-planned its
    # name — the file on disk still wears the titleless stem and needs the rename.
    if staged_path and final_path and staged_path != final_path and (stage_dir or replanned):
        dl_id = dl.get("id")
        update_row(dl_id, status="importing", import_phase="moving", import_progress=0,
                   progress=100, filename=dest.get("filename"))
        # Show/season art must EXIST before the video lands: Plex's folder watch
        # ingests the mp4 the instant it appears and reads show-level art at SHOW
        # CREATION — art written after the move stays invisible until a manual
        # metadata refresh (the "channel has no poster" report; ytdl-sub avoids
        # this by moving its prepared output art-first). Best-effort, never blocks.
        try:
            channel_assets(final_path, youtube_fields_from_download(dl), settings)
        except Exception:   # noqa: BLE001
            logger.exception("youtube channel assets (pre-move) failed for %s", final_path)

        def _on_move_progress(pct):
            # live 'Moving X%' during a cross-drive copy; a no-op refresh on a same-fs rename
            try:
                update_row(dl_id, import_progress=int(pct))
            except Exception:   # noqa: BLE001, S110 - progress is cosmetic; never abort the import
                pass
        try:
            move(staged_path, final_path, on_progress=_on_move_progress)
        except Exception as e:   # noqa: BLE001 - downloaded fine but couldn't be placed
            err = "Import failed: " + str(e)
            completed = now()
            update_row(dl.get("id"), status="import_failed", error=err, completed_at=completed)
            archive(dl, {"status": "import_failed", "error": err, "completed_at": completed})
            _publish_event("video_import_failed", dl, error=err, dest_path=staged_path, owners=owners)
            logger.exception("youtube download %s: import move failed", dl.get("id"))
            return {"status": "import_failed", "error": err}
        dest_path = final_path
    else:
        dest_path = staged_path or final_path

    _drop_replaced_broken_file(dl, dest_path)

    # episode sidecars (-thumb.jpg + .nfo) next to the imported video — gated by the
    # save_artwork / write_nfo post-processing toggles (shared with the movie/TV side).
    sidecars(staged_path, dest_path, youtube_fields_from_download(dl), settings)

    completed = now()
    update_row(dl.get("id"), status="completed", progress=100,
               dest_path=dest_path, completed_at=completed,
               filename=dest.get("filename"), title=dl.get("title"))
    archive(dl, {"status": "completed", "dest_path": dest_path, "completed_at": completed})
    _publish_event("video_download_completed", dl, dest_path=dest_path, owners=owners)
    try:
        clear_wishlist(dl.get("media_id"))
    except Exception:   # noqa: BLE001 - unwish is best-effort; the file is already in place
        logger.exception("youtube download %s: unwish failed", dl.get("id"))
    return {"status": "completed", "dest_path": dest_path}


# ── concurrency + pacing (the music side's lesson: cap concurrency AND space starts) ──
# yt-dlp 429s if hammered, so fetch STARTS are spaced ≥ this far apart across all workers.
_DELAY_SECONDS = 3.0
_pace_lock = threading.Lock()
_last_start = [0.0]


def _pace(delay: float) -> None:
    """Block until at least ``delay`` seconds after the previous fetch start, then reserve
    this start slot. Reserving under the lock (sleeping outside it) staggers concurrent
    workers without serialising them past the delay."""
    if delay <= 0:
        return
    with _pace_lock:
        now = time.monotonic()
        start_at = max(now, _last_start[0] + delay) if _last_start[0] else now
        _last_start[0] = start_at
    wait = start_at - time.monotonic()
    if wait > 0:
        time.sleep(wait)


# Download ids with a live worker thread in THIS process. It can't see another process:
# Boulder's server ran two SoulSync processes on one database (Dec 17), each one's reaper
# took the other's running rows back to 'queued' and claimed them again, and two yt-dlp
# runs wrote the same file (WinError 32, "Conversion failed!"). So a row is only an
# orphan when its HEARTBEAT has gone quiet too: every running worker bumps updated_at
# every _HEARTBEAT_S, and the reaper takes back only rows untouched for _LEASE_S.
_active_worker_ids: set = set()
_HEARTBEAT_S = 20.0
_LEASE_S = 300

# Video ids being downloaded by this process. The claim already skips a video with a
# running row in any process; this is the in-process backstop for the same rule.
_media_lock = threading.Lock()
_running_media: set = set()


def _take_media(media_id: Any) -> bool:
    key = str(media_id or "").strip()
    if not key:
        return True
    with _media_lock:
        if key in _running_media:
            return False
        _running_media.add(key)
        return True


def _drop_media(media_id: Any) -> None:
    key = str(media_id or "").strip()
    with _media_lock:
        _running_media.discard(key)


class _Heartbeat:
    """Bumps the row's updated_at while the worker runs (see _LEASE_S)."""

    def __init__(self, touch: Callable[[], Any], every: float = _HEARTBEAT_S):
        self._touch, self._every = touch, every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="yt-dl-heartbeat")

    def _run(self) -> None:
        while not self._stop.wait(self._every):
            try:
                self._touch()
            except Exception:   # noqa: BLE001 - a missed beat is fine; the lease is long
                logger.debug("youtube heartbeat failed", exc_info=True)

    def start(self) -> "_Heartbeat":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread.ident is not None:     # never started (setup failed first): nothing to join
            self._thread.join(timeout=5)


def _spawn_worker(dl_id: Any, db_provider: Callable) -> None:
    threading.Thread(target=run_youtube_download, args=(dl_id, db_provider),
                     daemon=True, name="yt-dl-%s" % dl_id).start()


def requeue_orphaned_youtube(db_provider: Callable) -> int:
    """Recover YouTube downloads stranded with no live worker (e.g. after a restart killed the
    threads) by putting them back to 'queued' so the pump re-runs them. Covers BOTH 'downloading'
    AND 'importing' — a restart mid-merge/move leaves the row at status='importing' (phase
    'merging'/'moving'), which would otherwise sit stuck forever since the worker that owned it
    is gone. A download whose worker is alive is in ``_active_worker_ids`` and is left untouched,
    and so is a row whose heartbeat is fresh: its worker may live in another process, or may be
    starting up in this one. Only a row untouched for ``_LEASE_S`` goes back (one conditional
    UPDATE, so a heartbeat that lands first wins).
    Returns the count recovered."""
    n = 0
    db = db_provider()
    for d in (db.get_active_video_downloads() or []):
        if (d.get("source") == "youtube" and d.get("status") in ("downloading", "importing")
                and d.get("id") not in _active_worker_ids):
            # Re-queue + clear the import phase so the card doesn't keep showing 'Merging…'.
            if db.requeue_stale_youtube_download(d["id"], _LEASE_S):
                n += 1
    return n


def start_next_queued(db_provider: Callable) -> Any:
    """Claim the next queued YouTube download and start it. Returns its id, or None if the
    queue is empty. The wishlist pump uses this to fill slots; each finished worker calls it
    once (one-out-one-in) so the queue drains continuously at the established concurrency."""
    row = db_provider().claim_next_youtube_queued()
    if not row:
        return None
    _spawn_worker(row["id"], db_provider)
    return row["id"]


_MAX_CONCURRENT = 3   # same cap the wishlist pump + add endpoint use

_maintenance_done = threading.Event()


def collapse_and_retry(db) -> tuple:
    """One-off cleanup after the collision fix, run once per process start:

    1. fold the duplicate rows the old enqueue added per retry (one video had 10
       failed rows) down to one per video — running and completed rows untouched;
    2. give the failures the collision caused (file in use, a failed ffmpeg step,
       or the old blanket "broken ffmpeg" message they were stored under) ONE
       automatic retry. Bounded: the newest row per video, failed in the last
       week, video never landed, and stamped so it never repeats.

    Idempotent and safe with two processes (every write is conditional).
    Returns ``(collapsed, retried)``."""
    from core.youtube_errors import retry_after_fix
    collapsed = int(db.collapse_duplicate_youtube_rows() or 0)
    retried = 0
    for d in (db.youtube_rows_to_retry_after_fix() or []):
        if retry_after_fix(d.get("error")) and db.requeue_youtube_after_fix(d["id"]):
            retried += 1
    if collapsed or retried:
        logger.info("youtube downloads: folded %d duplicate row(s), retrying %d download(s) "
                    "that failed on a file collision", collapsed, retried)
    return collapsed, retried


def _startup_maintenance_once(db_provider: Callable) -> None:
    if _maintenance_done.is_set():
        return
    _maintenance_done.set()
    try:
        collapse_and_retry(db_provider())
    except Exception:   # noqa: BLE001 - cleanup must never stop the pump
        logger.exception("youtube download cleanup failed")


def recover_and_pump(db_provider: Callable, cap: int = _MAX_CONCURRENT) -> tuple:
    """Re-adopt orphaned YouTube downloads AND keep the queue pumped — the reliable
    recovery the monitor calls on its tick. Safe to call repeatedly (idempotent):

    1. ``requeue_orphaned_youtube`` only touches rows with NO live worker, so a restart
       that stranded a row at 'downloading' or 'importing'/'merging' puts it back to
       'queued'; a row with a live worker is protected by ``_active_worker_ids``.
    2. Then fill the free slots up to ``cap`` — ``claim_next_youtube_queued`` is an atomic
       'queued'→'downloading' flip, so concurrent callers can't double-claim, and the slot
       count is read once so we never over-subscribe.

    Without this, orphaned rows only recovered when the YouTube-wishlist automation
    happened to run — so a restart mid-merge left "Merging video + audio…" stuck forever.
    Returns ``(recovered, started)``."""
    _startup_maintenance_once(db_provider)
    recovered = requeue_orphaned_youtube(db_provider)
    started = 0
    slots = cap - db_provider().count_active_youtube_downloads()
    for _ in range(max(0, slots)):
        if start_next_queued(db_provider) is None:
            break                     # queue drained
        started += 1
    return recovered, started


# ── local work folder ─────────────────────────────────────────────────────────
_WORK_SUBDIR = "soulsync-youtube"
# a 4K video can run past 10 GB and the temp drive is often the system drive:
# below this, build on the share instead of filling it (Dec 17 it ran C: down
# to under 1 GB with the disk guard's 5 GB scratch floor)
WORK_MIN_GB = 20.0


def local_work_dir(dl_id: Any, fallback: Optional[str], *, scratch: Optional[str] = None,
                   free_gb: Optional[Callable[[str], Optional[float]]] = None) -> tuple:
    """Where yt-dlp builds this download: ``<server temp>/soulsync-youtube/<id>``.

    yt-dlp renames its ``.part`` and ``.temp.mp4`` files several times while it
    works. On a network share a media server or scanner reading the folder
    holds those files and the rename fails (WinError 32), so the build happens
    on the server's own temp drive and only the finished file and its sidecars
    are moved to the library. The temp drive is the scratch volume the disk
    guard already checks; when it is short of ``SCRATCH_MIN_GB`` (or the folder
    can't be made) the old folder ``fallback`` is used. YouTube asks for
    ``WORK_MIN_GB`` at least: a video can be far bigger than the scratch floor. Returns ``(dir, is_local)``."""
    from core.video import disk_guard
    root = scratch or disk_guard.scratch_dir()
    free = (free_gb or disk_guard.free_gb)(root)
    if free is not None and free < max(disk_guard.SCRATCH_MIN_GB, WORK_MIN_GB):
        logger.warning("youtube download %s: only %.1f GB free on %s, building it in %s instead",
                       dl_id, free, root, fallback or "the library")
        return fallback, False
    path = os.path.join(root, _WORK_SUBDIR, str(dl_id))
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        logger.warning("youtube download %s: can't make %s, building it in %s instead",
                       dl_id, path, fallback or "the library", exc_info=True)
        return fallback, False
    return path, True


def _clear_work_dir(path: Optional[str]) -> None:
    """Remove one download's work folder. Only ever a folder this module made."""
    if not path or os.path.basename(os.path.dirname(os.path.normpath(path))) != _WORK_SUBDIR:
        return
    shutil.rmtree(path, ignore_errors=True)


# ── production wiring ─────────────────────────────────────────────────────────
def run_youtube_download(dl_id: Any, db_provider: Callable) -> None:
    """Production entry: fetch the row, bind real seams, fulfil it. Called on a worker
    thread by the pump; on finish it starts the next queued download (one-out-one-in)."""
    _active_worker_ids.add(dl_id)             # mark this download as having a live worker
    db = db_provider()
    dl = db.get_video_download(dl_id)
    if not dl:
        _active_worker_ids.discard(dl_id)
        start_next_queued(db_provider)        # keep the queue moving even on a stale id
        return
    if not _take_media(dl.get("media_id")):
        # another row for the same video is running here: never two yt-dlp runs on
        # one video (they write the same names). Back in the queue; the claim skips
        # it until the running one finishes.
        logger.info("youtube download %s: %s is already downloading, left queued",
                    dl_id, dl.get("media_id"))
        try:
            db.update_video_download(dl_id, status="queued")
        finally:
            _active_worker_ids.discard(dl_id)
        return
    work_dir = None
    beat = _Heartbeat(lambda: db.touch_youtube_download(dl_id))
    try:
        beat.start()               # from here on the row is visibly alive (see _LEASE_S)
        # Per-channel quality override (stashed in search_ctx at enqueue) wins over the global.
        override = quality_override_from_download(dl)
        profile = youtube_quality.normalize(override) if override else youtube_quality.load(db)
        settings = organization.load(db)
        from datetime import datetime, timezone

        def _now():
            return datetime.now(timezone.utc).isoformat(timespec="seconds")

        def _progress(d):
            # yt-dlp progress hook → row progress %. Best-effort; never raises into yt-dlp.
            try:
                if d.get("status") == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    got = d.get("downloaded_bytes") or 0
                    if total:
                        db.update_video_download(dl_id, progress=int(got * 100 / total))
            except Exception:   # noqa: BLE001, S110 - a progress glitch must not abort the download
                pass

        def _postprocess(d):
            # yt-dlp finished the bytes and is now merging audio+video / converting (ffmpeg) — flip
            # to 'importing' + phase 'merging' so the card shows "Merging video + audio…" instead of a
            # stuck-looking 100% 'Downloading' until it (and the library move that follows) are done.
            try:
                if d.get("status") in ("started", "processing"):
                    db.update_video_download(dl_id, status="importing", import_phase="merging",
                                             import_progress=0, progress=100)
            except Exception:   # noqa: BLE001, S110 - a hook glitch must not abort the download
                pass

        def _archive(row, upd):
            try:
                db.record_download_history({**row, **upd})
            except Exception:
                logger.exception("youtube download %s: history snapshot failed", dl_id)

        cookie_opts = None
        try:
            from core.video.youtube import _cookie_opts
            cookie_opts = _cookie_opts()
        except Exception:   # noqa: BLE001 - cookies are optional
            cookie_opts = None

        _pace(_DELAY_SECONDS)                  # space fetch starts to avoid yt-dlp 429s
        # Build it in a local work folder on the server's temp drive, then move the finished
        # file + sidecars into the library (see local_work_dir). Without room there: the old
        # staging folder (the shared download folder's 'youtube' subfolder), else straight
        # to the library.
        from core.settings import config_manager
        dl_root = str(config_manager.get("soulseek.download_path", "") or "").strip()
        fallback_stage = os.path.join(dl_root, "youtube") if dl_root else None
        stage_dir, is_local = local_work_dir(dl_id, fallback_stage)
        if is_local:
            work_dir = stage_dir

        from core.video.download_events import download_owners
        process_youtube_download(
            dl, profile=profile, settings=settings, owners=download_owners(db, dl),
            update_row=db.update_video_download, archive=_archive,
            clear_wishlist=lambda vid: db.remove_youtube_from_wishlist(
                "video", vid, profile_id=None),  # landed file satisfies every profile
            stage_dir=stage_dir,
            # default sidecars + the remembered-channel-meta lookup (banner/description
            # for the channel folder's fanart.jpg / tvshow.nfo)
            sidecars=lambda st, fin, flds, stg: _default_sidecars(
                st, fin, flds, stg, channel_meta_lookup=db.get_channel_meta,
                channel_videos_lookup=db.get_channel_videos),
            channel_assets=lambda fin, flds, stg: _ensure_channel_assets(
                fin, flds, stg, db.get_channel_meta, db.get_channel_videos),
            progress_hook=_progress, postprocess_hook=_postprocess, cookie_opts=cookie_opts, now=_now)
    finally:
        beat.stop()
        _clear_work_dir(work_dir)              # leftovers (.part, thumbs) of this one download
        _drop_media(dl.get("media_id"))
        _active_worker_ids.discard(dl_id)      # worker done — no longer protects this row
        start_next_queued(db_provider)         # one out, one in — drain the queue


__all__ = [
    "youtube_fields_from_download", "plan_destination", "ydl_download_opts",
    "download_one", "process_youtube_download", "run_youtube_download",
    "start_next_queued", "requeue_orphaned_youtube", "recover_and_pump",
    "collapse_and_retry", "local_work_dir",
    "quality_override_from_download",
]
