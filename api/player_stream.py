"""the player's playback routes: how to play an item, and its bytes.

every request goes through core/player/playable.resolve, the one check for
the player's own session and a paired device's token alike.

    GET /api/player/playable/<item_type>/<item_id>   how to play it (and how
                                                      long finding it took)
    GET /api/player/stream/<item_type>/<item_id>     its bytes, Range/206
                                                      (a song with ?convert=1:
                                                      what a browser plays)
    GET /api/player/token-stream/<item_type>/<id>    the same bytes, for a
                                                      player that plays from
                                                      a bare url (roku): the
                                                      scoped cast token in
                                                      ?ct= is the credential
                                                      (docs/roku-stream-urls.md)
    GET /api/player/token-transcode/<item_type>/<id> the converted stream the
                                                      same way (and /start):
                                                      playable's stream_url
                                                      when it converts
    GET /api/player/transcode/<item_type>/<item_id>  a video converted for a
                                                      browser as it streams
                                                      (?t= start, ?q= quality)
    GET .../transcode/<item_type>/<item_id>/start    where it really starts
                                                      (copied video: a keyframe)
    GET|PUT /api/player/converting/settings          slots, GPU on/off/auto (admin)
    POST    /api/player/converting/test              find the GPU again, run a
                                                      real clip through it (admin)
    POST    /api/player/converting/song-cache/clear  empty the converted songs (admin)

a song a browser can't play (alac, aiff, wma...) is converted once into a
cache and served from there with ranges (core/player/song_convert.py).

``?part=`` picks a video's file version (a media file id) or an audiobook's
part (0 based). item types: track, movie, episode, youtube, home, audiobook.
podcasts don't come here: their episodes stream from the feed's host
through the podcast side's checked audio proxy.
"""

from __future__ import annotations

import json
import threading
from urllib.parse import quote

from flask import Blueprint, g, jsonify, make_response, redirect, request, send_file

from core.connect.device_access import device_playback
from core.permissions import public, requires_any
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("player.stream")

bp = Blueprint("player_stream", __name__)

# any section that has something to play; the item's own section is checked in resolve
SECTIONS = ("music.access", "movies.access", "tv.access", "anime.access", "books.access")


def create_blueprint():
    return bp


def _refused(e):
    return jsonify({"success": False, "error": e.code, "message": e.message}), e.status


def _admin_stopped(item_type, item_id):
    """an admin just stopped this profile's screen on this item (Server
    Activity): it isn't served again for a little while. None otherwise"""
    from core.player import presence
    from core.profile_context import get_current_profile_id
    try:
        message = presence.refused(get_current_profile_id(), item_type, item_id)
    except (TypeError, ValueError):
        return None
    if not message:
        return None
    return jsonify({"success": False, "error": "stopped", "message": message}), 403


VIDEO_TYPES = ("movie", "episode", "youtube", "home")
# what the converter's HLS makes too, at another volume: only sound
SOUND_TYPES = ("track", "blend", "audiobook")


def _transcode_url(item_type: str, item_id: str, part, quality: str) -> str:
    args = [f"q={quote(quality, safe='')}"]
    if part not in (None, ""):
        args.append(f"part={quote(str(part), safe='')}")
    return f"/api/player/transcode/{item_type}/{quote(item_id, safe='')}?" + "&".join(args)


def _video_facts(source) -> dict:
    """the picture's codec, bit depth, profile, pixel format, bitrate and
    interlacing — prefers persisted DB facts on source.private (§8) and falls
    back to the file's cached/probed header without scanning for sidecars."""
    priv = source.private or {}
    if (priv.get("bit_depth") is not None and priv.get("pix_fmt") is not None
            and priv.get("interlaced") is not None):
        out: dict = {
            "codec": priv.get("video_codec"),
            "bit_depth": priv.get("bit_depth"),
            "pix_fmt": priv.get("pix_fmt"),
            "bitrate_kbps": priv.get("video_bitrate_kbps"),
        }
        if priv.get("interlaced"):
            out["interlaced"] = True
        return {k: v for k, v in out.items() if v is not None}
    try:
        from api.player_tracks import source_probe
        from core.player import tracks as K
        found = source_probe(source)
        full = K.cached(found[3]) if found else None
    except Exception:  # noqa: BLE001 - no facts: the codec table alone decides
        logger.debug("couldn't read the picture's facts", exc_info=True)
        return {}
    if not full:
        return {}
    video = (full.get("video") or [{}])[0]
    out = {k: video.get(k) for k in ("codec", "bit_depth", "profile", "pix_fmt", "dv_profile", "dv_bl_compat")}
    if video.get("interlaced"):
        out["interlaced"] = True
    fmt = full.get("format") or {}
    bits = video.get("bitrate")
    if not bits and fmt.get("bitrate"):
        # mkv rarely says the picture's own bitrate: the file's, less its sound
        bits = fmt["bitrate"] - sum(a.get("bitrate") or 0 for a in full.get("audio") or [])
    if not bits:
        f = (getattr(source, "extra", None) or {}).get("file") or {}
        size, secs = f.get("size_bytes"), f.get("runtime_seconds") or getattr(source, "duration", None)
        if size and secs:
            bits = int(size) * 8 / float(secs)
    if bits and bits > 0:
        out["bitrate_kbps"] = int(bits / 1000)
    return {k: v for k, v in out.items() if v is not None}


CAST_COPYABLE = ({"h264"}, {"aac", "mp3"})


# a paired device's last declaration, by device id: (when, plays)
_DECLARED: dict = {}
DECLARED_TTL = 12 * 3600


def _calling_device():
    from flask import g
    dev = getattr(g, "device", None) or {}
    return str(dev["id"]) if dev.get("id") is not None else None


def _declared_plays():
    """what a device said it plays, on this request: (containers, video
    codecs, audio codecs), normalized, or None. a device declares by
    sending ``containers`` and ``acodecs`` (beside the ``codecs`` auto
    quality already reads): a roku plays mkv, hevc and ac3 that a browser
    can't, so its files are judged and converted for it, not for a
    browser. a request without them keeps the browser rules (the web
    player), unless a paired device declared on an earlier request: the
    android app declares on playable but not on the converter's stream,
    so the converter copied a 4k av1 picture to a shield that can't decode
    it (black screen, sound playing)"""
    import time
    from core.video.direct_play import _norm
    raw_c = request.args.get("containers")
    raw_a = request.args.get("acodecs")
    device = _calling_device()
    if not raw_c or not raw_a:
        if device is not None:
            hit = _DECLARED.get(device)
            if hit is not None and time.time() - hit[0] < DECLARED_TTL:
                return hit[1]
        return None

    def split(raw):
        return {x.strip().lower() for x in str(raw or "").split(",") if x.strip()}
    containers = {c if c.startswith(".") else "." + c for c in split(raw_c)}
    # vcodecs: every video codec it decodes, software ones too (the android
    # app); codecs alone is auto quality's list, hardware only there
    video = {_norm(c) for c in split(request.args.get("vcodecs") or request.args.get("codecs"))} | {"h264"}
    audio = {_norm(c) for c in split(raw_a)} | {"aac"}
    plays = (containers, video, audio)
    if device is not None:
        _DECLARED[device] = (time.time(), plays)
    return plays


def _declared_query(plays) -> str:
    """the declaration again, for a converter address: the converter plans
    from its own request, so it has to hear what the device plays too"""
    if plays is None:
        return ""
    containers, video, audio = plays
    return "&" + "&".join([
        "containers=" + quote(",".join(sorted(c.lstrip(".") for c in containers)), safe=","),
        "codecs=" + quote(",".join(sorted(video)), safe=","),
        "acodecs=" + quote(",".join(sorted(audio)), safe=","),
    ])


# h264 and hevc in every spelling core.video.direct_play._norm keeps
TS_VIDEO = frozenset({"h264", "avc", "avc1", "x264", "hevc", "h265", "x265"})
# browser-declared codecs legal in the fMP4 output (core/player/transcode)
FMP4_VIDEO = frozenset({"h264", "hevc", "av1", "vp9"})
FMP4_AUDIO = frozenset({"aac", "mp3", "opus", "flac", "ac3", "eac3"})
TS_AUDIO = frozenset({"aac", "mp3", "ac3", "eac3"})
_VIDEO_ALIASES = {
    "h264": ("h264", "avc", "avc1", "x264"),
    "hevc": ("hevc", "h265", "x265"),
    "av1": ("av1",),
    "vp9": ("vp9",),
}
_NO_COPYABLE = object()


def _split_csv(raw) -> set:
    return {x.strip().lower() for x in str(raw or "").split(",") if x.strip()}


def _browser_remux_enabled() -> bool:
    """rollout kill switch for browser-declared codec remux (§1)"""
    from core.player import hwaccel
    return bool(hwaccel.settings().get("browser_remux", True))


def _expand_fmp4_video(names) -> set:
    from core.player.auto_quality import _norm as _aq_norm
    out = set()
    for name in names:
        canon = _aq_norm(name)
        if canon in _VIDEO_ALIASES:
            out.update(_VIDEO_ALIASES[canon])
    out.update(_VIDEO_ALIASES["h264"])
    return out


def _browser_copyable():
    """(video codecs, audio codecs) a browser declared it plays in fMP4, or
    None when nothing was declared or the browser_remux kill switch is off.

    Prefers ``mp4_codecs`` (explicit MP4-carriage probe, so WebM-only VP9
    browsers keep direct-playing .webm without getting broken VP9-in-fMP4
    remuxes), falling back to ``codecs`` for callers that send one list."""
    from flask import has_request_context
    if not has_request_context() or not _browser_remux_enabled():
        return None
    if request.args.get("vcopy") == "0":
        return None
    raw_v = request.args.get("mp4_codecs") or request.args.get("codecs")
    raw_a = request.args.get("acodecs")
    if not raw_v and not raw_a:
        return None
    from core.video.direct_play import _norm
    if raw_v:
        vids = _expand_fmp4_video(_split_csv(raw_v))
    else:
        vids = _expand_fmp4_video(("h264", "vp9", "av1")) | {"vp8"}
    if raw_a:
        auds = ({_norm(c) for c in _split_csv(raw_a)} | {"aac"}) & FMP4_AUDIO
    else:
        auds = {"aac", "opus", "vorbis", "flac"}
    return (vids, auds)


def _browser_caps_query(plays) -> str:
    """forward a browser's codec declaration onto converter URLs so /transcode
    and /transcode/.../start plan from the same facts playable saw"""
    from flask import has_request_context
    if plays is not None or not has_request_context() or not _browser_remux_enabled():
        return ""
    if request.args.get("vcopy") == "0":
        return ""
    from core.player.auto_quality import _norm as _aq_norm
    from core.video.direct_play import _norm
    parts = []
    raw_mp4 = request.args.get("mp4_codecs")
    raw_v = raw_mp4 or request.args.get("codecs")
    if raw_v:
        v = sorted(({_aq_norm(c) for c in _split_csv(raw_v)} | {"h264"}) & FMP4_VIDEO)
        if v:
            param = "mp4_codecs" if raw_mp4 else "codecs"
            parts.append(f"{param}=" + quote(",".join(v), safe=","))
    raw_a = request.args.get("acodecs")
    if raw_a:
        a = sorted(({_norm(c) for c in _split_csv(raw_a)} | {"aac"}) & FMP4_AUDIO)
        if a:
            parts.append("acodecs=" + quote(",".join(a), safe=","))
    achan = _int_arg("achan")
    if achan is not None:
        parts.append(f"achan={max(2, min(6, achan))}")
    return ("&" + "&".join(parts)) if parts else ""


def _requested_max_audio_channels(plays) -> int:
    """max AAC channels this client accepts when audio converts: paired
    devices (TV-class) keep 5.1 unless achan says otherwise; browsers stay
    stereo unless achan explicitly declares more"""
    from flask import has_request_context
    if has_request_context():
        achan = _int_arg("achan")
        if achan is not None:
            return max(2, min(6, achan))
    return 6 if plays is not None else 2


def _requested_gain() -> int:
    """the volume a converted stream is made at (?gain=, percent of the
    file's own): for a roku, which can't turn its own sound up or down"""
    from flask import has_request_context

    from core.player import volume
    return volume.clamp(request.args.get("gain")) if has_request_context() else volume.FULL


def _requested_sound(item_type) -> dict:
    """a song's equalizer (?eq=6,4,0,0,0) and the dB it's moved for an even
    loudness (?level_db=, which its playlist worked out: _song_playlist)"""
    from core.player import volume
    if item_type not in ("track", "blend"):
        return {}
    return {"eq": volume.curve(request.args.get("eq")), "level": volume.level(request.args.get("level_db"))}


def _film_sound(source, audio: int = 0, channels=None) -> dict:
    """how somebody wants a film to sound (core/player/film_sound): ``?even=on``
    or ``night``, ``?voices=1`` (``surround``: only when the track has a speaker for
    them, a player that does stereo itself), and ``?level=1`` for the loudness of
    their other films. ``?level_db=`` is the dB its playlist worked out
    (_film_query)"""
    from flask import has_request_context

    from core.player import film_sound, volume
    if not has_request_context() or _is_preview():
        return {}
    even = film_sound.mode(request.args.get("even"))
    level = 0.0
    if request.args.get("level_db") is not None:
        level = volume.level(request.args.get("level_db"))
    elif even or _truthy(request.args.get("level")):
        try:
            level = film_sound.level_db(_video_loudness(source), even,
                                        _level_settings(getattr(g, "profile_id", None) or 1), audio)
        except Exception:  # noqa: BLE001 - levelling is a nicety: the film plays regardless
            logger.debug("a film's level was not worked out", exc_info=True)
    voices = request.args.get("voices")
    voices = (channels or 0) > 2 if voices == "surround" else _truthy(voices)
    return {"even": even, "voices": voices, "level": level}


def _film_query(source, audio: int = 0) -> str:
    """a film's playlist hands its own query to every segment. the dB it's moved
    by is worked out here, once: a film measured while it plays would change its
    loudness in the middle"""
    sound = _film_sound(source, audio)
    if not (sound.get("even") or _truthy(request.args.get("level"))):
        return _hls_query()
    return _hls_query(("level", "level_db"), level_db=sound["level"])


def _level_settings(profile_id) -> dict:
    """how the listener has their songs levelled (the player's settings). one
    who has it off there and asks for it here gets every song at one loudness"""
    from core.player import settings
    from database.music_database import get_database
    held = settings.get(get_database(), profile_id)
    return {"mode": "track" if held["loudness_mode"] == "off" else held["loudness_mode"],
            "target": held["loudness_target"], "preamp": held["loudness_preamp"],
            "prevent_clipping": held["loudness_prevent_clipping"]}


def _level_for(source, profile_id) -> float:
    """the dB that brings this song to the listener's loudness"""
    from core import loudness
    try:
        return loudness.level_db(_track_loudness(source, bump=True), album_context=False, **_level_settings(profile_id))
    except Exception:  # noqa: BLE001 - levelling is a nicety: the song plays regardless
        logger.debug("a song's level was not worked out", exc_info=True)
        return 0.0


def _mark_ts_segments():
    """this request is answered in mpeg-ts segments (core/player/hls_cast)"""
    from flask import g
    g.ts_segments = True


def _hevc_encoder():
    """(converts to HEVC, keeps 10-bit HDR, the encoder's backend) on this
    server: the GPU in use, tested once (core/player/hwaccel.hevc_support)"""
    from core.player import hwaccel
    from core.player import transcode as T
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return False, False, None
    try:
        enc = hwaccel.enc_for(T.encoder(ffmpeg))
        works, ten = hwaccel.hevc_support(ffmpeg, enc)
    except Exception:  # noqa: BLE001 - can't tell: H.264, as always
        logger.debug("couldn't check the encoder for HEVC", exc_info=True)
        return False, False, None
    return works, ten, enc.key


def _truthy(value) -> bool:
    return str(value or "").lower() in ("1", "true", "yes")


def _requested_out():
    """what a converted picture becomes for this request: ('hevc', shows
    hdr, takes 4K) or None (H.264). playable decides it from what the device
    says it decodes (its hardware ``codecs``, ``dec_h``) and puts it in the
    converter's address as ``vout=hevc`` (and ``hdr=1``, ``vh=1080``), so the
    converter and its HLS segments make what playable promised. an address
    without vout is H.264, as it always was"""
    from flask import has_request_context
    if not has_request_context():
        return None
    if _is_preview():
        return None  # a hero preview is H.264, whatever the device decodes
    said = getattr(g, "video_out", None)
    if said is not None:
        return said if said[0] == "hevc" else None
    if request.args.get("vout") == "hevc":
        return ("hevc", _truthy(request.args.get("hdr")), request.args.get("vh") != "1080")
    return None


def _playable_out():
    """playable's own decision: HEVC for a device whose decoders take it"""
    from core.player import auto_quality as AQ
    caps = AQ.Caps.from_args(request.args)
    # a device that stops at 1080p isn't sent the 4K a conversion could make
    tall = not caps.decode_height or caps.decode_height > 1080 + 40
    return ("hevc", caps.hdr, tall) if "hevc" in caps.codecs else ("h264", False, False)


def _out_query(p) -> str:
    """the converter address's share of the plan: HEVC asked for (and HDR
    shown), so the converter makes what this answer promised"""
    made = getattr(p, "instead", None) or p
    if made is None or getattr(made, "out_codec", "h264") != "hevc":
        return ""
    out = _requested_out()
    return "&vout=hevc" + ("&hdr=1" if out and out[1] else "") + ("" if not out or out[2] else "&vh=1080")


def _pace_key(enc_key, codec, hdr, height):
    from core.player import pace
    return pace.key(enc_key, codec, hdr, height)


def _plan_for(source, quality: str, audio: int = 0, burn=None, delay_ms: int = 0, copyable=None):
    """the plan for this source, held to this request's bitrate limit (the
    admin's remote one, a friend server's share). every converted stream is
    planned here, so none of them (HLS, a seek, the 4k rule) misses it."""
    p = _plan_uncapped(source, quality, audio, burn, delay_ms, copyable)
    cap = _remote_cap_kbps()
    if not cap:
        return p
    from dataclasses import replace

    from core.player import auto_quality as AQ
    if p.copy_video:
        if not _over_limit(source, cap):
            return p if p.instead is None else replace(p, instead=_held_to(p.instead, cap))
        # the file itself is over: converted at the tallest size that fits
        rung = next((q for q, _h, k in AQ.ladder(p.out_codec == "hevc") if k <= cap), "480p")
        p = _plan_uncapped(source, rung, audio, burn, delay_ms, copyable, recode=True)
        p = replace(p, reasons=[*p.reasons, f"kept under {_mbps_text(cap)} Mbps away from home"])
    return _held_to(p, cap)


def _held_to(p, cap: int):
    """a conversion's own bitrate ceiling, lowered to this limit"""
    from dataclasses import replace

    from core.player import hwaccel
    made = hwaccel._cap_bits(p.cap) if p.cap else 0
    if not made or made > cap * 1000:
        # height goes with it: a plan's own ceiling only counts beside its own height
        p = replace(p, out_h=p.height, out_cap=f"{cap}k")
    return p


def _mbps_text(kbps: int) -> str:
    return f"{kbps / 1000:g}"


def _plan_uncapped(source, quality: str, audio: int = 0, burn=None, delay_ms: int = 0, copyable=None,
                   recode: bool = False):
    """the plan for this source on its own merits. a picked audio track other than the first,
    or a subtitle to burn in, reads the file's tracks for the right codec.
    a picture that would be copied is checked first: 10-bit h264 and a
    bitrate over the quality's ceiling are converted."""
    from flask import has_request_context

    from core.player import transcode as T
    from core.video.direct_play import _norm, stream_verdicts
    force_convert = copyable is _NO_COPYABLE or (
        copyable is None and has_request_context() and request.args.get("vcopy") == "0"
    )
    plays = None
    if force_convert:
        copyable = (set(), {"aac"})
    elif copyable is None and has_request_context():
        # a device that declared what it plays (a roku) copies what it
        # decodes: the 4k check, the converter and its seek point all
        # plan the way playable offered
        plays = _declared_plays()
        if plays is not None:
            copyable = (plays[1], plays[2])
            if getattr(g, "ts_segments", False):
                # mpeg-ts segments carry h264 and hevc; an av1 or vp9
                # picture copied into them is a stream a roku can't play,
                # whatever it decodes from a file
                copyable = (plays[1] & TS_VIDEO, plays[2])
        else:
            copyable = _browser_copyable()
            if getattr(g, "ts_segments", False):
                # safari: apple's hls takes only h264 in these pieces, and no
                # opus or flac, whatever it plays from a file
                h264 = set(_VIDEO_ALIASES["h264"])
                copyable = (copyable[0] & h264, copyable[1] & TS_AUDIO) if copyable else (h264, {"aac", "mp3"})
    info = source.private
    audio_codec = info.get("audio_codec")
    audio_channels = info.get("audio_channels")
    burn_dropped = False
    if audio or burn is not None:
        from api.player_tracks import source_tracks
        found = source_tracks(source)
        tracks = found[0]["audio"] if found else []
        if 0 <= audio < len(tracks):
            audio_codec = tracks[audio]["codec"]
            audio_channels = tracks[audio].get("channels") or audio_channels
        if burn is not None and found is not None:
            # a burn names a subtitle by its number among the file's own
            # (a sidecar is never in that count, and only a picture
            # subtitle can be drawn in). anything else — a text subtitle,
            # a sidecar's place in the longer list, a number past the
            # end — makes a filter graph ffmpeg refuses and a stream that
            # never starts: plan without the burn, and say so below
            own = [s for s in found[0].get("subtitles") or [] if not s.get("external")]
            if not (0 <= burn < len(own)) or own[burn].get("kind") != "image":
                burn = None
                burn_dropped = True
    vcodec = info.get("video_codec")
    copy_candidate = (_norm(vcodec) in copyable[0]) if copyable else stream_verdicts(vcodec, None)["video"] == "yes"
    # a file on this box: its facts are fetched for every plan, copied or
    # converted, burned or not — a plan that never sees them never
    # deinterlaces and books a 10-bit picture as 8. a relayed source keeps
    # the old gate, so no plan probes the media server's url fresh when
    # it wouldn't have today
    if source.mode == "file":
        facts = _video_facts(source)
        if not audio_channels:
            from api.player_tracks import source_probe
            probed = source_probe(source)
            aud_list = (probed[0].get("audio") if probed else None) or []
            if 0 <= audio < len(aud_list):
                audio_channels = aud_list[audio].get("channels")
    else:
        facts = _video_facts(source) if copy_candidate and burn is None else {}
    # HEVC out: the device asked for it (through playable) and plays it,
    # and this server's encoder makes it. 4K unless this kind of 4K source
    # was too slow to convert here lately (core/player/pace)
    hevc = ten = False
    uhd, key = True, None
    out = None if force_convert else _requested_out()
    if out is not None and (copyable is None or "hevc" in copyable[0]):
        hevc, ten, enc_key = _hevc_encoder()
        if hevc:
            from core.player import pace
            key = _pace_key(enc_key, vcodec, info.get("dynamic_range"), info.get("height"))
            uhd = out[2] and not pace.too_slow(key)
    # the tone map gate, asked once here so the plan's tonemap means the
    # mapping will really run (has_filter keeps the answer per ffmpeg).
    # no ffmpeg at all: nothing converts anyway, so the plan keeps the
    # story it would tell with one
    ffmpeg = T.ffmpeg_path()
    eff_plays = plays if plays is not None else (_declared_plays() if has_request_context() else None)
    max_ch = _requested_max_audio_channels(eff_plays)
    asked = {"quality": quality, "hdr": info.get("dynamic_range"), "height": info.get("height"),
             "audio": audio, "burn": burn, "delay_ms": delay_ms, "gain": _requested_gain(),
             **_film_sound(source, audio, audio_channels),
             "codec_facts": facts, "copyable": copyable, "hevc": hevc, "ten_bit": ten,
             "show_hdr": bool(out and out[1]), "uhd": uhd, "pace_key": key,
             "can_tonemap": T.can_tonemap(ffmpeg) if ffmpeg else True,
             "can_tonemap_dv5": T.can_tonemap_dv5(ffmpeg) if ffmpeg else True,
             "audio_channels": audio_channels, "max_audio_channels": max_ch}
    from dataclasses import replace
    p = T.plan(vcodec, audio_codec, **asked, recode=recode)
    if hevc and p.copy_video and p.src_codec in _VIDEO_ALIASES["hevc"]:
        p = replace(p, instead=T.plan(vcodec, audio_codec, **asked, recode=True))
    if burn_dropped:
        p = replace(p, reasons=[*p.reasons,
                                "subtitle burn ignored: not an embedded picture subtitle"])
    return p


def _int_arg(name):
    try:
        value = request.args.get(name)
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


def _stream_url(item_type: str, item_id: str, part) -> str:
    url = f"/api/player/stream/{item_type}/{quote(item_id, safe='')}"
    return f"{url}?part={quote(str(part), safe='')}" if part not in (None, "") else url


@bp.route("/api/player/playable/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def playable(item_type, item_id):
    import time

    from core.player.playable import Refused, admit, resolve
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    part = request.args.get("part")
    quality = request.args.get("q") or "original"
    started = time.monotonic()
    # auto: the copy and the quality for this screen and connection
    # (core/player/auto_quality). it may be another library's copy of the
    # same title, so the links below use the row it plays through
    choice = None
    play_id = item_id
    if item_type in VIDEO_TYPES:
        # what a conversion makes for this device: HEVC when it decodes it
        g.video_out = _playable_out()
    try:
        if quality == "auto" and item_type in VIDEO_TYPES:
            # may this profile play it at all, first: nothing about a title
            # (the 4k question included) goes to someone who can't. admit
            # doesn't look for the file, so a copy auto won't pick on a
            # sleeping drive stays asleep
            admit(item_type, item_id)
            choice, asked = _auto_choice(item_type, item_id, part)
            if asked is not None:
                return jsonify({"success": True, "needs_choice": asked})
            quality = choice.quality if choice else "original"
            if choice and choice.version and part in (None, "") and item_type in ("movie", "episode"):
                play_id = str(choice.version.get("item_id") or item_id)
                part = str(choice.version["file_id"]) if choice.version.get("file_id") else part
        elif quality == "auto":
            quality = "original"
        source = resolve(item_type, play_id, part)
    except Refused as e:
        return _refused(e)
    except Exception:  # noqa: BLE001
        logger.exception("playable failed for %s %s", item_type, item_id)
        return jsonify({"success": False, "error": "failed", "message": "Couldn't get that ready to play."}), 500
    item_id = play_id
    if item_type in VIDEO_TYPES:
        refused = _four_k_refused(source, quality, _int_arg("audio") or 0, _int_arg("burn"),
                                  _int_arg("delay") or 0)
        if refused is not None:
            return refused
    plays = _declared_plays() if item_type in VIDEO_TYPES else None
    if plays is not None and isinstance(source.verdict, dict):
        # judged for the device that asked, not a browser (see _declared_plays)
        from dataclasses import replace

        from core.video.direct_play import device_verdict
        source = replace(source, verdict=device_verdict(
            source.verdict, containers=plays[0], video=plays[1], audio=plays[2]))
    out = source.public()
    if choice is not None:
        out["auto"] = choice.public()
    # how long finding the bytes took (a sleeping drive spinning up shows here),
    # and where they come from: this box's disk, or the media server
    out["took_ms"] = round((time.monotonic() - started) * 1000)
    out.setdefault("via", "disk" if source.mode == "file" else source.extra.get("via") or "media server")
    if out["mode"] == "stream":
        out["url"] = _stream_url(item_type, item_id, part if part is not None else source.extra.get("part"))
    if item_type in VIDEO_TYPES:
        plain = dict(out)
        _offer_transcode(out, source, item_type, item_id, part, quality,
                         _int_arg("audio") or 0, _int_arg("burn"), _int_arg("delay") or 0, plays=plays)
        if request.args.get("pick") and out["mode"] == "stream":
            out["pick"] = _follow_pick(out, plain, source, item_type, item_id, part, quality, plays)
        # the badges every player shows with its controls: resolution, hdr,
        # sound, and direct or converted (core/player/quality_badges)
        try:
            from core.player.quality_badges import block as _quality_block
            out["quality"] = _quality_block(source, out, _int_arg("audio") or (out.get("pick") or {}).get("audio") or 0)
        except Exception:  # noqa: BLE001 - no badges: it plays regardless
            logger.debug("quality badges failed", exc_info=True)
    elif item_type == "track" and out["mode"] == "stream":
        _offer_song_conversion(out, source)
    # how loud it is, so the player can level it (null: not known yet)
    if item_type == "track":
        out["loudness"] = _track_loudness(source, bump=True)
        out["audio"] = _song_facts(source)
        # a played song not analysed yet is next for the analysis job
        try:
            from core.analysis.worker import bump as _analysis_bump
            _analysis_bump(source.private.get("track_id"), source.private.get("file_id"))
        except Exception:  # noqa: BLE001 - the song plays regardless
            logger.debug("analysis bump failed", exc_info=True)
    elif item_type in VIDEO_TYPES:
        out["loudness"] = _video_loudness(source)
        if out["loudness"] is None:
            from core.video import loudness as VL
            VL.soon(source)     # a few seconds of reading, for the next time it plays
        # a video someone starts gets its preview thumbnails next (when its
        # library makes them for played videos)
        if source.mode == "file" and source.path:
            try:
                from core.video.preview_thumbs_job import bump as _thumbs_bump
                _thumbs_bump(str(source.path))
            except Exception:  # noqa: BLE001 - it plays regardless
                logger.debug("thumbnail bump failed", exc_info=True)
    if out["mode"] == "stream":
        # each address the answer hands out, signed: the same bytes (or the
        # same conversion), with the scoped, expiring cast token in ?ct= as
        # the credential instead of the caller's long-lived device token. a
        # header-less player (roku's video node: its documented header
        # support is unreliable in practice) plays from these; everyone else
        # keeps using url. url may be the converter's (a file the screen
        # can't play), so stream_url follows it: a signed raw file there
        # would hand roku the very file it can't decode
        for key, signed_key in _SIGNED_KEYS:
            signed = _signed_url(out.get(key), item_type, item_id)
            if signed is not None:
                out[signed_key] = signed
        # the token converter also answers as VOD HLS (/index.m3u8 on the
        # same address): roku's video node can't play the fragmented mp4
        # the converter streams, and plays HLS natively
        out["token_transcode_hls"] = True
        _offer_volume(out, item_type, item_id, part)
    return jsonify({"success": True, **out})


# playable's plain addresses and the signed twin each gets
_SIGNED_KEYS = (
    ("url", "stream_url"),
    ("fallback_url", "stream_fallback_url"),
    ("transcode_url", "stream_transcode_url"),
)
# a plain route and its signed twin (same bytes, the token as the credential)
_SIGNED_ROUTES = (
    ("/api/player/stream/", "/api/player/token-stream/"),
    ("/api/player/transcode/", "/api/player/token-transcode/"),
)


def _offer_volume(out, item_type, item_id, part):
    """how loud this server can make it (&gain= on the converter's HLS), for
    a player that can't turn its own sound up or down. a song or a book gets
    the converter's address too, which it has no other use for"""
    from core.player import transcode as T
    from core.player import volume
    if item_type in SOUND_TYPES and T.ffmpeg_path():
        part_q = f"?part={quote(str(part), safe='')}" if part not in (None, "") else ""
        signed = _signed_url(f"/api/player/transcode/{item_type}/{quote(item_id, safe='')}{part_q}",
                             item_type, item_id)
        if signed is not None:
            out["stream_transcode_url"] = signed
    if out.get("stream_transcode_url"):
        out["gain_max"] = volume.MAX
        # a film's is offered with its conversion (film_sound)
        if item_type == "track":
            # &eq= and &level=1 on the same address
            out["eq_bands"] = list(volume.EQ_BANDS)
            out["levels"] = True


def _signed_url(url, item_type: str, item_id: str):
    """a plain stream or converter address from this playable answer as its
    signed twin: the same path and query on the token route, a cast token
    minted for this profile, this item and the url's own part in ?ct=, and
    the paired device it was minted for (revoking the device ends it).
    None for an address with no signed twin (a media server's own url) and
    for a request with no profile: a token names the profile it plays as,
    and minting one for a default profile would hand out that profile's
    (profile 1 is the admin's) token for whoever asked"""
    from urllib.parse import parse_qsl, urlencode
    pid = getattr(g, "profile_id", None)
    if not pid or not url:
        return None
    path, _, query = str(url).partition("?")
    for plain, signed in _SIGNED_ROUTES:
        if path.startswith(plain):
            path = signed + path[len(plain):]
            break
    else:
        return None
    args = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != "ct"]
    part = next((v for k, v in args if k == "part"), None) or None
    # the visit cap is said only when there is one: everyone else's call is
    # the call it always was
    cap = _share_visit_end(int(pid))
    if cap is None:
        ct = _sign_cast_token(int(pid), item_type, item_id, part, device_id=_request_device_id())
    else:
        ct = _sign_cast_token(int(pid), item_type, item_id, part, device_id=_request_device_id(), expires=cap)
    return path + "?" + urlencode(args + [("ct", ct)], quote_via=quote, safe="")


def _share_visit_end(pid: int):
    """the end of the visit this answer is minted under, when that visit is
    a standing playlist link's: the signed address dies with its own visit,
    not when the last visit the link ever made runs out. None for anyone
    else — a one-time link's visitor included, whose addresses already die
    with the link's one visit — so their tokens keep the plain lifetime"""
    from core.player import share_links
    if share_links.link_id_of(pid) is None:
        return None
    visit = share_links.current()
    if not visit or visit.get("mode") is None or not visit.get("visit_until"):
        return None
    return visit["visit_until"]


def _request_device_id():
    """the paired device this request came from (its token row id), None
    for a browser session"""
    device = getattr(g, "device", None) if getattr(g, "device_auth", False) else None
    try:
        return int(device["id"]) if device and device.get("id") is not None else None
    except (TypeError, ValueError):
        return None


def _song_for_browser(source, mp4=False):
    """a song file a browser can't play as it is (alac, aiff, wma...): its
    conversion (core/player/song_convert). None for everything else, and
    for a song from the media server (not a file here). ``mp4``: flac goes in
    an mp4, for a browser that can't seek in it otherwise"""
    if source.mode != "file" or not source.path:
        return None
    try:
        from core.player import song_convert as SC
        song = SC.look(source.path, mp4)
    except Exception:  # noqa: BLE001 - can't tell: the file as it is, as before
        logger.debug("couldn't check whether %s plays in a browser", source.path, exc_info=True)
        return None
    return song if song.plan.needed else None


def _smaller_song(source, kbps):
    """the copy of a song at ``kbps`` (?kbps=), for a player on a slow or
    metered connection. None: the song as it is, it's no bigger than that,
    or it can't be made here"""
    if not kbps or source.mode != "file" or not source.path:
        return None
    try:
        from core.player import song_convert as SC
        song = SC.look_smaller(source.path, kbps) if SC.available() else None
    except Exception:  # noqa: BLE001 - can't tell: the file as it is
        logger.debug("couldn't look at %s for a smaller copy", source.path, exc_info=True)
        return None
    return song if song and song.plan.needed else None


def _without_kbps():
    """to the same song in its own size. a redirect and not its bytes: a player
    that kept half of one file under this address must never go on in the other"""
    from urllib.parse import urlencode
    return redirect("?" + urlencode([(k, "0" if k == "kbps" else v) for k, v in request.args.items(multi=True)]))


def _mp3_song(source, kbps: int = 0):
    """MP3 copy of a track for clients that only decode MP3/Ogg/WAV (such as
    TimeSync/Godot requesting ``?format=mp3``). None if already native MP3 or
    not a local file."""
    if source.mode != "file" or not source.path:
        return None
    try:
        from core.player import song_convert as SC
        song = SC.look_mp3(source.path, kbps) if SC.available() else None
    except Exception:  # noqa: BLE001 - fall back to native file if check fails
        logger.debug("couldn't plan mp3 conversion for %s", source.path, exc_info=True)
        return None
    return song if song and song.plan.needed else None


def _offer_song_conversion(out, source):
    """a song a browser can't play: the url of its converted copy, started
    now in the background so it's ready (or nearly) when the player asks.
    no ffmpeg: the player says so"""
    from core.player import song_convert as SC
    req_fmt = SC.wanted_format(request)
    if req_fmt == "mp3":
        req_kbps = SC.wanted_kbps(request)
        mp3 = _mp3_song(source, req_kbps)
        if mp3 is not None:
            ready = SC.kick(mp3)
            sep = "&" if "?" in out["url"] else "?"
            out["url"] += f"{sep}format=mp3" + (f"&kbps={mp3.plan.kbps}" if req_kbps else "")
            out["mime"] = mp3.plan.mime
            out["converted"] = mp3.plan.public(ready)
        return
    mp4 = SC.wants_mp4(request)
    song = _song_for_browser(source, mp4)
    small = _smaller_song(source, SC.wanted_kbps(request))
    if small is not None:
        # asked for on a slow connection. it plays in every browser; if it can't be
        # made after all, the same address goes on to what plays without it
        out["smaller"] = {"kbps": small.plan.kbps, "ready": SC.kick(small)}
        out["url"] += ("&" if "?" in out["url"] else "?") + f"kbps={small.plan.kbps}"
        out["mime"] = small.plan.mime
        if song is not None:
            out["url"] += "&convert=1" + ("&flac=mp4" if mp4 else "")
        return
    if song is None:
        return
    if not SC.available():
        if song.plan.optional:
            return
        out["verdict"] = {"verdict": "no", "audio": song.plan.source,
                          "reasons": [f"{song.plan.source} doesn't play in a browser"]}
        out["transcode_unavailable"] = "SoulSync can't find ffmpeg, so it can't convert this song."
        return
    ready = SC.kick(song)
    out["url"] = out["url"] + ("&" if "?" in out["url"] else "?") + "convert=1" + ("&flac=mp4" if mp4 else "")
    out["mime"] = song.plan.mime
    if not song.plan.optional:
        out["converted"] = song.plan.public(ready)
SPEEDTEST_MAX = 8 * 1024 * 1024


@bp.route("/api/player/speedtest", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def speedtest():
    """random bytes (so nothing compresses them) the player times to learn
    its speed to this server: this server's upload and its download together,
    what auto quality is about. at most 8 MB"""
    import os

    from flask import Response
    try:
        size = max(64 * 1024, min(SPEEDTEST_MAX, int(request.args.get("bytes") or 2 * 1024 * 1024)))
    except ValueError:
        size = 2 * 1024 * 1024

    def chunks():
        left = size
        while left > 0:
            n = min(256 * 1024, left)
            yield os.urandom(n)
            left -= n
    resp = Response(chunks(), mimetype="application/octet-stream")
    resp.headers["Content-Length"] = str(size)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Encoding"] = "identity"
    return resp


def _four_k_refused(source, quality, audio=0, burn=None, delay_ms=0):
    """the admin's "never" rule: a 4k picture is never converted, whether
    auto or a quality picked by hand asked for it. the refusal to send, or None"""
    from core.player import auto_quality as AQ
    if (source.private.get("height") or 0) < AQ.FOURK or AQ.policy() != "never":
        return None
    if _plan_for(source, quality, audio, burn, delay_ms).copy_video:
        return None  # the picture is copied as it is: only the sound changes
    return jsonify({"success": False, "error": "no_4k_conversion",
                    "message": "This server doesn't convert 4K video. Play the original, "
                               "or pick another copy."}), 403


def _is_remote_request() -> bool:
    """True when the current request arrived from outside the local LAN
    (public IP, Cloudflare Tunnel, Tailscale tailnet, or Connect port from
    a non-LAN address)."""
    import ipaddress
    from flask import has_request_context
    if not has_request_context():
        return False
    from core.connect.public_url import client_ip, via_cloudflare
    from core.connect.rendezvous import CONNECT_ENVIRON_KEY
    from core.games.stream_network import is_lan_client
    via_cf = via_cloudflare(request.headers)
    if via_cf:
        return True
    ip_text = client_ip(request.remote_addr or "", request.headers)
    if not ip_text:
        return bool(request.environ.get(CONNECT_ENVIRON_KEY))
    return not is_lan_client(ip_text, via_cloudflare=False)


def _remote_cap_kbps() -> int | None:
    """admin's remote stream bitrate ceiling in kbps for this request, or None.
    a friend's server has its own on top (core/friends/sharing.py): the lower wins"""
    from core.friends.sharing import cap_kbps as friend_cap
    caps = [c for c in (friend_cap(), _household_cap_kbps()) if c]
    return min(caps) if caps else None


def _household_cap_kbps() -> int | None:
    if not _is_remote_request():
        return None
    from core.player import hwaccel
    return hwaccel.remote_cap_kbps()


def _source_bitrate_kbps(source) -> int | None:
    """best-effort bitrate of ``source`` (kbps) from probed facts or file size/duration"""
    br = (source.private or {}).get("video_bitrate_kbps")
    if br and int(br) > 0:
        return int(br)
    f = (source.extra or {}).get("file") or {}
    size = f.get("size_bytes")
    secs = f.get("runtime_seconds") or source.duration
    if size and secs and float(secs) > 0:
        return int(int(size) * 8 / float(secs) / 1000)
    return None


def _auto_choice(item_type, item_id, part):
    """(the choice, None), or (None, the question) when converting a 4k file
    needs the person's word first (player.transcode_4k: ask) or isn't allowed"""
    from core.player import auto_quality as AQ
    from core.player.playable import resolve
    caps = AQ.Caps.from_args(request.args)
    caps.remote_cap_kbps = _remote_cap_kbps()
    versions = []
    if item_type in ("movie", "episode") and part in (None, ""):
        try:
            from api.player_info import visible_versions
            versions = visible_versions(item_type, int(item_id))
            from core.player.share_links import current as share_visit
            if share_visit():
                # a one-time link is for this title's own files, not another library's copy
                versions = [v for v in versions if str(v.get("item_id") or item_id) == str(item_id)]
        except Exception:  # noqa: BLE001 - no list: judge the copy that was clicked
            logger.debug("versions for %s %s failed", item_type, item_id, exc_info=True)
            versions = []
    if not versions:
        # one file (or one picked): judge that file
        src = resolve(item_type, item_id, part)
        f = (src.extra or {}).get("file") or {}
        versions = [{"file_id": src.extra.get("file_id"), "item_id": item_id,
                     "height": src.private.get("height") or _height_of(f.get("resolution")),
                     "video_codec": src.private.get("video_codec"),
                     "audio_codec": src.private.get("audio_codec"),
                     "dynamic_range": src.private.get("dynamic_range"),
                     "size_bytes": f.get("size_bytes"),
                     "runtime_seconds": f.get("runtime_seconds") or src.duration}]
    too_slow = None
    if "hevc" in caps.codecs:
        # a conversion for it is HEVC (up to 4K, HDR kept) when this server makes HEVC
        hevc, ten, enc_key = _hevc_encoder()
        caps.hevc_out, caps.ten_bit_out = hevc, ten
        if hevc:
            from core.player import pace

            def too_slow(v):
                return pace.too_slow(_pace_key(enc_key, v.get("video_codec"), v.get("dynamic_range"),
                                               v.get("height")))
    from core.player import transcode as T
    heard = versions
    if len(versions) > 1 and any(v.get("audio_languages") for v in versions):
        from api.player_tracks import wanted_sound
        heard = AQ.spoken_in(versions, wanted_sound(item_type, item_id))
    how = {"too_slow": too_slow, "sound": bool(T.ffmpeg_path())}
    choice = AQ.choose(heard, caps, **how)
    if len(heard) < len(versions) and choice.converts and choice.big_conversion and AQ.policy() == "never":
        choice = AQ.choose(versions, caps, **how)   # a copy in another language over none at all
    if not (choice.converts and choice.big_conversion):
        return choice, None
    rule = AQ.policy()
    said = request.args.get("confirm4k")
    # never is never: the person's yes doesn't override the admin. ask only
    # asks when the conversion loses something (smaller, or its HDR gone):
    # 4K converted to 4K HEVC with its HDR kept needs no question
    if rule == "allow" or (said == "convert" and rule != "never"):
        return choice, None
    if rule == "ask" and not choice.loses_quality:
        return choice, None
    # Dolby Vision with nothing else in it is converted whatever was picked
    # (its colors are wrong otherwise), so there's no original to try
    dolby_only = AQ.is_dv_only(choice.version.get("dynamic_range")) and not (caps.codecs & {"dv", "dovi"})
    can_try = AQ._norm(choice.version.get("video_codec")) in caps.codecs and not dolby_only
    if said == "original" and can_try:
        return AQ.Choice(choice.version, "original", False, "played as it is, as asked"), None
    options = [] if rule == "never" else ["convert"]
    if can_try:
        options.append("original")
    copy = _copy_offer(item_type, choice.version)
    if copy:
        options.append("get_copy")
    smaller = (choice.out_height or 0) + 40 < (choice.version.get("height") or 0)
    label = choice.quality if smaller or choice.quality != "original" else f"{choice.out_height or 2160}p"
    if rule == "never":
        message = "This server doesn't convert 4K video."
    elif smaller:
        message = (f"This is a 4K file and {choice.why}. Converting it to {label} works the "
                   "server hard while you watch.")
    else:
        message = (f"This is a 4K HDR file and {choice.why}. Converting it keeps 4K but not HDR, and "
                   "works the server hard while you watch.")
    return None, {
        "reason": choice.why, "quality": label, "height": choice.version.get("height"),
        "item_id": choice.version.get("item_id"),
        "options": options, "copy": copy, "never": rule == "never",
        "codec": choice.codec, "hdr": choice.hdr,
        "message": message,
    }


def _height_of(resolution):
    from core.player.versions import _height
    return _height(resolution)


def _copy_offer(item_type, version):
    """a movie in a 4k library can ask for a smaller copy in another movie
    library (#2029), for someone who may download"""
    if item_type != "movie" or not version:
        return None
    try:
        from api.video import get_video_db
        from core.video.libraries import list_libraries
        db = get_video_db()
        # the video library this movie row files into (not the player's
        # browsing group the version list names)
        with db._get_connection() as conn:
            r = conn.execute("SELECT video_library_id FROM movies WHERE id = ?",
                             (int(version.get("item_id") or 0),)).fetchone()
            # every library the movie already has a file in (#2501): no copy
            # is offered in one of those
            try:
                have = {int(x[0]) for x in conn.execute(
                    "SELECT library_id FROM video_title_memberships WHERE kind = 'movie' "
                    "AND title_id = ?", (int(version.get("item_id") or 0),)).fetchall()}
            except Exception:   # noqa: BLE001 - a database from before #2501
                have = set()
        own = r[0] if r else None
        libs = [lib for lib in list_libraries(db)
                if lib["kind"] == "movie" and lib["id"] != own and lib["id"] not in have]
        if own is None:  # in the main library: only another one counts
            libs = [lib for lib in libs if lib.get("builtin") != "main"]
        if not libs:
            return None
        main = next((lib for lib in libs if lib.get("builtin") == "main"), libs[0])
        return {"library_id": main["id"], "library": main["name"]}
    except Exception:  # noqa: BLE001 - no offer, the rest still asks
        return None


def _track_loudness(source, bump=False):
    """a track file's gains and peaks (core/loudness.public), or None. a
    song with none is measured next in the background (bump)"""
    file_id = source.private.get("file_id")
    if file_id is None:
        return None
    try:
        from core import loudness
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            loud = loudness.for_file(conn, file_id, source.path if source.mode == "file" else None)
            if loud is None and bump:
                from core.library2.loudness_worker import bump_track
                bump_track(conn, source.private.get("track_id"), file_id)
        return loud
    except Exception:  # noqa: BLE001 - levelling is a nicety: the song plays regardless
        logger.debug("loudness lookup failed for file %s", file_id, exc_info=True)
        return None


def _song_facts(source):
    """what a song's file is, for the quality shown while it plays. None: the
    library doesn't say (or it's not in it)"""
    file_id = source.private.get("file_id")
    if file_id is None:
        return None
    # Source resolution already fetched these exact columns for this copy.
    # Keep the query for other providers and for a replaced file. The public
    # audio chip normalizes bitrates differently from this wire format.
    facts = source.private.get("song_facts")
    if facts and facts[0] == file_id:
        row = facts[1:]
    else:
        try:
            from database.music_database import get_database
            with get_database()._get_connection() as conn:
                row = conn.execute("SELECT format, bitrate, sample_rate, bit_depth, size, quality_tier"
                                   " FROM lib2_track_files WHERE id = ?", (file_id,)).fetchone()
        except Exception:  # noqa: BLE001 - a nicety: the song plays regardless
            logger.debug("song facts lookup failed for file %s", file_id, exc_info=True)
            return None
    if row is None or not row[0]:
        return None
    return {"format": str(row[0]).upper(), "bitrate_kbps": row[1], "sample_rate": row[2], "bit_depth": row[3],
            "size_bytes": row[4], "quality_tier": row[5], "lossless": str(row[5] or "").startswith("lossless")}


def _video_loudness(source):
    """a video file's measured loudness (core/video/loudness), or None"""
    try:
        from core.video import loudness as VL
        return VL.for_source(source)
    except Exception:  # noqa: BLE001
        logger.debug("video loudness lookup failed", exc_info=True)
        return None


def _follow_pick(out, plain, source, item_type, item_id, part, quality, plays):
    """for a player that starts before it has the tracks (?pick=1): which ones
    are this profile's (core/player/track_choice), or None when nothing has to
    be known yet. a converted stream already has them (``made``); a file that
    plays as it is stays that way, the device turns to the track itself"""
    from api.player_tracks import start_pick
    if _int_arg("audio") is not None or _int_arg("burn") is not None:
        return None     # asked for these, so nothing to pick
    converted = "transcode" in out
    pick = start_pick(item_type, item_id, source, converted)
    if not pick:
        return None
    if pick["burn"] is not None and pick.get("forced") and not converted and not pick.get("by_hand"):
        pick["burn"] = None     # a film that plays as it is isn't converted for a few lines
    audio, burn, delay_ms = pick["audio"], pick["burn"], _int_arg("delay") or 0
    pick["made"] = converted
    pick["burned"] = converted and burn is not None
    if audio or burn is not None:
        made = dict(plain)
        _offer_transcode(made, source, item_type, item_id, part, quality, audio, burn, delay_ms, plays=plays)
        if "film_sound" in made:
            out["film_sound"] = made["film_sound"]      # the speakers of the track that plays
        if converted:
            for key in ("url", "mime", "transcode", "fallback_url", "fallback_transcode"):
                if key in made:
                    out[key] = made[key]
        elif "fallback_url" in out:
            # what it goes to when the device can't play the file after all
            out["fallback_url"] = made["url"]
            if "transcode" in made and "fallback_transcode" in out:
                out["fallback_transcode"] = made["transcode"]
    return pick


def _offer_transcode(out, source, item_type, item_id, part, quality, audio=0, burn=None, delay_ms=0,
                     plays=None):
    """a video a browser can't play as it is, or asked for smaller: the
    converted stream's url, and what's converted (copy what plays, convert
    the rest). no ffmpeg: the player says so, as it did before."""
    from core.player import transcode as T
    from core.player import volume
    from core.player.hwaccel import enc_for
    from core.video import direct_play as DP
    # a device that declared what it plays: the converter copies what it
    # decodes (hevc, ac3 on a roku) and converts only the rest
    copyable = (plays[1], plays[2]) if plays is not None else None
    browser_declared = plays is None and _browser_copyable() is not None
    p = _plan_for(source, quality, audio, burn, delay_ms, copyable=copyable)
    verdict = (source.verdict or {}).get("verdict")
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        if verdict == "no":
            out["transcode_unavailable"] = "SoulSync can't find ffmpeg, so it can't convert this file."
        return
    file_part = source.extra.get("file_id") if part in (None, "") else part
    caps_q = _declared_query(plays) + _browser_caps_query(plays)
    url = _transcode_url(item_type, item_id, file_part, p.quality) + caps_q + _out_query(p)
    pick_q = ""
    if audio:
        pick_q += f"&audio={int(audio)}"
    if p.burn is not None:
        pick_q += f"&burn={int(p.burn)}"
    if p.delay_ms:
        pick_q += f"&delay={p.delay_ms}"
    if p.gain != volume.FULL:
        pick_q += f"&gain={p.gain}"
    if p.even:
        pick_q += f"&even={p.even}"
    if p.voices:
        pick_q += "&voices=1"
    if p.level:
        pick_q += f"&level_db={p.level:g}"
    url += pick_q
    # the converter can even out this film, bring its voices up and level it
    # (&even= &voices= &level=). channels: of the track that plays, null when
    # nobody knows. an older server doesn't say this
    out["film_sound"] = {"channels": p.src_channels}
    # the converter's address for this file, to switch audio track or burn in
    # a subtitle later (the player adds &audio= / &burn= / &t=)
    out["transcode_url"] = (_transcode_url(item_type, item_id, file_part, "original") + caps_q
                            + _out_query(p))

    def _full_convert_fallback():
        fb = _plan_for(source, quality, audio, burn, delay_ms, copyable=_NO_COPYABLE)
        fb_url = _transcode_url(item_type, item_id, file_part, fb.quality) + "&vcopy=0" + pick_q
        return fb_url, fb.public(enc_for(T.encoder(ffmpeg)).label)

    # container check for remux-primary (§1): when the container is the
    # blocker (e.g. .mkv/.avi) and the browser declared a copyable video
    # codec (HEVC/AV1/VP9/H.264), skip the doomed direct attempt — serve the
    # remux as url and a guaranteed H.264+AAC convert plan as fallback_url.
    ext = (source.verdict or {}).get("container") or DP.container_of(source.path)
    container_blocks = bool(ext) and DP.container_verdict(ext) in ("maybe", "no")
    if browser_declared and p.copy_video and container_blocks:
        enc_label = enc_for(T.encoder(ffmpeg)).label
        out["url"] = url
        out["mime"] = T.MIME
        out["transcode"] = p.public(enc_label)
        fb_url, fb_pub = _full_convert_fallback()
        out["fallback_url"] = fb_url
        out["fallback_transcode"] = fb_pub
        return

    # only a file a browser can't play, or a smaller quality asked for, is
    # converted. a 'maybe' plays as it is, with the converted stream named as
    # the fallback the player switches to if the browser can't after all.
    # another audio track, pictures drawn in, audio sync, a volume, or deep H.264
    # (Hi10P/4:2:2/4:4:4, which browsers play as a black screen without an
    # error event): always the converter
    if (verdict != "no" and quality == "original" and p.quality == "original" and not audio and p.burn is None
            and not p.delay_ms and not T.shaped(p) and not p.deep
            and not _over_limit(source, _remote_cap_kbps())):
        if browser_declared and p.copy_video and verdict == "maybe":
            fb_url, fb_pub = _full_convert_fallback()
            out["fallback_url"] = fb_url
            out["fallback_transcode"] = fb_pub
        else:
            out["fallback_url"] = url
        return
    out["url"] = url
    out["mime"] = T.MIME
    out["transcode"] = p.public(enc_for(T.encoder(ffmpeg)).label)
    if browser_declared and p.copy_video:
        fb_url, fb_pub = _full_convert_fallback()
        out["fallback_url"] = fb_url
        out["fallback_transcode"] = fb_pub


@bp.route("/api/player/beatmap/track/<int:track_id>", methods=["GET"])
@requires_any("music.access")
@device_playback
def track_beatmap(track_id):
    """Cached rhythm beatmap (BPM, offset, beat grid, energy sections, and
    3-band onsets) for a music track. Uses the same permission and share-link
    checks as ``/api/player/stream/track/<id>``."""
    from core.player import beatmap as BM
    from core.player.playable import Refused, resolve
    try:
        source = resolve("track", str(track_id))
    except Refused as e:
        return _refused(e)
    except Exception:  # noqa: BLE001
        logger.exception("beatmap resolve failed for track %s", track_id)
        return jsonify({"success": False, "error": "failed"}), 500
    bpm_hint = None
    try:
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            # its tag, else what the song analysis heard
            for sql in ("SELECT bpm FROM lib2_tracks WHERE id = ?",
                        "SELECT bpm FROM lib2_music_analysis WHERE track_id = ? AND error IS NULL"):
                row = conn.execute(sql, (int(track_id),)).fetchone()
                if row and row[0]:
                    bpm_hint = float(row[0])
                    break
    except Exception:  # noqa: BLE001 - it's found in the sound then
        logger.debug("couldn't read the bpm of track %s", track_id, exc_info=True)
    if source.mode == "file" and source.path:
        data = BM.for_file(track_id, source.path, bpm_hint=bpm_hint, duration=source.duration)
    else:
        data = BM.bpm_fallback(track_id, bpm_hint, float(source.duration or 0.0))
    return jsonify({"success": True, **data})


@bp.route("/api/player/stream/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def stream(item_type, item_id):
    from core.player import timings
    from core.player.playable import Refused, resolve
    started = timings.perf_counter()
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    try:
        source = resolve(item_type, item_id, request.args.get("part"))
    except Refused as e:
        return _refused(e)
    except Exception:  # noqa: BLE001
        logger.exception("stream failed for %s %s", item_type, item_id)
        return jsonify({"success": False, "error": "failed"}), 500
    if item_type == "track":
        timings.record("track_resolve", started)
    # the limit is about video; a song is small and goes as it is
    over = _over_friend_cap(source) if item_type != "track" else None
    if over is not None:
        return over
    if item_type in VIDEO_TYPES and source.mode == "file" and not _is_preview():
        _note_served(None, item_type, item_id)
    response = _send_source(item_type, source)
    if item_type == "track":
        timings.record("track_response", started)
    return response


def _over_limit(source, cap) -> bool:
    """is the file itself over this request's bitrate limit. a size nobody
    knows is over a friend's share, and is let through away from home"""
    if not cap:
        return False
    rate = _source_bitrate_kbps(source)
    if rate:
        return rate > cap
    from core.friends.sharing import cap_kbps as friend_cap
    return bool(friend_cap())


def _over_friend_cap(source):
    """a friend's server asking for the file itself when the file is bigger
    than its share allows: playable offered it the converted one, and the raw
    one isn't a way round the limit. an unknown size counts as too big"""
    from core.friends.sharing import cap_kbps as friend_cap
    if not _over_limit(source, friend_cap()):
        return None
    return jsonify({"success": False, "error": "over_share_limit",
                    "message": "That's bigger than this friend shares. Pick a lower quality."}), 403


def _send_source(item_type, source):
    """an admitted source's bytes: the file with ranges (a song a browser
    can't play comes from its converted copy when ?convert=1 is asked),
    the media server's answer relayed, or a refusal for a source that
    plays from its own address. the stream route and the token-stream
    route serve the same way; they differ only in how the caller was
    let in"""
    from core.player.relay import relay
    if source.mode == "file":
        path, mime = source.path, source.mime
        small = None
        from core.player import song_convert as SC
        if item_type == "track" and SC.wanted_format(request) == "mp3":
            # never the aac copy below, and never the file as it is: whoever
            # asks for an mp3 can't play those
            small = _mp3_song(source, SC.wanted_kbps(request))
            if small is not None:
                try:
                    path, mime = str(SC.ready_path(small)), small.plan.mime
                except SC.Failed as e:
                    return jsonify({"success": False, "error": "convert_failed", "message": str(e)}), 503
            elif not SC.available() and not str(path).lower().endswith(".mp3"):
                return jsonify({"success": False, "error": "convert_failed",
                                "message": "ffmpeg isn't installed on the server"}), 503
        elif item_type == "track" and request.args.get("kbps"):
            small = _smaller_song(source, SC.wanted_kbps(request))
            if small is not None:
                try:
                    path, mime = str(SC.ready_path(small)), small.plan.mime
                except SC.Failed:
                    return _without_kbps()
            elif SC.wanted_kbps(request) and not SC.available():
                return _without_kbps()
        if (item_type == "track" and request.args.get("convert") and small is None
                and not SC.wanted_format(request)):
            # a browser asked: a song it can't play comes from its converted
            # copy, made now if it isn't yet (the player says it's getting it ready)
            song = _song_for_browser(source, SC.wants_mp4(request))
            if song is not None:
                try:
                    path, mime = str(SC.ready_path(song)), song.plan.mime
                except SC.Failed as e:
                    if not song.plan.optional:
                        return jsonify({"success": False, "error": "convert_failed", "message": str(e)}), 503
        try:
            # conditional: Range requests get 206, so the player can seek
            resp = send_file(path, mimetype=mime, conditional=True, as_attachment=False)
            if item_type == "track" and not request.headers.get("Range"):
                # a whole song fetched ahead (the web player's pre-cache) carries
                # its loudness, so it's levelled without asking again, and what
                # it is, so the player can still say so
                from core.loudness import headers as loudness_headers
                resp.headers.update(loudness_headers(_track_loudness(source)))
                facts = _song_facts(source)
                if facts:
                    resp.headers["X-Song-Facts"] = json.dumps(facts, separators=(",", ":"))
                if small is not None:
                    resp.headers["X-Song-Kbps"] = str(small.plan.kbps)
            return resp
        except OSError:
            logger.exception("stream couldn't open %s", source.path)
            return jsonify({"success": False, "error": "no_file", "message": "That file couldn't be opened."}), 404
    if source.mode == "relay":
        return relay(source.url, request.headers.get("Range"), source.mime)
    return jsonify({"success": False, "error": "external", "message": "That plays from its own address."}), 400


_CAST_TOKEN_TTL = 6 * 3600  # 6 hours, scoped to one (profile_id, item_type, item_id)


def _cast_secret() -> bytes:
    import hashlib
    from flask import current_app
    key = current_app.secret_key or "soulsync-cast-fallback"
    if isinstance(key, str):
        key = key.encode("utf-8")
    return hashlib.sha256(b"soulsync:cast-token:v1:" + key).digest()


def _cast_declarations_enabled() -> bool:
    """rollout kill switch for cast receiver capability declarations (§5 fix 3)"""
    from core.player import hwaccel
    return bool(hwaccel.settings().get("cast_declarations", True))


def _parse_cast_declaration(body: dict) -> dict | None:
    """parse optional receiver capability declaration from POST /api/player/cast-token
    (containers, vcodecs/codecs, acodecs, hdr, achan). None when not declared
    or when the cast_declarations kill switch is off."""
    if not isinstance(body, dict) or not _cast_declarations_enabled():
        return None
    raw_c = body.get("containers")
    raw_v = body.get("vcodecs") or body.get("codecs")
    raw_a = body.get("acodecs")
    if not raw_c and not raw_v and not raw_a:
        return None

    def _norm_list(raw):
        if isinstance(raw, str):
            items = [x.strip().lower() for x in raw.split(",") if x.strip()]
        elif isinstance(raw, (list, tuple, set)):
            items = [str(x).strip().lower() for x in raw if str(x).strip()]
        else:
            items = []
        return sorted(set(items))

    from core.player.auto_quality import _norm as _aq_norm
    from core.video.direct_play import _norm
    containers = sorted({c if c.startswith(".") else "." + c for c in _norm_list(raw_c)})
    vcodecs = sorted({_aq_norm(v) for v in _norm_list(raw_v)} | {"h264"})
    acodecs = sorted({_norm(a) for a in _norm_list(raw_a)} | {"aac"})
    hdr = 1 if body.get("hdr") in (True, 1, "1", "true", "yes") else 0
    try:
        achan = max(2, min(6, int(body.get("achan") or 6)))
    except (TypeError, ValueError):
        achan = 6
    return {"c": containers, "v": vcodecs, "a": acodecs, "h": hdr, "ch": achan}


def _sign_cast_token(profile_id: int, item_type: str, item_id: str, part: str | None,
                     device_id: int | None = None, cast_decl: dict | None = None,
                     expires: int | None = None) -> str:
    import base64
    import hashlib
    import hmac
    import json
    import time
    # the token's own end, or sooner when what minted it ends sooner: a
    # share visit's day, said by the caller, never stretches the token
    end = int(time.time()) + _CAST_TOKEN_TTL
    if expires is not None:
        end = min(end, int(expires))
    claims: dict = {
        "p": int(profile_id),
        "t": item_type,
        "i": str(item_id),
        "r": part or "",
        "e": end,
    }
    if device_id is not None:
        # minted for a paired device: it plays only while that device does
        claims["d"] = int(device_id)
    if cast_decl:
        claims["c"] = cast_decl
    payload = json.dumps(claims, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    sig = hmac.new(_cast_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    return f"{b64}.{sig}"


def _verify_cast_token_claims(token: str, item_type: str, item_id: str) -> tuple[int, str | None, dict | None] | None:
    import base64
    import hashlib
    import hmac
    import json
    import time
    if not token or "." not in token:
        return None
    # everything below sits in the one guard: a token is text a stranger
    # typed, and junk on either side of the dot raises before it can be
    # refused (non-ascii in .encode("ascii") and in compare_digest) —
    # every malformed shape must read as "no token", never a 500
    try:
        b64, sig = token.rsplit(".", 1)
        expected = hmac.new(_cast_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected):
            return None
        pad = "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        if int(data.get("e", 0)) < int(time.time()):
            return None
        if data.get("t") != item_type or str(data.get("i")) != str(item_id):
            return None
        pid = int(data["p"])
        part = data.get("r") or None
        if data.get("d") is not None and not _device_still_plays(int(data["d"]), pid):
            return None
        raw_decl = data.get("c")
        cast_decl = raw_decl if isinstance(raw_decl, dict) else None
        return pid, part, cast_decl
    except Exception:  # noqa: BLE001
        return None


def _verify_cast_token(token: str, item_type: str, item_id: str) -> tuple[int, str | None] | None:
    verified = _verify_cast_token_claims(token, item_type, item_id)
    if verified is None:
        return None
    return verified[0], verified[1]


def _device_still_plays(device_id: int, profile_id: int) -> bool:
    """a token minted for a paired device works while that device does:
    not revoked or removed, and still on the profile it was minted for.
    a revoked roku's links stop at once, not six hours later. a lookup
    that fails refuses"""
    import time

    from core.connect import device_tokens as DT
    from database.music_database import get_database
    row = DT.get(get_database(), device_id)
    if DT.state_of(row, time.time()) != DT.LIVE:
        return False
    return int(row.get("profile_id") or 0) == int(profile_id)


def _add_cast_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, HEAD, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Range, Content-Type"
    resp.headers["Access-Control-Expose-Headers"] = "Content-Range, Content-Length, Accept-Ranges"
    return resp


from collections import OrderedDict as _OrderedDict

_CAST_NATIVE_VIDEO_MIMES = {"video/mp4"}
_CAST_PROBE_MAX = 500
_CAST_PROBE_CACHE: _OrderedDict = _OrderedDict()
_CAST_PROBE_LOCK = threading.Lock()


def _cast_probe_put(key, val) -> None:
    from core.player.tracks import _lru_put
    with _CAST_PROBE_LOCK:
        _lru_put(_CAST_PROBE_CACHE, key, val, _CAST_PROBE_MAX)


def _probe_cast_media(source) -> tuple[str, str, float | None]:
    """Return (video_codec, audio_codec, duration_seconds) via ffprobe.

    a probe that taught us something is kept under the file as it is now
    (tracks.file_key: path, size, mtime), the way every other probe cache
    here is keyed — a file replaced at the same path is probed again. a
    probe that taught us nothing (ffprobe failed, timed out, read
    nothing) is not kept at all: kept, one transient hiccup would fix
    this title's cast plan to the fallback until the server restarts."""
    if source.mode != "file" or not source.path:
        v = str((source.private or {}).get("video_codec") or (source.verdict or {}).get("video") or "").lower()
        a = str((source.private or {}).get("audio_codec") or (source.verdict or {}).get("audio") or "").lower()
        return v, a, source.duration
    from core.player import tracks as K
    key = K.file_key(source.path, ("cast", source.path))
    with _CAST_PROBE_LOCK:
        hit = _CAST_PROBE_CACHE.get(key)
        if hit is not None and hasattr(_CAST_PROBE_CACHE, "move_to_end"):
            _CAST_PROBE_CACHE.move_to_end(key)
    if hit is not None:
        return hit
    # if tracks.probe already read this exact file, reuse it instead of
    # spawning a second ffprobe subprocess
    cached_full = K.cached(key)
    if cached_full:
        v_codec = str(((cached_full.get("video") or [{}])[0]).get("codec") or "").lower()
        a_codec = str(((cached_full.get("audio") or [{}])[0]).get("codec") or "").lower()
        fmt_dur = (cached_full.get("format") or {}).get("duration")
        dur = float(fmt_dur) if fmt_dur and float(fmt_dur) > 0 else source.duration
        if v_codec or a_codec or (fmt_dur and float(fmt_dur) > 0):
            _cast_probe_put(key, (v_codec, a_codec, dur))
            return v_codec, a_codec, dur
    v_codec, a_codec = "", ""
    dur: float | None = source.duration
    learned = False
    try:
        import json as _json
        import subprocess
        from core.player import transcode as T
        ff = T.ffmpeg_path()
        fp = T.ffprobe_for(ff) if ff else None
        if fp:
            out = subprocess.check_output(
                [
                    fp, "-v", "error",
                    "-show_entries",
                    "format=duration:stream=codec_type,codec_name:stream_disposition=attached_pic",
                    "-of", "json",
                    source.path,
                ],
                text=True, errors="replace",
                timeout=8,
            )
            data = _json.loads(out)
            raw_dur = (data.get("format") or {}).get("duration")
            if raw_dur is not None:
                try:
                    d = float(raw_dur)
                    if d > 0:
                        dur = d
                        learned = True
                except (TypeError, ValueError):
                    pass
            for st in data.get("streams") or []:
                ctype = str(st.get("codec_type") or "").lower()
                cname = str(st.get("codec_name") or "").lower()
                if ctype == "video" and not v_codec and not (st.get("disposition") or {}).get("attached_pic"):
                    v_codec = cname
                elif ctype == "audio" and not a_codec:
                    a_codec = cname
            learned = learned or bool(v_codec or a_codec)
    except Exception as exc:  # noqa: BLE001
        logger.debug("ffprobe cast media probe failed for %s: %s", source.path, exc)
    if learned:
        _cast_probe_put(key, (v_codec, a_codec, dur))
    return v_codec, a_codec, dur


def _cast_plan(source, *, audio: int = 0, burn=None, delay_ms: int = 0, cast_decl=None):
    """what a chromecast gets: when the sender declared the receiver's
    capabilities in the signed token (and cast_declarations is on), copies
    what the receiver decodes and plans at 'original' with HEVC-out when
    declared; otherwise falls back to CAST_COPYABLE + 1080p 'cast'."""
    from dataclasses import replace
    from flask import has_request_context
    v_codec, a_codec, _ = _probe_cast_media(source)
    private = dict(source.private or {})
    private["video_codec"] = private.get("video_codec") or v_codec
    private["audio_codec"] = private.get("audio_codec") or a_codec
    eff_decl = cast_decl
    if eff_decl is None and has_request_context():
        eff_decl = getattr(g, "cast_decl", None)
    if eff_decl and _cast_declarations_enabled():
        from core.video.direct_play import _norm
        vids = _expand_fmp4_video(eff_decl.get("v") or ())
        if has_request_context() and getattr(g, "ts_segments", False):
            vids = vids & TS_VIDEO
        auds = {_norm(a) for a in (eff_decl.get("a") or ())} | {"aac"}
        ch = max(2, min(6, int(eff_decl.get("ch") or 6)))
        prev_vout = getattr(g, "video_out", None) if has_request_context() else None
        if has_request_context() and "hevc" in vids:
            g.video_out = ("hevc", bool(eff_decl.get("h")), True)
        try:
            return _plan_for(replace(source, private=private), "original",
                             audio=audio, burn=burn, delay_ms=delay_ms,
                             copyable=(vids, auds, ch))
        finally:
            if has_request_context():
                g.video_out = prev_vout
    return _plan_for(replace(source, private=private), "cast",
                     audio=audio, burn=burn, delay_ms=delay_ms, copyable=CAST_COPYABLE)


def _cast_needs_transcode(item_type: str, source, *, cast_decl=None) -> bool:
    if item_type not in VIDEO_TYPES:
        return False
    from flask import has_request_context
    eff_decl = cast_decl if cast_decl is not None else (getattr(g, "cast_decl", None) if has_request_context() else None)
    mime = (source.mime or "").lower()
    if eff_decl and _cast_declarations_enabled() and eff_decl.get("c"):
        from core.video.direct_play import container_of
        ext = (source.verdict or {}).get("container") or container_of(source.path)
        if ext and ext not in set(eff_decl["c"]):
            return True
    elif mime not in _CAST_NATIVE_VIDEO_MIMES:
        return True
    # Most Chromecasts only decode 8-bit H.264 + AAC/MP3 reliably in MP4; AV1/HEVC/Opus/Hi10P cause
    # black screen or silence unless the sender declared receiver support
    return _cast_plan(source, cast_decl=eff_decl).needed


def _cast_lan_http_origin() -> str | None:
    """Plain HTTP LAN origin (http://<lan_ip>:<http_port>) for Chromecast.

    Chromecast's Chromium engine refuses self-signed HTTPS certs (like SoulSync's
    Connect port 8443), so casting on the same LAN uses SoulSync's plain HTTP
    listener. which address and port: core/player/cast_origin.py (#2536)
    """
    try:
        from core.player.cast_origin import cast_lan_origin
        try:
            from core.settings import config_manager as _cm
            cfg_get = _cm.get
        except Exception:  # noqa: BLE001
            cfg_get = None
        from urllib.parse import urlsplit
        # the host and port the phone reached for this request (the Host
        # header: a docker port mapping shows here, not in request.server)
        host = urlsplit("//" + (request.host or ""))
        try:
            port = host.port
        except ValueError:
            port = None
        return cast_lan_origin(request_host=host.hostname, request_port=port,
                               request_scheme=request.scheme, config_get=cfg_get)
    except Exception:  # noqa: BLE001
        logger.warning("cast: no lan address for the cast device", exc_info=True)
        return None


def _connect_tls_kind() -> str:
    try:
        from core.connect import rendezvous
        return rendezvous.serving_kind()
    except Exception:  # noqa: BLE001
        return ""


def _cast_sound(body: dict, converted: bool) -> str:
    """how films sound on the sender goes along to the tv, as the query of its
    stream ("" for as it is). the converter makes it, so one level for all of
    them only comes with a film that's converted anyway"""
    from core.player import film_sound
    even = film_sound.mode(str(body.get("even") or ""))
    out = f"&even={even}" if even else ""
    if _truthy(body.get("voices")):
        out += "&voices=1"
    if _truthy(body.get("level")) and (out or converted):
        out += "&level=1"
    return out


@bp.route("/api/player/cast-token", methods=["POST"])
@requires_any(*SECTIONS)
@device_playback
def create_cast_token():
    """Mint a short-lived, item-scoped signed stream URL for Chromecast Styled Media Receiver."""
    from core.player.playable import Refused, resolve
    body = request.get_json(silent=True) or {}
    item_type = str(body.get("item_type") or "").strip()
    item_id = str(body.get("item_id") or "").strip()
    part = body.get("part")
    part_str = str(part) if part not in (None, "") else None
    if not item_type or not item_id:
        return jsonify({"success": False, "error": "item_type and item_id required"}), 400
    try:
        source = resolve(item_type, item_id, part_str)
    except Refused as e:
        return _refused(e)
    except Exception:  # noqa: BLE001
        logger.exception("cast-token resolve failed for %s %s", item_type, item_id)
        return jsonify({"success": False, "error": "failed"}), 500
    pid = getattr(g, "profile_id", None)
    if not pid:
        # a cast token names the profile it plays as: with none on the
        # request there is nobody to mint for, and defaulting to profile 1
        # would hand out the admin's token. refuse, the way resolve does
        return jsonify({"success": False, "error": "no_profile",
                        "message": "Pick a profile first."}), 401
    pid = int(pid)
    cast_decl = _parse_cast_declaration(body)
    ct = _sign_cast_token(pid, item_type, item_id, part_str, cast_decl=cast_decl)
    lan_origin = _cast_lan_http_origin()
    _, _, dur_sec = _probe_cast_media(source)
    if body.get("audio") not in (None, ""):
        pick_audio = int(body["audio"])
    else:
        # nobody picked one: the profile's language, as everywhere
        from api.player_tracks import start_pick
        pick_audio = (start_pick(item_type, item_id, source) or {}).get("audio") or 0 if item_type in VIDEO_TYPES else 0
    pick_burn = int(body["burn"]) if body.get("burn") not in (None, "") else None
    pick_delay = int(body["delay"]) if body.get("delay") not in (None, "") else 0
    needs_tx = (
        bool(pick_audio or pick_burn is not None or pick_delay)
        or _cast_needs_transcode(item_type, source, cast_decl=cast_decl)
    )
    from core.player import transcode as T
    in_pieces = bool(dur_sec and dur_sec > 0 and T.ffmpeg_path())
    sound_qs = _cast_sound(body, needs_tx) if in_pieces and item_type in VIDEO_TYPES else ""
    needs_tx = needs_tx or bool(sound_qs)
    use_hls = needs_tx and in_pieces
    pick_qs = sound_qs
    if pick_audio:
        pick_qs += f"&audio={pick_audio}"
    if pick_burn is not None:
        pick_qs += f"&burn={pick_burn}"
    if pick_delay:
        pick_qs += f"&delay={pick_delay}"
    if use_hls:
        stream_path = f"/api/player/cast-hls/{item_type}/{quote(item_id, safe='')}/index.m3u8?ct={quote(ct, safe='')}{pick_qs}"
        content_type = "application/x-mpegURL"
    else:
        stream_path = f"/api/player/cast-stream/{item_type}/{quote(item_id, safe='')}?ct={quote(ct, safe='')}{pick_qs}"
        content_type = "video/mp4" if needs_tx else (source.mime or "application/octet-stream")
        song = _song_for_browser(source) if item_type == "track" else None
        if song is not None:
            # a chromecast plays flac, aac and mp3, not alac, aiff or wma: it
            # gets the converted copy (a real file, so it seeks as usual).
            # started now so it's likely ready when the cast asks
            from core.player import song_convert as SC
            SC.kick(song)
            content_type = song.plan.mime
    return jsonify({
        "success": True,
        "token": ct,
        "stream_path": stream_path,
        "stream_url": f"{lan_origin}{stream_path}" if lan_origin else None,
        "artwork_base_url": lan_origin,
        "content_type": content_type,
        "duration_ms": int(dur_sec * 1000) if dur_sec and dur_sec > 0 else 0,
        "transcoded": needs_tx,
        "hls": use_hls,
        "expires_in": _CAST_TOKEN_TTL,
        # "local" while the connect port serves the self-signed certificate: a
        # chromecast checks CA trust and can't stream from it, so the app
        # casts from stream_url (the home http origin) instead
        "connect_tls": _connect_tls_kind(),
    })


def _play_as(pid: int, item_type: str, item_id: str) -> bool:
    """the request becomes the token's profile. a friend's visitor (an id
    below zero, core/friends/sharing.py) is in no table: it exists only on the
    friend's own signed request, which already carries what it may do. its
    token is no good without that request, and that request opens no one
    else's token. a one-time link's visitor (core/player/share_links.py) is
    below zero too: its token plays while the link is open."""
    from core.friends import sharing
    from core.player import share_links
    friend = sharing.current()
    if friend is None and share_links.link_id_of(pid) is not None:
        from database.music_database import get_database
        return share_links.play_as(g, get_database(), pid, item_type, item_id)
    if friend is not None or pid < 0:
        return friend is not None and pid == sharing.virtual_id(friend["id"])
    from core import permission_store
    from database.music_database import get_database
    ctx = permission_store.context_for(get_database(), pid)
    g.profile_id = pid
    g.is_admin = bool(ctx.get("is_admin", False))
    g.perms = ctx.get("perms")
    g.perms_source = ctx.get("source", "none")
    return True


def _resolve_cast_source(item_type: str, item_id: str):
    """Verify signed cast token, hydrate profile context, and resolve playable source.

    answers (profile, the token's part, source, error): the part rides
    along because a token is minted per part, and a session keyed without
    it would serve one part's stream for another."""
    verified = _verify_cast_token_claims(request.args.get("ct", ""), item_type, item_id)
    if verified is None:
        return None, None, None, (_add_cast_cors(jsonify({"success": False, "error": "invalid_cast_token"})), 401)
    pid, part, cast_decl = verified
    g.cast_decl = cast_decl
    if not _play_as(pid, item_type, item_id):
        return None, None, None, (_add_cast_cors(jsonify({"success": False, "error": "invalid_cast_token"})), 401)
    from core.player.playable import Refused, resolve
    try:
        source = resolve(item_type, item_id, part)
    except Refused as e:
        return None, None, None, (_add_cast_cors(_refused(e)[0]), e.status)
    except Exception:  # noqa: BLE001
        logger.exception("cast source resolve failed for %s %s", item_type, item_id)
        return None, None, None, (_add_cast_cors(jsonify({"success": False, "error": "failed"})), 500)
    return pid, part, source, None


@bp.route("/api/player/cast-hls/<item_type>/<path:item_id>/index.m3u8", methods=["GET", "OPTIONS"])
@public
def cast_hls_playlist(item_type, item_id):
    """Serve a deterministic VOD HLS playlist with exact duration for Chromecast."""
    if request.method == "OPTIONS":
        return _add_cast_cors(make_response("", 204))
    pid, part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    _, _, dur_sec = _probe_cast_media(source)
    if not dur_sec or dur_sec <= 0:
        return _add_cast_cors(jsonify({"success": False, "error": "unknown_duration"})), 404
    from core.player.hls_cast import render_vod_playlist
    ct = request.args.get("ct", "")
    qs_parts = [f"ct={quote(ct, safe='')}"]
    for key in ("audio", "burn", "delay", "even", "voices"):
        val = request.args.get(key)
        if val not in (None, ""):
            qs_parts.append(f"{key}={quote(str(val), safe='')}")
    sound = _film_sound(source, _int_arg("audio") or 0)
    if sound["level"]:
        qs_parts.append(f"level_db={sound['level']:g}")
    body = render_vod_playlist(dur_sec, query_string="&".join(qs_parts))
    resp = make_response(body, 200)
    resp.headers["Content-Type"] = "application/x-mpegURL"
    resp.headers["Cache-Control"] = "no-store"
    return _add_cast_cors(resp)


def _sound_key(p) -> str:
    """a session's share of its key for a sound that isn't the file's own"""
    return f":{p.even}:{p.voices:d}:{p.level}" if p.even or p.voices or (p.picture and p.level) else ""


@bp.route("/api/player/cast-hls/<item_type>/<path:item_id>/seg/<int:seg_idx>.ts", methods=["GET", "OPTIONS"])
@public
def cast_hls_segment(item_type, item_id, seg_idx):
    """Serve one 6-second MPEG-TS segment from a rolling ffmpeg HLS session."""
    if request.method == "OPTIONS":
        return _add_cast_cors(make_response("", 204))
    if seg_idx < 0:
        return _add_cast_cors(jsonify({"success": False, "error": "bad_segment"})), 400
    pid, part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    from core.player import hls_cast as H
    from core.player import transcode as T
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return _add_cast_cors(jsonify({"success": False, "error": "no_ffmpeg"})), 503
    _mark_ts_segments()
    audio = _int_arg("audio") or 0
    burn = _int_arg("burn")
    delay = _int_arg("delay") or 0
    p = _cast_plan(source, audio=audio, burn=burn, delay_ms=delay)
    origin = source.path if source.mode == "file" else source.url
    # the token's part, output codec/hdr, and validated picks are all in the key
    # (mirroring token-hls), so part 2 or a track switch never collides with part 1
    out_key = f"{p.out_codec}:{'hdr' if p.keep_hdr else 'sdr'}"
    prefix = f"cast-hls:{pid}:{item_type}:{item_id}:"
    session_key = f"{prefix}{part or ''}:{out_key}:{p.gain}:{audio}:{p.burn}:{p.delay_ms}{_sound_key(p)}"
    H.close_others(prefix, session_key)
    kw = dict(
        session_key=session_key,
        seg_idx=seg_idx,
        ffmpeg=ffmpeg,
        source_origin=origin,
        plan=p,
        enc=T.encoder(ffmpeg),
        can_tonemap=T.can_tonemap(ffmpeg),
    )
    resp = _send_hls_segment(H, kw, cache_control="public, max-age=300")
    if resp is None:
        return _add_cast_cors(jsonify({"success": False, "error": "segment_unavailable"})), 504
    return _add_cast_cors(resp)


@bp.route("/api/player/cast-stream/<item_type>/<path:item_id>", methods=["GET", "OPTIONS"])
@public
def cast_stream(item_type, item_id):
    """Stream one media item to a Chromecast receiver using a short-lived signed cast token."""
    if request.method == "OPTIONS":
        return _add_cast_cors(make_response("", 204))
    verified = _verify_cast_token(request.args.get("ct", ""), item_type, item_id)
    if verified is None:
        return _add_cast_cors(jsonify({"success": False, "error": "invalid_cast_token"})), 401
    pid, part = verified
    if not _play_as(pid, item_type, item_id):
        return _add_cast_cors(jsonify({"success": False, "error": "invalid_cast_token"})), 401
    from core.player.playable import Refused, resolve
    from core.player.relay import relay
    try:
        source = resolve(item_type, item_id, part)
    except Refused as e:
        return _add_cast_cors(_refused(e)[0]), e.status
    except Exception:  # noqa: BLE001
        logger.exception("cast-stream failed for %s %s", item_type, item_id)
        return _add_cast_cors(jsonify({"success": False, "error": "failed"})), 500
    if _cast_needs_transcode(item_type, source):
        from flask import Response
        from core.player import transcode as T
        ffmpeg = T.ffmpeg_path()
        if ffmpeg:
            try:
                start_sec = max(0.0, float(request.args.get("t") or 0))
            except ValueError:
                start_sec = 0.0
            p = _cast_plan(source)
            origin = source.path if source.mode == "file" else source.url
            job = T.build(ffmpeg, origin, p, start_sec, T.encoder(ffmpeg), T.can_tonemap(ffmpeg))
            try:
                body = T.stream(job, owner=f"cast-{pid}")
            except T.Busy:
                # the raw file is what the cast couldn't play in the first place
                return _add_cast_cors(jsonify({"success": False, "error": "busy",
                                               "message": "The server is converting as many videos as it can."})), 503
            except OSError:
                logger.exception("cast transcode couldn't start for %s %s", item_type, item_id)
                return _add_cast_cors(jsonify({"success": False, "error": "failed"})), 500
            resp = Response(
                body,
                mimetype=T.MIME,
                direct_passthrough=True,
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
            return _add_cast_cors(resp)
    if source.mode == "file":
        path, mime = source.path, source.mime
        song = _song_for_browser(source) if item_type == "track" else None
        if song is not None:
            from core.player import song_convert as SC
            try:
                path, mime = str(SC.ready_path(song)), song.plan.mime
            except SC.Failed as e:
                return _add_cast_cors(jsonify({"success": False, "error": "convert_failed",
                                               "message": str(e)})), 503
        try:
            resp = send_file(path, mimetype=mime, conditional=True, as_attachment=False)
            return _add_cast_cors(resp)
        except OSError:
            return _add_cast_cors(jsonify({"success": False, "error": "no_file"})), 404
    if source.mode == "relay":
        resp = relay(source.url, request.headers.get("Range"), source.mime)
        return _add_cast_cors(resp)
    return _add_cast_cors(jsonify({"success": False, "error": "external"})), 400


@bp.route("/api/player/token-stream/<item_type>/<path:item_id>", methods=["GET"])
@public
def token_stream(item_type, item_id):
    """the plain stream for a player that loads a url and can't send
    headers (roku's video node): the cast token in ?ct= is the
    credential, checked the cast routes' way (signature, expiry, the
    item it was minted for), the profile is the token's, and the item
    is resolved again under it. served exactly as /api/player/stream
    serves it — no cast plan, no conversion of the picture. playable
    mints the token into its stream_url (docs/roku-stream-urls.md)"""
    pid, part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    if item_type in VIDEO_TYPES and source.mode == "file" and not _is_preview():
        _note_served(pid, item_type, item_id)
    return _send_source(item_type, source)


@bp.route("/api/player/transcode/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def transcode(item_type, item_id):
    """a video converted for a browser as it plays: fragmented mp4 from ffmpeg,
    from ``?t=`` seconds (a seek starts a new one). same check as everything
    else; the plan copies what a browser plays and converts the rest."""
    from core.player.playable import Refused, resolve
    if item_type not in VIDEO_TYPES:
        return jsonify({"success": False, "error": "not_video", "message": "Only video is converted."}), 400
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    try:
        source = resolve(item_type, item_id, request.args.get("part"))
    except Refused as e:
        return _refused(e)
    return _send_transcode(item_type, item_id, source)


def _is_preview() -> bool:
    """?preview=1: the tv home's muted hero clip (core/player/hero_preview.py).
    it isn't someone watching, so Server Activity doesn't list it"""
    return request.args.get("preview") == "1"


# a converted hero preview (the apps convert only a Continue Watching
# card's clip, and only when its file doesn't play as it is): light, short,
# and never in anyone's way
PREVIEW_QUALITIES = ("720p", "480p")
PREVIEW_QUALITY = "720p"
PREVIEW_MAX_SECONDS = 60.0


def _preview_quality(quality: str) -> str:
    """a preview converts at 720p at most, whatever it asked"""
    return quality if quality in PREVIEW_QUALITIES else PREVIEW_QUALITY


def _preview_end() -> float | None:
    """?end=: where the clip ends on the item's clock (the plan's clip.end).
    None when it isn't a number"""
    try:
        end = float(request.args.get("end") or "")
    except ValueError:
        return None
    return end if end > 0 else None


def _preview_seconds(start: float) -> float:
    """how long a converted preview runs: to its ?end=, the plan's 30 s when
    it says none, never past PREVIEW_MAX_SECONDS"""
    from core.player.hero_preview import CLIP_SECONDS
    end = _preview_end()
    length = end - start if end is not None and end > start else CLIP_SECONDS
    return min(PREVIEW_MAX_SECONDS, length)


def _preview_refused():
    """a converted preview waits its turn: the art stays while a game streams
    from this server (core/background_work/governor) or every converter slot
    is someone watching. the refusal to send, or None"""
    from core.background_work.governor import games_streaming
    from core.player import hls_cast as H
    from core.player import hwaccel
    from core.player import transcode as T
    reason = None
    try:
        if games_streaming():
            reason = "a game is streaming"
        else:
            watching = max(0, T.slots_in_use() - T.previews_running()) + H.watching_sessions()
            if watching >= hwaccel.settings()["slots"]:
                reason = "every converter slot is in use"
    except Exception:  # noqa: BLE001 - can't tell: the art, not a conversion
        logger.debug("couldn't check the converter for a preview", exc_info=True)
        reason = "the converter couldn't be checked"
    if reason is None:
        return None
    return jsonify({"success": False, "error": "busy", "preview": True,
                    "message": f"No preview now: {reason}."}), 503


def _note_served(pid, item_type, item_id, *, plan=None, quality="original"):
    """what went out, for Server Activity (core/player/served)"""
    try:
        from core.player import served
        if pid is None:
            from core.profile_context import get_current_profile_id
            pid = get_current_profile_id()
        served.note(pid, item_type, item_id, plan=plan, quality=quality)
    except Exception:  # noqa: BLE001 - bookkeeping never stops a stream
        logger.debug("served note failed", exc_info=True)


def _send_transcode(item_type, item_id, source):
    """an admitted video's conversion, as it plays (?t= ?q= ?audio= ?burn=
    ?delay= ?ps=). the transcode route and the token-transcode route
    convert the same way; they differ only in how the caller was let in"""
    from flask import Response

    from core.player import transcode as T
    try:
        start = max(0.0, float(request.args.get("t") or 0))
    except ValueError:
        start = 0.0
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return jsonify({"success": False, "error": "no_ffmpeg",
                        "message": "SoulSync can't find ffmpeg, so it can't convert this file."}), 503
    quality = request.args.get("q") or "original"
    preview = _is_preview()
    duration = None
    if preview:
        # the hero's muted clip: 720p H.264, just the clip, out of the way
        refused = _preview_refused()
        if refused is not None:
            return refused
        quality = _preview_quality(quality)
        duration = _preview_seconds(start)
    refused = _four_k_refused(source, quality, _int_arg("audio") or 0,
                              _int_arg("burn"), _int_arg("delay") or 0)
    if refused is not None:
        return refused
    p = _plan_for(source, quality, _int_arg("audio") or 0, _int_arg("burn"),
                  _int_arg("delay") or 0)
    origin = source.path if source.mode == "file" else source.url
    job = T.build(ffmpeg, origin, p, start, T.encoder(ffmpeg), T.can_tonemap(ffmpeg),
                  duration=duration)
    from flask import g
    if not preview:
        _note_served(getattr(g, "served_pid", None), item_type, item_id, plan=p, quality=quality)
    try:
        body = T.stream(job, owner=_screen(), preview=preview)
    except T.Busy:
        return jsonify({"success": False, "error": "busy",
                        "message": "The server is already converting as many videos as it can. Try again in a moment."}), 503
    except OSError:
        logger.exception("couldn't start ffmpeg for %s %s", item_type, item_id)
        return jsonify({"success": False, "error": "failed", "message": "Couldn't start converting this file."}), 500
    return Response(body, mimetype=T.MIME, direct_passthrough=True,
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _tab() -> str:
    """which player tab is asking (?ps=), or nothing"""
    import re
    ps = request.args.get("ps") or ""
    return ps if re.fullmatch(r"[A-Za-z0-9-]{6,64}", ps) else ""


def _screen():
    """which screen is asking: this profile's player tab (?ps=). its new
    conversion stops its last one"""
    ps = _tab()
    if not ps:
        return None
    from core.profile_context import get_current_profile_id
    return f"{get_current_profile_id()}:{ps}"


@bp.route("/api/player/transcode/<item_type>/<path:item_id>/start", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def transcode_start(item_type, item_id):
    """where a converted stream asked to start at ``?t=`` really starts:
    copying video can only begin at a keyframe, so the player asks first:
    {start} is where the stream begins (its clock), {seek} the ``t`` to
    request so ffmpeg lands exactly there."""
    from core.player.playable import Refused, resolve
    try:
        source = resolve(item_type, item_id, request.args.get("part"))
    except Refused as e:
        return _refused(e)
    return _transcode_start_answer(source)


def _transcode_start_answer(source):
    """{start, seek} for a converted stream asked to start at ?t= (see
    transcode_start)"""
    from core.player import transcode as T
    try:
        t = max(0.0, float(request.args.get("t") or 0))
    except ValueError:
        t = 0.0
    ffmpeg = T.ffmpeg_path()
    p = _plan_for(source, request.args.get("q") or "original", _int_arg("audio") or 0, _int_arg("burn"),
                  _int_arg("delay") or 0)
    if not ffmpeg or not p.copy_video:
        # converting the video starts frame-exact: no snapping needed
        return jsonify({"success": True, "start": t, "seek": t})
    origin = source.path if source.mode == "file" else source.url
    start, seek = T.seek_point(T.ffprobe_for(ffmpeg), origin, t)
    return jsonify({"success": True, "start": start, "seek": seek})


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>", methods=["GET"])
@public
def token_transcode(item_type, item_id):
    """the converted stream for a player that plays from a bare url (roku):
    the cast token in ?ct= is the credential, checked as token-stream checks
    it (signature, expiry, the item, the device it was minted for), the
    profile is the token's and the item is resolved again under it. then
    converted exactly as /api/player/transcode converts. playable signs its
    converter address into stream_url when it converts"""
    if item_type not in VIDEO_TYPES:
        return jsonify({"success": False, "error": "not_video", "message": "Only video is converted."}), 400
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    from flask import g
    g.served_pid = _pid  # the token's profile, for Server Activity
    return _send_transcode(item_type, item_id, source)


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/start", methods=["GET"])
@public
def token_transcode_start(item_type, item_id):
    """transcode_start for the token-transcode route: where a converted
    stream asked to start at ?t= really starts. the same ?ct= as the stream"""
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    return _transcode_start_answer(source)


# the token converter as VOD HLS, for roku: its video node rejects the
# fragmented mp4 the converter streams over plain http ("malformed data")
# and plays HLS natively. the same token, the same plan and picks as the
# converter (?q= ?audio= ?burn= ?delay= ?gain= ?even= ?voices= ?level= and what the device declared),
# cut into the cast route's mpeg-ts segments; the playlist hands every
# segment the request's own query, so the picks reach each one.
# a song or a book answers here as well, for its volume (?gain=)

_HLS_DROP_ARGS = ("t",)
# a song's last moment, too short for a segment of its own: ffmpeg may have
# no sound left to put in one
_SONG_TAIL = 0.15


def _hls_query(drop=(), **more) -> str:
    from urllib.parse import urlencode
    args = [(k, v) for k, v in request.args.items(multi=True) if k not in _HLS_DROP_ARGS and k not in drop]
    args += more.items()
    return urlencode(args, quote_via=quote, safe="")


def _hls_picks():
    quality = request.args.get("q") or "original"
    if _is_preview():
        quality = _preview_quality(quality)
    return (quality, _int_arg("audio") or 0, _int_arg("burn"), _int_arg("delay") or 0)


def _hls_text_subtitles(source) -> list:
    """text subtitles available for HLS renditions (embedded + sidecar), or []"""
    try:
        from api.player_tracks import source_tracks
        found = source_tracks(source)
        subs = (found[0].get("subtitles") if found else None) or []
        return [s for s in subs if s.get("kind") == "text" and s.get("id")]
    except Exception:  # noqa: BLE001
        return []


def _song_playlist(source, item_type, profile_id):
    """a song's or a book's playlist: the whole of it, like a video's. its even
    loudness is worked out here, once: a song measured while it plays would
    change its level in the middle"""
    from core.player.hls_cast import render_vod_playlist, sound_segment_seconds
    seconds = _song_seconds(source)
    if not seconds:
        return jsonify({"success": False, "error": "unknown_duration"}), 404
    level = {}
    if item_type == "track" and _truthy(request.args.get("level")):
        level = {"level_db": _level_for(source, profile_id)}
    resp = make_response(render_vod_playlist(seconds, query_string=_hls_query(("level", "level_db"), **level),
                                             seg_sec=sound_segment_seconds(seconds)), 200)
    resp.headers["Content-Type"] = "application/x-mpegURL"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _song_seconds(source) -> float | None:
    """how long the playlist says a song is"""
    from core.player.hls_cast import sound_segment_seconds
    _, _, seconds = _probe_cast_media(source)
    if not seconds or seconds <= 0:
        return None
    step = sound_segment_seconds(seconds)
    tail = seconds % step
    return round(seconds - tail, 3) if seconds > step and tail < _SONG_TAIL else seconds


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/index.m3u8", methods=["GET"])
@public
def token_transcode_hls(item_type, item_id):
    """the converter's VOD HLS playlist.

    Returns the plain VOD media playlist by default so existing TV/Roku
    clients keep exact behavior. Opt in to the G1 master playlist with
    segmented WebVTT subtitle renditions via ``?subs=1`` (or ``/master.m3u8``).
    Never emits subtitle renditions when ``burn`` is set or on hero previews.
    A song's or a book's is only sound, at the volume asked (``?gain=``)."""
    if item_type not in VIDEO_TYPES + SOUND_TYPES:
        return jsonify({"success": False, "error": "not_video", "message": "Only video is converted."}), 400
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    if item_type in SOUND_TYPES:
        return _song_playlist(source, item_type, _pid)
    _mark_ts_segments()
    if _is_preview():
        refused = _preview_refused()
        if refused is not None:
            return refused
    quality, audio, burn, delay = _hls_picks()
    refused = _four_k_refused(source, quality, audio, burn, delay)
    if refused is not None:
        return refused
    _, _, dur_sec = _probe_cast_media(source)
    if not dur_sec or dur_sec <= 0:
        return jsonify({"success": False, "error": "unknown_duration"}), 404
    from core.player.hls_cast import render_master_playlist, render_vod_playlist
    want_master = (
        _truthy(request.args.get("subs"))
        and not _is_preview()
        and not _truthy(request.args.get("media"))
        and burn is None
    )
    text_subs = _hls_text_subtitles(source) if want_master else []
    if text_subs:
        body = render_master_playlist(
            dur_sec,
            query_string=_film_query(source, audio),
            subtitles=text_subs,
            autoselect=_truthy(request.args.get("autoselect")),
        )
    else:
        body = render_vod_playlist(dur_sec, query_string=_film_query(source, audio))
    resp = make_response(body, 200)
    resp.headers["Content-Type"] = "application/x-mpegURL"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/master.m3u8", methods=["GET"])
@public
def token_transcode_hls_master(item_type, item_id):
    """opt-in HLS master playlist with segmented WebVTT subtitle renditions (G1).
    Omits subtitle renditions when ``burn`` is set or on hero previews."""
    if item_type not in VIDEO_TYPES:
        return jsonify({"success": False, "error": "not_video", "message": "Only video is converted."}), 400
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    _mark_ts_segments()
    if _is_preview():
        refused = _preview_refused()
        if refused is not None:
            return refused
    quality, audio, burn, delay = _hls_picks()
    refused = _four_k_refused(source, quality, audio, burn, delay)
    if refused is not None:
        return refused
    _, _, dur_sec = _probe_cast_media(source)
    if not dur_sec or dur_sec <= 0:
        return jsonify({"success": False, "error": "unknown_duration"}), 404
    from core.player.hls_cast import render_master_playlist
    text_subs = [] if (_is_preview() or burn is not None) else _hls_text_subtitles(source)
    body = render_master_playlist(
        dur_sec,
        query_string=_film_query(source, audio),
        subtitles=text_subs,
        autoselect=_truthy(request.args.get("autoselect")),
    )
    resp = make_response(body, 200)
    resp.headers["Content-Type"] = "application/x-mpegURL"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/media.m3u8", methods=["GET"])
@public
def token_transcode_hls_media(item_type, item_id):
    """video VOD media playlist referenced by the G1 master playlist"""
    if item_type not in VIDEO_TYPES:
        return jsonify({"success": False, "error": "not_video", "message": "Only video is converted."}), 400
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    _mark_ts_segments()
    refused = _four_k_refused(source, *_hls_picks())
    if refused is not None:
        return refused
    _, _, dur_sec = _probe_cast_media(source)
    if not dur_sec or dur_sec <= 0:
        return jsonify({"success": False, "error": "unknown_duration"}), 404
    from core.player.hls_cast import render_vod_playlist
    resp = make_response(render_vod_playlist(dur_sec, query_string=_film_query(source, _hls_picks()[1])), 200)
    resp.headers["Content-Type"] = "application/x-mpegURL"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/sub/<sub_id>/index.m3u8", methods=["GET"])
@public
def token_transcode_hls_sub_playlist(item_type, item_id, sub_id):
    """VOD segmented WebVTT playlist for one text subtitle track (G1)"""
    if item_type not in VIDEO_TYPES:
        return jsonify({"success": False, "error": "not_video"}), 400
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    text_subs = _hls_text_subtitles(source)
    if not any(str(s.get("id")) == str(sub_id) for s in text_subs):
        return jsonify({"success": False, "error": "subtitle_not_found"}), 404
    _, _, dur_sec = _probe_cast_media(source)
    if not dur_sec or dur_sec <= 0:
        return jsonify({"success": False, "error": "unknown_duration"}), 404
    from core.player.hls_cast import render_subtitle_playlist
    resp = make_response(render_subtitle_playlist(dur_sec, query_string=_hls_query()), 200)
    resp.headers["Content-Type"] = "application/x-mpegURL"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/sub/<sub_id>/seg/<int:seg_idx>.vtt", methods=["GET"])
@public
def token_transcode_hls_sub_segment(item_type, item_id, sub_id, seg_idx):
    """One 6-second WebVTT segment with X-TIMESTAMP-MAP cut from cached to_vtt output (G1)"""
    if item_type not in VIDEO_TYPES:
        return jsonify({"success": False, "error": "not_video"}), 400
    if seg_idx < 0:
        return jsonify({"success": False, "error": "bad_segment"}), 400
    _pid, _part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    from api.player_tracks import source_tracks
    from core.player import hls_cast as H
    from core.player import tracks as K
    found = source_tracks(source)
    if not found:
        return jsonify({"success": False, "error": "no_ffmpeg"}), 503
    tracks_dict, origin, ffmpeg, key = found
    sub = next((s for s in (tracks_dict.get("subtitles") or [])
                if str(s.get("id")) == str(sub_id) and s.get("kind") == "text"), None)
    if sub is None:
        return jsonify({"success": False, "error": "subtitle_not_found"}), 404
    try:
        if sub.get("external") and sub.get("path"):
            vtt = K.to_vtt(ffmpeg, str(sub["path"]), None, K.file_key(sub["path"], (key, sub_id)))
        else:
            vtt = K.to_vtt(ffmpeg, origin, int(sub["index"]), key)
    except Exception:  # noqa: BLE001
        logger.debug("HLS subtitle WebVTT build failed for %s %s %s", item_type, item_id, sub_id, exc_info=True)
        return jsonify({"success": False, "error": "subtitle_unavailable"}), 500
    seg_vtt = H.slice_vtt_segment(vtt, seg_idx)
    resp = make_response(seg_vtt, 200)
    resp.headers["Content-Type"] = "text/vtt; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@bp.route("/api/player/token-transcode/<item_type>/<path:item_id>/seg/<int:seg_idx>.ts", methods=["GET"])
@public
def token_transcode_hls_segment(item_type, item_id, seg_idx):
    """one segment of the converter's HLS, converted with the playlist's
    picks. a session is per profile, item, file and picks: a new pick is a
    new session, and the item's other sessions stop"""
    if item_type not in VIDEO_TYPES + SOUND_TYPES:
        return jsonify({"success": False, "error": "not_video", "message": "Only video is converted."}), 400
    if seg_idx < 0:
        return jsonify({"success": False, "error": "bad_segment"}), 400
    pid, part, source, err = _resolve_cast_source(item_type, item_id)
    if err is not None:
        return err
    stopped = _admin_stopped(item_type, item_id)
    if stopped:
        return stopped
    from core.player import hls_cast as H
    from core.player import transcode as T
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return jsonify({"success": False, "error": "no_ffmpeg",
                        "message": "SoulSync can't find ffmpeg, so it can't convert this file."}), 503
    quality, audio, burn, delay = _hls_picks()
    _mark_ts_segments()
    preview = _is_preview()
    preview_end_seg = None
    if preview:
        # the hero's muted clip: up to the segment its ?end= falls in, and
        # not at all while a game streams or every slot is someone watching
        end = _preview_end()
        last = int(end // H.SEGMENT_SECONDS) if end is not None else seg_idx + 5
        if seg_idx > last:
            return jsonify({"success": False, "error": "past_the_clip"}), 404
        refused = _preview_refused()
        if refused is not None:
            return refused
        preview_end_seg = last + 1
    if item_type in SOUND_TYPES:
        p = T.sound_plan(_requested_gain(), _song_seconds(source), **_requested_sound(item_type))
    else:
        refused = _four_k_refused(source, quality, audio, burn, delay)
        if refused is not None:
            return refused
        p = _plan_for(source, quality, audio, burn, delay)
    origin = source.path if source.mode == "file" else source.url
    if preview:
        # a preview's own sessions: the next card's preview ends this one,
        # and Play's real stream (token-hls:) never shares one with it
        prefix = f"token-hls-preview:{pid}:"
    else:
        prefix = f"token-hls:{pid}:{item_type}:{item_id}:"
        if _tab():
            # safari: each tab has its own, and what it watched before stops. two
            # people on one shared link are one profile, and took turns moving
            # the same conversion to their own place in the film
            prefix = f"token-hls:{pid}:tab-{_tab()}:"
    part_key = part or request.args.get("part") or ""
    out_key = f"{p.out_codec}:{'hdr' if p.keep_hdr else 'sdr'}"
    key = (f"{prefix}{item_type}:{item_id}:{part_key}:{quality}:{out_key}:{audio}:{p.burn}:{p.delay_ms}"
           if preview else f"{prefix}{part_key}:{quality}:{out_key}:{p.gain}:{audio}:{p.burn}:{p.delay_ms}"
           + (_sound_key(p) if p.picture else f":{p.eq}:{p.level}" if p.eq or p.level else ""))
    if _tab():
        key += f":{item_type}:{item_id}"
    if request.args.get("vcopy") == "0":
        key += ":whole"   # asked for because the copied picture didn't play
    H.close_others(prefix, key)
    kw = dict(session_key=key, seg_idx=seg_idx, ffmpeg=ffmpeg, source_origin=origin,
              plan=p, enc=T.encoder(ffmpeg), can_tonemap=T.can_tonemap(ffmpeg),
              **({"preview_end_seg": preview_end_seg} if preview else {}))
    try:
        resp = _send_hls_segment(H, kw, cache_control="no-store")
    except H.Busy:
        return jsonify({"success": False, "error": "busy", "preview": True,
                        "message": "No preview now: every converter slot is in use."}), 503
    if resp is None:
        return jsonify({"success": False, "error": "segment_unavailable"}), 504
    if not preview and p.picture:
        _note_served(pid, item_type, item_id, plan=p, quality=quality)
    return resp


def _send_hls_segment(H, kw: dict, *, cache_control: str):
    """Fetch a ready segment Path, open it immediately (retrying once if a
    concurrent cache eviction unlinked it between lookup and open), stream the
    open handle via send_file, and release the session's serving pin on close."""
    session_key = kw["session_key"]
    seg_idx = kw["seg_idx"]
    for _try in range(2):
        seg_path = H.get_segment_path(**kw)
        if seg_path is None:
            return None
        try:
            fp = open(seg_path, "rb")  # noqa: SIM115 - handed to send_file which closes it
        except FileNotFoundError:
            H.release_serving(session_key, seg_idx)
            continue
        except OSError:
            H.release_serving(session_key, seg_idx)
            return None
        resp = send_file(fp, mimetype="video/mp2t", conditional=False, as_attachment=False)
        resp.call_on_close(lambda sk=session_key, si=seg_idx: H.release_serving(sk, si))
        resp.headers["Cache-Control"] = cache_control
        return resp
    return None


# ── converting: the admin's settings and the GPU test ──────────────────

def _converting_status(**more):
    from core.player import hls_cast as H
    from core.player import hwaccel
    from core.player import song_convert as SC
    from core.player import transcode as T
    out = hwaccel.status(T.ffmpeg_path())
    piped = getattr(T._slots, "in_use", None)
    hls = H.transcoding_sessions()  # what takes a slot: not a copied picture or a song
    out["in_use"] = (piped + hls) if isinstance(piped, int) else piped
    out["piped_in_use"] = piped
    out["hls_in_use"] = hls
    try:
        from core.player import pace
        # each kind of 4K source timed converting at 4K, and how fast
        out["pace"] = pace.remembered()
    except Exception:  # noqa: BLE001 - the rest of the settings still show
        logger.debug("conversion pace unreadable", exc_info=True)
    try:
        out["song_cache"] = SC.usage()
    except Exception:  # noqa: BLE001 - the rest of the settings still show
        logger.debug("song cache usage unreadable", exc_info=True)
    try:
        out["segment_cache"] = H.segment_cache_usage()
    except Exception:  # noqa: BLE001 - the rest of the settings still show
        logger.debug("segment cache usage unreadable", exc_info=True)
    return jsonify({"success": True, **out, **more})


@bp.route("/api/player/converting/settings", methods=["GET"])
@admin_only
def converting_settings():
    """slots, GPU mode and device, what's in use, what was tried and why
    anything is off"""
    return _converting_status()


@bp.route("/api/player/converting/settings", methods=["PUT"])
@admin_only
def converting_settings_put():
    from core.player import hwaccel
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not body:
        return jsonify({"success": False, "error": "bad_settings", "message": "expected one or more settings"}), 400
    try:
        video = {
            k: body[k]
            for k in ("slots", "gpu", "device", "four_k", "speed", "segment_cache_gb",
                      "remote_bitrate_mbps", "browser_remux", "hls_throttle", "cast_declarations",
                      "wake_drives")
            if k in body
        }
        if "song_cache_gb" in body:
            from core.player import song_convert as SC
            SC.save_cap_gb(body["song_cache_gb"])
        if video:
            hwaccel.save_settings(video)
    except ValueError as e:
        return jsonify({"success": False, "error": "bad_settings", "message": str(e)}), 400
    return _converting_status()


@bp.route("/api/player/converting/song-cache/clear", methods=["POST"])
@admin_only
def converting_song_cache_clear():
    """every converted song goes; each is made again the next time it plays"""
    from core.player import song_convert as SC
    gone = SC.clear()
    return _converting_status(cleared=gone)


@bp.route("/api/player/converting/segment-cache/clear", methods=["POST"])
@admin_only
def converting_segment_cache_clear():
    """every cached HLS segment goes; re-encoded on next play (§3c)"""
    from core.player import hls_cast as H
    gone = H.clear_segment_cache()
    return _converting_status(cleared=gone)


@bp.route("/api/player/converting/test", methods=["POST"])
@admin_only
def converting_test():
    """find the GPU again (anything marked broken gets another go) and run
    the whole pipeline once on a real clip: decode, scale, encode"""
    from core.player import hwaccel
    from core.player import transcode as T
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return jsonify({"success": False, "error": "no_ffmpeg",
                        "message": "SoulSync can't find ffmpeg, so it can't convert anything."}), 503
    hwaccel.forget()
    from core.player import pace
    pace.forget()  # every kind of 4K source gets another go at 4K
    enc = hwaccel.detect(ffmpeg)
    try:
        result = hwaccel.full_test(ffmpeg, enc)
        if not result["ok"] and result.get("hw_decode"):
            # decoding on the card failed: decode on the CPU, encode on the card
            hwaccel.mark_failed(ffmpeg, enc, ("h264", 8), result.get("reason") or "", tested=True)
            again = hwaccel.full_test(ffmpeg, enc)
            if again["ok"]:
                result = {**again, "note": "Decoding on the CPU: " + (result.get("reason") or "")}
        if not result["ok"] and enc.key != "cpu":
            # the one-frame test passed but the real pipeline didn't: off until tested again
            reason = result.get("reason") or ""
            hwaccel.mark_failed(ffmpeg, enc, None, reason, tester=lambda *_: (False, reason))
            hwaccel.detect(ffmpeg)
    except Exception as e:  # noqa: BLE001 - a test that can't run says so
        logger.exception("converting test failed to run")
        result = {"ok": False, "reason": str(e)[:200]}
    result["label"] = enc.label
    return _converting_status(test=result)
