"""Soulseek chat API — rooms + private messages, proxied through slskd.

Side-neutral (the Chat page is mounted in BOTH the music and video sidebars),
so paths are absolute /api/chat/* and the blueprint registers with no prefix —
deliberately NOT under /api/video, whose permission gate would 403 music-only
profiles.

Permission model: any signed-in profile can READ (the browser never sees the
slskd API key — everything proxies through here). SENDING speaks as the one
shared Soulseek account, so it's admin-only unless the admin opts members in
via ``soulseek.chat_member_send``.

The community room (``soulseek.chat_room``, default 'SoulSync' — Soulseek room
names are CASE-SENSITIVE and that's the real community room) is auto-joined
on demand: slskd room joins don't survive its restarts, so the room hydrate
re-joins whenever slskd reports us absent — idempotent, one extra call only
when actually needed.
"""

import ipaddress
import json
import math as _math
import os
import re as _re
import time
from urllib.parse import urljoin, urlparse

from flask import Blueprint, g, jsonify, request

from utils.logging_config import get_logger
from core.permissions import requires
from core.chat_i18n import text as _chat_text

logger = get_logger("chat.api")


def _err(key, fallback, **params):
    """An API error in the request's language."""
    return _chat_text("chat.server.errors." + key, fallback, **params)

_MAX_MESSAGE_LEN = 1000
# Preset chat avatars live at webui/static/avatar/1.png .. <AVATAR_COUNT>.png.
# The id is only ever an INDEX into that fixed set — remote input must never
# reach a filesystem path.
AVATAR_COUNT = 244  # 101-244 are the games set. chat.js CHAT_AVATARS must match
# Avatars only their owner may wear. The picker hides them from everyone else,
# but the envelope is client-controlled, so ownership is ALSO enforced on send
# here and on render in chat.js — a forged id can't put someone else's face on
# your name. Keys are avatar ids, values the slskd username (compared casefold).
RESERVED_AVATARS = {100: "boulderbadgedad"}


def _avatar_allowed(av: int, username: str) -> bool:
    """True unless `av` is reserved for someone other than `username`."""
    owner = RESERVED_AVATARS.get(int(av or 0))
    if owner is None:
        return True
    return str(username or "").strip().casefold() == owner
_INGEST_AT: dict = {}      # room -> last full-buffer archive ingest (epoch)
_INGEST_KEY: dict = {}     # room -> last buffer fingerprint (live-tail change tracking)
_SELF = {"name": "", "at": 0.0}   # our slskd username, cached (network call)
_AVAILABLE = {"rooms": None, "at": 0.0}   # /rooms/available cache (big list, 5-min TTL)


def _self_username(client) -> str:
    """Our own Soulseek name, cached — several probes over the network.

    A known name is held for the full TTL; a miss is retried much sooner so an
    slskd that was still logging in resolves on the next page load instead of
    making the user wait out five minutes. Failures keep the last known good
    name rather than blanking it.
    """
    import time as _time
    now = _time.time()
    ttl = 300 if _SELF["name"] else 45
    if _SELF["at"] and now - _SELF["at"] < ttl:
        return _SELF["name"]
    try:
        name = str(_run_async(client.get_soulseek_username()) or "").strip()
    except Exception as e:
        logger.warning(f"Could not resolve our Soulseek username: {e}")
        _SELF.update(at=now)
        return _SELF["name"]
    if name:
        _SELF.update(name=name, at=now)
        return name
    logger.warning("slskd did not report a Soulseek username; self-mention "
                   "highlighting and reserved avatars stay off")
    _SELF.update(at=now)
    return _SELF["name"]

# Host-injected callables (configure() below) — avoids circular imports with
# web_server, same pattern as core/enrichment/api.py.
_client_getter = None      # () -> SoulseekClient | None (configured or None)
_run_async = None          # coroutine -> result (the shared slskd event loop)
_youtube_search = None     # (query, max_results) -> [YouTubeSearchResult] | None
_config_get = None         # (key, default) -> value
_config_set = None         # (key, value) -> None
_db_getter = None          # () -> MusicDatabase (the chat archive lives there)


def configure(*, client_getter, run_async, config_get, config_set=None,
              db_getter=None, youtube_search=None) -> None:
    global _client_getter, _run_async, _config_get, _config_set, _db_getter, \
        _youtube_search
    _client_getter = client_getter
    _run_async = run_async
    _config_get = config_get
    _config_set = config_set
    _db_getter = db_getter
    _youtube_search = youtube_search


def _db():
    try:
        return _db_getter() if _db_getter else None
    except Exception:
        return None


def _client():
    try:
        c = _client_getter() if _client_getter else None
    except Exception:
        return None
    return c if (c is not None and getattr(c, "base_url", None)) else None


def _room_name() -> str:
    try:
        return str(_config_get("soulseek.chat_room", "SoulSync") or "SoulSync")
    except Exception:
        return "SoulSync"


RETENTION_DAYS_DEFAULT = 30
RETENTION_DAYS_MAX = 3650  # ~10 years; beyond that you're archiving, not chatting


def _retention_days(cfg_getter=None) -> int:
    """The configured room-history retention in days, sanitized. 0 = keep
    everything (the 5,000-per-room count cap still bounds disk)."""
    get = cfg_getter or _config_get
    try:
        raw = get("soulseek.chat_history_retention_days", RETENTION_DAYS_DEFAULT)
    except Exception:
        return RETENTION_DAYS_DEFAULT
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return RETENTION_DAYS_DEFAULT
    if days != days:  # NaN
        return RETENTION_DAYS_DEFAULT
    return max(0, min(days, RETENTION_DAYS_MAX))


def _extra_rooms() -> list:
    """Extra Soulseek rooms the admin joined (beyond the community room).
    Persisted in config because slskd forgets its rooms on restart — the
    room hydrate re-joins on demand, same as the home room."""
    try:
        rooms = _config_get("soulseek.chat_rooms", []) or []
    except Exception:
        return []
    out = []
    for r in rooms if isinstance(rooms, list) else []:
        r = str(r or "").strip()
        if r and r != _room_name() and r not in out:
            out.append(r)
    return out


def _resolve_room(requested) -> str | None:
    """Map a client-supplied room name to a room we serve: the home room
    (default) or a joined extra room. Unknown names → None (404) — the API
    never joins arbitrary rooms just because a request named one."""
    requested = str(requested or "").strip()
    if not requested or requested == _room_name():
        return _room_name()
    return requested if requested in _extra_rooms() else None


def _can_send() -> bool:
    if bool(getattr(g, "is_admin", True)):
        return True
    try:
        return bool(_config_get("soulseek.chat_member_send", False))
    except Exception:
        return False


def _can_use_shared_account() -> bool:
    """may this caller read and act as the shared soulseek account (its
    private messages, its notes on users)? the same people who may send as
    it: the admin, and members once the admin turns member sending on."""
    return _can_send()


def _clean_message(payload) -> str | None:
    msg = str((payload or {}).get("message") or "").strip()
    if not msg:
        return None
    return msg[:_MAX_MESSAGE_LEN]


def _flatten_for_wire(msg: str) -> str:
    """Bare text for the Soulseek server. It silently drops any chat message
    that contains a newline (Nicotine+ filters them for the same reason): slskd
    says 201, the echo never comes, and the sender watches their message vanish.
    Only plain room sends and PMs go out bare; an envelope is base64 and has
    no newlines to lose."""
    return str(msg or "").replace("\r", "").replace("\n", " ")


def _ensure_joined(client, room: str) -> bool:
    """True when slskd is in ``room`` (joining now if needed)."""
    joined = _run_async(client.get_joined_rooms())
    if room in (joined or []):
        return True
    ok = _run_async(client.join_room(room))
    if not ok:
        logger.warning("chat: could not join room %r", room)
    return bool(ok)


def _unwrap_room_messages(messages):
    """Decode SoulSync envelopes in a room message list. Envelope messages get
    their text swapped for the payload + rich=True; reply refs are validated
    and attached. REACTION carriers (empty-text envelopes with 're') are
    pulled OUT of the visible list into a {target_key: {emoji: [users]}} map.
    PROTOCOL carriers (envelopes with 'p' — jukebox votes, beacons, pins) are
    pulled out into an event list: machine coordination, never rendered. Most
    are live-only; the Arcade's gm.* carriers are the exception and DO get
    archived (see chat_game_carriers) because a game is durable state that
    happens to travel as messages. Returns (messages, reactions_map,
    protocol_events)."""
    from core import chat_codec
    out = []
    reactions: dict = {}
    protocol: list = []
    for m in (messages or []):
        m = dict(m)
        dec = chat_codec.decode(m.get("message"))
        if dec is not None:
            react = chat_codec.reaction_of(dec)
            if react:
                by_emoji = reactions.setdefault(react["k"], {})
                users = by_emoji.setdefault(react["e"], [])
                u = str(m.get("username") or "")
                if u and u not in users:
                    users.append(u)
                continue                     # carriers never render as messages
            proto = chat_codec.protocol_of(dec)
            if proto:
                protocol.append({"username": str(m.get("username") or ""),
                                 "timestamp": m.get("timestamp"),
                                 "p": proto})
                # PURE carriers (empty text) vanish like reaction carriers.
                # A message with BOTH text and 'p' (piggybacked state, e.g.
                # now-playing) must still render — swallowing it would let
                # any client vanish its own text from SoulSync views.
                if not dec.get("t"):
                    continue
            m["message"] = dec["t"]
            m["rich"] = True
            # Virtual channel tag (Discord-style channels over the one room).
            # Unknown/absent is fine — the client falls back to #general so a
            # message is never invisible.
            _c = dec.get("c")
            if isinstance(_c, str) and _c.strip():
                m["chan"] = _c.strip()[:24]
            # Thread membership: `th` is the parent message key (user|timestamp),
            # `tn` the display name carried so the sidebar still has a title when
            # the parent has scrolled out of the loaded archive.
            # Preset avatar id (webui/static/avatar/<n>.png). Bounded int only —
            # it indexes a fixed set, it is NEVER used to build a path.
            try:
                _av = int(dec.get("av"))
                if 1 <= _av <= AVATAR_COUNT:
                    m["av"] = _av
            except (TypeError, ValueError):
                pass
            # User flair badge ('bg'). badge_of re-validates on receive, so a
            # hostile client can't smuggle a staff word past the send guard —
            # every client folds the same verdict from the same stream.
            _bg = chat_codec.badge_of(dec)
            if _bg:
                m["badge"] = _bg
            _th = dec.get("th")
            if isinstance(_th, str) and _th.strip():
                m["th"] = _th.strip()[:160]
                _tn = dec.get("tn")
                if isinstance(_tn, str) and _tn.strip():
                    m["tn"] = _tn.strip()[:80]
            r = chat_codec.reply_of(dec)
            if r:
                m["reply"] = r
            f = chat_codec.file_of(dec)
            if f:
                m["file"] = f
            np = chat_codec.np_of(dec)
            if np:
                m["np"] = np
            w = chat_codec.want_of(dec)
            if w:
                m["want"] = w
            # A shared overlay template. The definition rides its own envelope
            # key (protocol_of would reject layers-of-objects), and the card
            # carries the asset refs it depends on so the reader is told what
            # will be missing BEFORE they import rather than after.
            ov = chat_codec.overlay_of(dec)
            if ov:
                m["overlay"] = {"n": ov["n"],
                                "layers": len(ov["d"].get("layers") or []),
                                "assets": chat_codec.overlay_assets(ov["d"]),
                                "d": ov["d"]}
            # Edit carrier: the client fold replaces the target's displayed
            # text and keeps the history; the carrier itself stays a real
            # message (Soulseek can't unsend, so hiding it would lie).
            e2 = chat_codec.edit_of(dec)
            if e2:
                m["ed"] = e2
        out.append(m)
    return out, reactions, protocol


def _attach_reactions(messages, reactions) -> list:
    """Stamp aggregated reactions onto their target messages (keyed by
    sender + text-hash — reactions live as long as slskd's room buffer)."""
    if not reactions:
        return messages
    from core import chat_codec
    for m in messages:
        key = chat_codec.react_key(m.get("username"), m.get("message"))
        agg = reactions.get(key)
        if agg:
            m["reactions"] = [{"e": e, "n": len(users), "users": users[:5]}
                              for e, users in agg.items()]
    return messages


def _gif_fetch(url: str, params: dict) -> dict:
    """One seam for the Tenor HTTP call (monkeypatched in tests)."""
    import requests
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    return r.json()


# the radio's library artist, folded across accents. unidecode_lower(name)
# ran python over every artist (1 s on 30k, review 5 W3-TB-4); the indexed
# name_key answers every plain spelling, and only the accented keys, read off
# that index rather than the table, pay for the python fold
_RADIO_ARTIST_SQL = (
    "SELECT spotify_id, musicbrainz_id, external_ids FROM lib2_artists"
    " WHERE name_key = :key"
    " UNION ALL"
    " SELECT spotify_id, musicbrainz_id, external_ids FROM lib2_artists"
    " WHERE id IN (SELECT id FROM lib2_artists"
    "               WHERE name_key GLOB '*[^ -~]*' AND name_key <> :key"
    "                 AND unidecode_lower(name_key) = :folded)")


# the share-from-library search (review 5 W3-TB-1). it ran two correlated
# subqueries and three python folds per track over the whole library before
# its LIMIT: 13.8 s for two letters, 3.5 s for "the". now it picks the 20
# ids first, from the Songs search index, and only those 20 are decorated
_SHARE_ROWS = 20
# a match list this short is ordered in one go
_SHARE_SORT_CAP = 2000
# a broader one walks A to Z this many tracks at a time and stops at 20
_SHARE_WALK_CHUNK = 2000
_SHARE_WALK_CHUNKS = 10


def _share_live_file_sql(alias):
    """A non-deleted file with a path, in the caller's library: another
    profile's own copy is not theirs to share (review 5 W3-TB-2)."""
    from core.library2.sql_util import owner_clause
    return (f"EXISTS (SELECT 1 FROM lib2_track_files lf WHERE lf.track_id = {alias}.id"
            " AND COALESCE(lf.file_state, 'active') <> 'deleted'"
            " AND COALESCE(lf.path, '') <> ''"
            f"{owner_clause(column='lf.owner_profile_id')})")


def _share_search_ids(conn, query):
    """Up to 20 matching track ids with a live file here, A to Z (the Songs
    tab's A-Z key, read off its index). Matches title, track artist or album
    artist, folded the way the Songs search folds them."""
    from core.library2 import song_search
    from core.library2.queries import _fold_sql
    from database.music_database import _library_sort_key_sql

    folded = song_search.fold(query)
    like = song_search.like_pattern(folded)
    live = _share_live_file_sql("t")
    key = _library_sort_key_sql("t.title")

    def ordered(ids):
        return [r[0] for r in conn.execute(
            f"SELECT t.id FROM json_each(:ids) j CROSS JOIN lib2_tracks t ON t.id = j.value"
            f" WHERE {live} ORDER BY {key}, t.id LIMIT {_SHARE_ROWS}",
            {"ids": json.dumps(sorted(set(ids)))})]

    hits = song_search.indexed_ids(conn, folded, limit=_SHARE_SORT_CAP + 1)
    if hits is None:
        # the index is not built yet: fold every track live, ascii in C
        song_search.register_fold(conn)
        return [r[0] for r in conn.execute(
            f"""SELECT t.id FROM lib2_tracks t
                  JOIN lib2_albums al ON al.id = t.album_id
                  LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                 WHERE ({_fold_sql('t.title')} LIKE :like ESCAPE '\\'
                        OR {_fold_sql('t.track_artist')} LIKE :like ESCAPE '\\'
                        OR {_fold_sql('ar.name')} LIKE :like ESCAPE '\\')
                   AND {live}
                 ORDER BY {key}, t.id LIMIT {_SHARE_ROWS}""",
            {"like": like})]
    dirty = song_search.dirty_matches(conn, folded)
    if len(hits) <= _SHARE_SORT_CAP:
        return ordered(hits + dirty)

    # a broad query: its first 20 sit near the top of A to Z, so walk the
    # alpha index a chunk at a time instead of sorting every match
    found = []
    match = song_search.indexed_match_sql("t.id")
    for step in range(_SHARE_WALK_CHUNKS):
        chunk = [r[0] for r in conn.execute(
            f"SELECT t.id FROM lib2_tracks t ORDER BY {key}, t.id LIMIT ? OFFSET ?",
            (_SHARE_WALK_CHUNK, step * _SHARE_WALK_CHUNK))]
        found += [r[0] for r in conn.execute(
            f"""SELECT t.id FROM json_each(:chunk) j
                  CROSS JOIN lib2_tracks t ON t.id = j.value
                 WHERE (t.id IN (SELECT value FROM json_each(:dirty)) OR {match})
                   AND {live}
                 ORDER BY j.key LIMIT {_SHARE_ROWS - len(found)}""",
            {"chunk": json.dumps(chunk), "dirty": json.dumps(dirty), "like": like})]
        if len(found) >= _SHARE_ROWS or len(chunk) < _SHARE_WALK_CHUNK:
            return found
    # many matches but few with a file here (a small own library): sort them all
    return ordered(song_search.indexed_ids(conn, folded) + dirty)


def _share_search_rows(conn, ids):
    """The picked tracks with their file size, credit and album, in order."""
    if not ids:
        return []
    from core.library2.sql_util import owner_clause
    from core.library2.track_files import primary_order
    return conn.execute(
        f"""SELECT t.id, t.title, tf.size,
                  COALESCE(credited.name, album_artist.name, '') AS artist,
                  COALESCE(al.title, '') AS album
             FROM json_each(:ids) j
             CROSS JOIN lib2_tracks t ON t.id = j.value
             LEFT JOIN lib2_albums al ON al.id = t.album_id
             JOIN lib2_track_files tf ON tf.id = (
                  SELECT f.id FROM lib2_track_files f
                   WHERE f.track_id = t.id
                     AND COALESCE(f.file_state, 'active') <> 'deleted'
                     AND COALESCE(f.path, '') <> ''
                     {owner_clause(column='f.owner_profile_id')}
                   ORDER BY {primary_order('f')} LIMIT 1)
             LEFT JOIN lib2_artists album_artist
                    ON album_artist.id = al.primary_artist_id
             LEFT JOIN lib2_artists credited ON credited.id = (
                  SELECT ta.artist_id FROM lib2_track_artists ta
                   WHERE ta.track_id = t.id
                   ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END,
                            ta.position, ta.artist_id LIMIT 1)
            ORDER BY j.key""",
        {"ids": json.dumps(list(ids))}).fetchall()


def _resolve_track_path(db, track_id):
    """A library track's on-disk path. The path lives on the track's primary
    FILE row (ADR-03), not on the track, and it is stored as the MEDIA SERVER
    sees it (e.g. Plex's ``/mnt/musicBackup/...``), which the SoulSync process
    usually can't open directly — so we hand it to the shared library
    resolver, the same one the repair/import flows use. It maps the stored
    path onto SoulSync's actual mounts via ``library.music_paths`` +
    transfer/download roots (suffix-matching). None when unreachable."""
    conn = None
    try:
        from core.library2.track_files import primary_file_row
        conn = db._get_connection()
        # only this library's copy: another profile's own library is not
        # theirs to share (review 5 W3-TB-2)
        row = primary_file_row(conn, int(track_id), scoped=True)
    except Exception:
        return None
    finally:
        if conn:
            conn.close()
    fp = row["path"] if row else None
    if not fp:
        return None
    try:
        from core.settings import config_manager
        from core.library.path_resolver import resolve_library_file_path
        return resolve_library_file_path(str(fp), config_manager=config_manager)
    except Exception:
        logger.debug("chat: library path resolve failed", exc_info=True)
        return None


def _filepost_upload(api_key, name, stream, expiry=None):
    """One seam for the filepost.dev HTTP call (monkeypatched in tests)."""
    import requests
    data = {}
    if expiry:
        data["expires_in"] = expiry
    r = requests.post("https://filepost.dev/v1/upload",
                      headers={"X-API-Key": api_key},
                      files={"file": (name, stream)},
                      data=data, timeout=120)
    r.raise_for_status()
    return r.json()


_AUDIO_EXTS = (".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav",
               ".wma", ".alac", ".aiff", ".ape")


def _is_safe_filepost_url(url: str) -> bool:
    """SSRF guard: only https links on filepost.dev (or a subdomain) may be
    fetched server-side. Everything else is refused before any network call."""
    try:
        from urllib.parse import urlparse
        p = urlparse(str(url or ""))
        host = (p.hostname or "").lower()
        return p.scheme == "https" and (host == "filepost.dev" or host.endswith(".filepost.dev"))
    except Exception:
        return False


def _fetch_url_to_file(url, dest_path, max_bytes):
    """One seam for the file fetch (monkeypatched in tests). Streams the URL
    to a hidden temp file next to dest, enforcing the byte cap mid-stream, then
    atomically renames into place — a partial download is never left where the
    auto-importer would pick it up. Raises on any failure / oversize."""
    import os as _os
    import requests
    tmp = dest_path + ".part"
    got = 0
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                got += len(chunk)
                if got > max_bytes:
                    fh.close()
                    _os.remove(tmp)
                    raise ValueError("file exceeds the size cap")
                fh.write(chunk)
    _os.replace(tmp, dest_path)
    return got


_YT_ID_RE = _re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_URL_RES = (
    _re.compile(r"(?:youtube\.com/watch\?(?:[^#\s]*&)?v=)([A-Za-z0-9_-]{11})"),
    _re.compile(r"(?:youtu\.be/)([A-Za-z0-9_-]{11})"),
    _re.compile(r"(?:youtube\.com/(?:shorts|embed|live)/)([A-Za-z0-9_-]{11})"),
)


def _parse_youtube_id(q: str):
    """Extract an 11-char video id from a URL or a bare id; None otherwise."""
    q = (q or "").strip()
    if _YT_ID_RE.match(q):
        return q
    for rx in _YT_URL_RES:
        m = rx.search(q)
        if m:
            return m.group(1)
    return None


# how many yt-dlp is asked for before the jukebox picks its five. the
# duration gate in search_videos (30 s to 15 min) used to eat most of a
# five-result ask, so the picker showed one or two.
_JUKEBOX_SEARCH_POOL = 15
_JUKEBOX_RESULTS = 5
_JBX_WEAK = _re.compile(r"\b(reaction|reacts?|review|karaoke|tutorial|lesson|how to|"
                        r"explained|interview|podcast|unboxing|trailer|8d audio|slowed|sped up|"
                        r"nightcore)\b", _re.I)
_JBX_STRONG = _re.compile(r"\b(official|audio|visualizer|vevo|topic)\b", _re.I)


def _jukebox_score(v) -> float:
    """a jukebox wants the song, so the ranking says what youtube's order
    doesn't: the artist's own upload or a Topic/VEVO channel first, a
    reaction or a karaoke track last, and views only to break ties."""
    title = str(getattr(v, "title", "") or "")
    channel = str(getattr(v, "channel", "") or "")
    score = 0.0
    if _JBX_STRONG.search(title) or _JBX_STRONG.search(channel):
        score += 3.0
    if channel.lower().endswith(" - topic") or "vevo" in channel.lower():
        score += 2.0
    if _JBX_WEAK.search(title):
        score -= 6.0
    if _re.search(r"\b(cover|remix|live|acoustic)\b", title, _re.I):
        score -= 1.5
    try:
        views = float(getattr(v, "view_count", 0) or 0)
        if views > 0:
            score += min(3.0, _math.log10(views) / 3.0)
    except (TypeError, ValueError):
        pass
    return score


def rank_jukebox_results(found, limit: int = _JUKEBOX_RESULTS) -> list:
    """the best `limit` of what yt-dlp returned, valid ids only, best first,
    ties keeping youtube's order."""
    keep = [v for v in (found or []) if _YT_ID_RE.match(str(getattr(v, "video_id", "") or ""))]
    ranked = sorted(enumerate(keep), key=lambda iv: (-_jukebox_score(iv[1]), iv[0]))
    return [v for _, v in ranked[:limit]]


def _oembed_fetch(video_id):
    """One seam for the keyless YouTube oEmbed lookup (monkeypatched in tests).

    Returns {"title", "author_name"} or raises — never called with an
    unvalidated id (the caller regex-gates it first)."""
    import requests
    r = requests.get(
        "https://www.youtube.com/oembed",
        params={"url": f"https://www.youtube.com/watch?v={video_id}",
                "format": "json"},
        timeout=10)
    r.raise_for_status()
    return r.json()


_LINK_PREVIEW_CACHE: dict[str, tuple[float, dict]] = {}


def _is_safe_preview_url(url: str) -> bool:
    """SSRF guard for chat link preview fetching.

    Only external http/https addresses. Loopback, private IP ranges,
    multicast, and internal hostnames are strictly blocked.
    """
    try:
        p = urlparse(str(url or "").strip())
        if p.scheme not in ("http", "https"):
            return False
        host = (p.hostname or "").lower().strip()
        if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
            return False
        if host.endswith((".local", ".internal", ".lan", ".home", ".corp", ".onion")):
            return False
        # what the name RESOLVES to is what gets fetched. checking only an ip
        # literal let "127.0.0.1.nip.io", "http://2130706433/" and any public
        # name pointed at a lan address straight through
        addrs = _resolve_host(host, p.port or (443 if p.scheme == "https" else 80))
        return bool(addrs) and all(_is_public_ip(a) for a in addrs)
    except Exception:
        return False


def _resolve_host(host: str, port: int) -> list[str]:
    import socket
    return [info[4][0] for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]


def _is_public_ip(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


_PREVIEW_MAX_REDIRECTS = 3
_HEX_COLOR = _re.compile(r"^#[0-9a-fA-F]{3,8}$")


def _preview_get(url: str, headers: dict):
    """GET that re-runs the ssrf guard on every redirect hop. requests follows
    redirects on its own, so a public link that 302s to the router's admin
    page used to be fetched without a second look."""
    import requests
    for _ in range(_PREVIEW_MAX_REDIRECTS + 1):
        if not _is_safe_preview_url(url):
            return None, url
        r = requests.get(url, headers=headers, timeout=4, stream=True, allow_redirects=False)
        if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
            location = r.headers.get("location")
            r.close()
            if not location:
                return None, url
            url = urljoin(url, location)
            continue
        return r, url
    return None, url


def _frameable(headers) -> bool:
    """whether the page lets another site show it in an iframe. most big sites
    refuse, and the iframe still fires onload, so "preview inline" used to open
    a dead box with no fallback."""
    xfo = str(headers.get("x-frame-options") or "").strip().lower()
    if xfo:
        return False
    csp = str(headers.get("content-security-policy") or "").lower()
    for part in csp.split(";"):
        part = part.strip()
        if part.startswith("frame-ancestors"):
            sources = part.split()[1:]
            return "*" in sources
    return True


def _fetch_link_preview(url: str) -> dict | None:
    """Fetch OpenGraph and basic HTML metadata for a URL posted in chat.

    Returns a dict with title, description, image, site_name, domain, theme_color.
    Safe against SSRF and cached in memory.
    """
    now = time.time()
    if url in _LINK_PREVIEW_CACHE:
        cached_time, data = _LINK_PREVIEW_CACHE[url]
        if now - cached_time < 3600:
            return data

    try:
        from bs4 import BeautifulSoup
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36 (compatible; SoulSync/1.0; +https://github.com/Nezreka/SoulSync)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        r, final_url = _preview_get(url, headers)
        if r is None:
            return None
        r.raise_for_status()
        ctype = r.headers.get("content-type", "").lower()
        if "text/html" not in ctype and "xhtml" not in ctype:
            return None

        chunks = []
        total = 0
        for chunk in r.iter_content(chunk_size=8192, decode_unicode=True):
            if chunk:
                chunks.append(chunk)
                total += len(chunk)
                if total > 65536 or "</head>" in chunk.lower():
                    break
        raw_html = "".join(chunks)
        soup = BeautifulSoup(raw_html, "html.parser")

        # Title
        title = ""
        og_title = soup.find("meta", property="og:title") or soup.find("meta", attrs={"name": "twitter:title"})
        if og_title and og_title.get("content"):
            title = str(og_title["content"]).strip()
        elif soup.title and soup.title.string:
            title = str(soup.title.string).strip()

        # Description
        desc = ""
        og_desc = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"name": "twitter:description"})
        if og_desc and og_desc.get("content"):
            desc = str(og_desc["content"]).strip()

        # Image
        img = ""
        og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
        if og_img and og_img.get("content"):
            img = str(og_img["content"]).strip()
            if img and not (img.startswith("http://") or img.startswith("https://")):
                img = urljoin(final_url, img)
            if not img.startswith(("http://", "https://")):
                img = ""

        # Site Name
        site_name = ""
        og_site = soup.find("meta", property="og:site_name")
        if og_site and og_site.get("content"):
            site_name = str(og_site["content"]).strip()

        # Theme color
        theme_color = ""
        tc = soup.find("meta", attrs={"name": "theme-color"})
        if tc and tc.get("content"):
            theme_color = str(tc["content"]).strip()
        # it lands in a style attribute, so anything but a plain hex colour
        # could append its own declarations (position: fixed over the app)
        if not _HEX_COLOR.match(theme_color):
            theme_color = ""

        domain = urlparse(url).hostname or ""

        data = {
            "ok": True,
            "url": url,
            "title": title[:160],
            "description": desc[:300],
            "image": img[:500],
            "site_name": (site_name or domain)[:80],
            "domain": domain,
            "theme_color": theme_color,
            "frameable": _frameable(r.headers),
        }
        if len(_LINK_PREVIEW_CACHE) > 500:
            _LINK_PREVIEW_CACHE.clear()
        _LINK_PREVIEW_CACHE[url] = (now, data)
        return data
    except Exception as e:
        logger.debug(f"chat: link-preview failed for {url}: {e}")
        return None


def create_blueprint() -> Blueprint:
    bp = Blueprint("chat_api", __name__)

    def connection_state(client):
        probe = getattr(client, "get_chat_connection_state", None)
        if not callable(probe):
            return {"connected": True}  # compatibility with injected chat adapters
        try:
            return _run_async(probe(), timeout=5)
        except Exception:
            return {"connected": False, "code": "slskd_unavailable",
                    "error": _err("reachSlskd", "Cannot reach slskd. Check its connection before sending. Your draft is preserved.")}

    @bp.before_request
    def require_soulseek_connection():
        path = request.path
        sends = request.method == "POST" and (path in (
            "/api/chat/room/message", "/api/chat/room/protocol", "/api/chat/room/react",
            "/api/chat/rooms/join") or path.startswith("/api/chat/conversations/"))
        reads = request.method == "GET" and (path == "/api/chat/room" or path.startswith("/api/chat/conversations/"))
        if not (sends or reads) or (sends and not _can_send()):
            return None
        client = _client()
        if client is None:
            return None  # route retains its existing not-configured response
        state = connection_state(client)
        if not state.get("connected"):
            return jsonify({**state, "can_send": False}), 503
        return None

    # ── Arcade bank (play money) ─────────────────────────────────────────
    # Per profile, local, refilled every local midnight. It is NOT authoritative
    # for anything between players and is not meant to be: a balance only your
    # own machine can see cannot back a bet against somebody else. It exists so
    # the solo games (the slot machine) have stakes, where there is nobody to
    # defraud but yourself.
    _ARCADE_MAX_STAKE = 1000

    @bp.route("/api/chat/arcade/bank", methods=["GET"])
    @requires("chat.use")
    def arcade_bank_get():
        db = _db()
        if db is None:
            return jsonify({"error": _err("databaseUnavailable", "Database unavailable")}), 503
        return jsonify(db.get_arcade_bank(int(getattr(g, "profile_id", 1) or 1)))

    @bp.route("/api/chat/arcade/bank", methods=["POST"])
    @requires("chat.use")
    def arcade_bank_adjust():
        """Stake or collect. Bounded per call so a typo (or a bug) cannot mint
        a fortune in one request; going below zero is refused outright, which
        is the one rule a bank like this can actually enforce."""
        db = _db()
        if db is None:
            return jsonify({"error": _err("databaseUnavailable", "Database unavailable")}), 503
        data = request.json or {}
        try:
            delta = int(data.get("delta"))
        except (TypeError, ValueError, OverflowError):
            return jsonify({"error": _err("deltaWholeNumber", "delta must be a whole number")}), 400
        if abs(delta) > _ARCADE_MAX_STAKE * 100:
            return jsonify({"error": _err("amountOutOfRange", "Amount out of range")}), 400
        out = db.adjust_arcade_bank(int(getattr(g, "profile_id", 1) or 1), delta)
        if out.get("refused"):
            return jsonify(dict(out, error="Not enough in the bank")), 400
        return jsonify(out)

    @bp.route("/api/chat/settings", methods=["GET"])
    @requires("chat.use")
    def chat_settings_get():
        """The chat settings for the cog modal (admin-only — these are
        server-wide). The GIPHY key is never echoed back, only whether one
        is configured."""
        if not bool(getattr(g, "is_admin", True)):
            return jsonify({"error": _err("adminRequired", "Admin access required")}), 403
        def _cfg(key, default):
            try:
                return _config_get(key, default)
            except Exception:
                return default

        return jsonify({
            "room": str(_cfg("soulseek.chat_room", "SoulSync") or "SoulSync"),
            "member_send": bool(_cfg("soulseek.chat_member_send", False)),
            "auto_join": bool(_cfg("soulseek.chat_auto_join", True)),
            "auto_prove": bool(_cfg("soulseek.chat_auto_prove", True)),
            "giphy_key_set": bool(_cfg("soulseek.chat_giphy_key", "")),
            "filepost_key_set": bool(_cfg("soulseek.chat_filepost_key", "")),
            "filepost_expiry": str(_cfg("soulseek.chat_filepost_expiry", "") or ""),
            # Chosen preset avatar (0 = none). Server-side so it follows the
            # account across browsers rather than living in one localStorage.
            "avatar": int(_cfg("soulseek.chat_avatar", 0) or 0),
            # Flair badge shown next to the account's name in the room.
            # Server-side for the same reason as the avatar.
            "badge": str(_cfg("soulseek.chat_badge", "") or ""),
            # Room-history retention, in days (0 = keep everything, up to the
            # 5,000-per-room count cap). Default 30.
            "history_retention_days": _retention_days(_cfg),
        })

    @bp.route("/api/chat/settings", methods=["POST"])
    @requires("chat.use")
    def chat_settings_set():
        if not bool(getattr(g, "is_admin", True)):
            return jsonify({"error": _err("adminRequired", "Admin access required")}), 403
        if _config_set is None:
            return jsonify({"error": _err("settingsNotWired", "settings backend not wired")}), 500
        body = request.get_json(silent=True) or {}
        old_room = _room_name()
        try:
            old_auto_join = bool(_config_get("soulseek.chat_auto_join", True))
        except Exception:
            old_auto_join = True
        if "room" in body:
            room = str(body.get("room") or "").strip()[:64]
            _config_set("soulseek.chat_room", room or "SoulSync")
        for key, cfg in (("member_send", "soulseek.chat_member_send"),
                         ("auto_join", "soulseek.chat_auto_join"),
                         ("auto_prove", "soulseek.chat_auto_prove")):
            if key in body:
                _config_set(cfg, bool(body.get(key)))
        if "avatar" in body:
            try:
                _av = int(body.get("avatar") or 0)
            except (TypeError, ValueError):
                _av = 0
            if not (1 <= _av <= AVATAR_COUNT):
                _av = 0
            elif not _avatar_allowed(_av, _self_username(_client())):
                _av = 0          # reserved for someone else — don't store it
            _config_set("soulseek.chat_avatar", _av)
        if "badge" in body:
            # present = intentional: a value sets it, empty string clears it.
            # badge_of is the same validator the wire uses — a staff word the
            # user typed is refused HERE with the reason, not silently sent
            # as nothing (the send path would 400 on it).
            from core import chat_codec as _cc

            _raw = str(body.get("badge") or "")
            _clean = _cc.badge_of({"bg": _raw}) or ""
            if _raw.strip() and not _clean:
                return jsonify({"error": _err("badgeRefused", 'That badge can\'t be used — keep it short, plain text, and nothing staff-like ("admin", "dev"…) or profane.')}), 400
            _config_set("soulseek.chat_badge", _clean)
        if "history_retention_days" in body:
            try:
                _days = int(body.get("history_retention_days"))
            except (TypeError, ValueError):
                _days = RETENTION_DAYS_DEFAULT
            _days = max(0, min(_days, RETENTION_DAYS_MAX))
            _config_set("soulseek.chat_history_retention_days", _days)
            # the new window applies NOW, not on tomorrow's scheduled sweep —
            # lowering it to 7 days shouldn't leave 30 days of rows overnight
            try:
                _db_inst = _db()
                if _db_inst is not None and _days > 0:
                    _n = _db_inst.prune_chat_messages(_days)
                    if _n:
                        logger.info("chat: retention change pruned %d messages older than %d days", _n, _days)
            except Exception:
                logger.debug("chat: retention prune on save failed", exc_info=True)
        if "giphy_key" in body:
            # present = intentional: a value sets it, empty string clears it
            _config_set("soulseek.chat_giphy_key", str(body.get("giphy_key") or "").strip())
        if "filepost_key" in body:
            _config_set("soulseek.chat_filepost_key", str(body.get("filepost_key") or "").strip())
        if "filepost_expiry" in body:
            exp = str(body.get("filepost_expiry") or "").strip()
            if exp in ("", "24h", "7d", "30d"):
                _config_set("soulseek.chat_filepost_expiry", exp)
        # Renaming the room: walk slskd out of the old one, best-effort —
        # otherwise the account sits in both forever. Same for turning
        # auto-join OFF: an opt-out that leaves you sitting in the room until
        # slskd restarts isn't an opt-out (the page can still join on open).
        new_room = _room_name()
        leave = []
        if new_room != old_room:
            leave.append(old_room)
        if old_auto_join and "auto_join" in body and not bool(body.get("auto_join")):
            leave.append(new_room)
        if leave:
            client = _client()
            if client is not None:
                for r in leave:
                    try:
                        _run_async(client.leave_room(r))
                    except Exception:
                        logger.debug("chat: could not leave room %r", r, exc_info=True)
        return chat_settings_get()

    @bp.route("/api/chat/room/react", methods=["POST"])
    @requires("chat.use")
    def chat_room_react():
        """Send a reaction: an empty-text envelope carrying {re:{k,e}} that
        SoulSync clients aggregate into chips (other clients see line noise).
        No protocol ids → the target key is sender + text-hash; reactions
        can't be un-sent and live as long as slskd's room buffer."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        if not _can_send():
            return jsonify({"error": _err("sendAdminOnly", "Chat sending is admin-only on this server")}), 403
        from core import chat_codec
        body = request.get_json(silent=True) or {}
        target_user = str(body.get("target_user") or "").strip()
        target_text = str(body.get("target_text") or "")
        react = chat_codec.reaction_of({"re": {
            "k": chat_codec.react_key(target_user, target_text) if target_user else "",
            "e": body.get("e")}})
        if not react:
            return jsonify({"error": _err("badReaction", "bad reaction")}), 400
        wrapped = chat_codec.encode("", {"re": react})
        room = _resolve_room(body.get("room"))
        if room is None:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        try:
            if not _ensure_joined(client, room):
                return jsonify({"error": _err("joinRoom", "Could not join room '%s'" % room, room=room)}), 502
            ok = _run_async(client.send_room_message(room, wrapped))
        except Exception as e:
            logger.exception("chat: react send failed")
            return jsonify({"error": str(e)}), 502
        if not ok:
            return jsonify({"error": _err("reactionRejected", "slskd rejected the reaction")}), 502
        return jsonify({"ok": True})

    @bp.route("/api/chat/user/<path:username>", methods=["GET"])
    @requires("chat.use")
    def chat_user_card(username):
        """The user popover: presence + info card from slskd, best-effort
        per field (peers can be offline / refuse info)."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        out = {"username": username}
        try:
            st = _run_async(client.get_user_status(username))
            if isinstance(st, dict):
                out["status"] = st
        except Exception:
            logger.debug("chat: user status failed", exc_info=True)
        try:
            info = _run_async(client.get_user_info(username))
            if isinstance(info, dict):
                # primitives only — no nested blobs to the page
                out["info"] = {k: v for k, v in info.items()
                               if isinstance(v, (str, int, float, bool)) and k != "picture"}
        except Exception:
            logger.debug("chat: user info failed", exc_info=True)
        # OUR history with this peer — the card no other Soulseek client has:
        # download count, success rate, last pull, bytes moved. Plus the local
        # private note. Both best-effort; the card renders without them.
        try:
            db = _db()
            if db is not None:
                out["history"] = db.get_user_download_stats(username)
                # the note is the shared account's, like its private messages
                out["note_editable"] = _can_use_shared_account()
                if out["note_editable"]:
                    out["note"] = db.get_chat_user_note(username)
        except Exception:
            logger.debug("chat: user history/note failed", exc_info=True)
        return jsonify(out)

    @bp.route("/api/chat/user/<path:username>/note", methods=["POST"])
    @requires("chat.use")
    def chat_user_note_set(username):
        """Save the local, private note for a user ('' clears it)."""
        if not _can_use_shared_account():
            return jsonify({"error": _err("notesAdminOnly", "Notes on the shared Soulseek account are the admin's")}), 403
        db = _db()
        if db is None:
            return jsonify({"error": _err("databaseUnavailableLower", "database unavailable")}), 503
        payload = request.get_json(silent=True) or {}
        note = str(payload.get("note") or "")[:2000]
        if not db.set_chat_user_note(username, note):
            return jsonify({"error": _err("saveNoteFailed", "could not save note")}), 500
        return jsonify({"ok": True, "note": note.strip()})

    @bp.route("/api/chat/user/<path:username>/shares", methods=["GET"])
    @requires("chat.use")
    def chat_user_shares(username):
        """Browse a peer's shares: their directory list (names + file counts).
        Files are fetched per-directory — big shares are tens of thousands of
        files and nobody needs them all at once."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        try:
            dirs = _run_async(client.browse_user_shares(username))
        except Exception as e:
            logger.exception("chat: browse failed for %r", username)
            return jsonify({"error": str(e)}), 502
        if dirs is None:
            # Not necessarily "offline": most browse failures are slskd being
            # unable to open a direct/indirect peer connection (NAT/firewall).
            # Retries often succeed once the route is warmed up.
            return jsonify({"error": _err("connectFailed", "Couldn't connect to %s — they may be "
                            "offline, or their client couldn't accept a "
                            "connection. Trying again often works." % username, user=username),
                            "retryable": True}), 502
        return jsonify({"username": username, "directories": dirs})

    @bp.route("/api/chat/user/<path:username>/shares/files", methods=["GET"])
    @requires("chat.use")
    def chat_user_share_files(username):
        """One directory of a peer's share: [{filename, size}]."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        directory = str(request.args.get("dir") or "").strip()
        if not directory:
            return jsonify({"error": _err("dirRequired", "dir required")}), 400
        try:
            files = _run_async(client.browse_user_directory(username, directory))
        except Exception as e:
            logger.exception("chat: directory browse failed for %r", username)
            return jsonify({"error": str(e)}), 502
        if files is None:
            return jsonify({"error": _err("readFolderFailed", "Could not read that folder")}), 502
        out = []
        for f in files:
            if isinstance(f, dict) and f.get("filename"):
                try:
                    size = int(f.get("size") or 0)
                except (TypeError, ValueError):
                    size = 0
                out.append({"filename": str(f["filename"]), "size": size})
        return jsonify({"username": username, "directory": directory, "files": out})

    @bp.route("/api/chat/user/<path:username>/download", methods=["POST"])
    @requires("chat.use")
    def chat_user_download(username):
        """Queue files from a peer's share into the normal slskd download
        pipeline (they land in the downloads folder and import like any other
        grab). Gated on the profile's download permission."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        if not (bool(getattr(g, "is_admin", True)) or bool(getattr(g, "can_download", True))):
            return jsonify({"error": _err("profileCannotDownload", "Your profile can't start downloads")}), 403
        from core.permissions import can, enforcing, refusal
        if enforcing() and not can(None, "music.get", "download"):
            return refusal("music.get")
        files = (request.get_json(silent=True) or {}).get("files")
        if not isinstance(files, list) or not files:
            return jsonify({"error": _err("filesRequired", "files required")}), 400
        files = files[:100]   # one click, one sane batch
        queued = 0
        for f in files:
            if not (isinstance(f, dict) and f.get("filename")):
                continue
            try:
                size = int(f.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            try:
                if _run_async(client.download(username, str(f["filename"]), size)):
                    queued += 1
            except Exception:
                logger.debug("chat: enqueue failed for %r from %r",
                             f.get("filename"), username, exc_info=True)
        if not queued:
            return jsonify({"error": _err("filesAcceptedNone", "slskd accepted none of the files")}), 502
        return jsonify({"ok": True, "queued": queued, "failed": len(files) - queued})

    @bp.route("/api/chat/gifs", methods=["GET"])
    @requires("chat.use")
    def chat_gifs():
        """GIF search (GIPHY — Tenor's API was shut down June 2026), proxied so
        the API key never reaches the browser. Key: ``soulseek.chat_giphy_key``
        (free at developers.giphy.com). Sending a picked GIF is just sending
        its URL — the renderer auto-embeds trusted GIF CDNs."""
        try:
            key = str(_config_get("soulseek.chat_giphy_key", "") or "")
        except Exception:
            key = ""
        if not key:
            return jsonify({"error": _err("giphyKeyMissing", "No GIPHY API key — add soulseek.chat_giphy_key "
                                     "(free at developers.giphy.com) to enable GIF search")}), 503
        q = str(request.args.get("q") or "").strip()[:100]
        if not q:
            return jsonify({"error": _err("emptyQuery", "empty query")}), 400
        try:
            data = _gif_fetch("https://api.giphy.com/v1/gifs/search", {
                "q": q, "api_key": key, "limit": 24, "rating": "pg-13",
            })
        except Exception as e:
            logger.exception("chat: gif search failed")
            return jsonify({"error": str(e)}), 502
        gifs = []
        for res in (data.get("data") or []):
            imgs = res.get("images") or {}
            full = (imgs.get("original") or {}).get("url")
            tiny = ((imgs.get("fixed_width_small") or {}).get("url")
                    or (imgs.get("preview_gif") or {}).get("url") or full)
            if full:
                gifs.append({"url": full, "preview": tiny})
        return jsonify({"gifs": gifs})

    @bp.route("/api/chat/files/library-search", methods=["GET"])
    @requires("chat.use")
    def chat_files_library_search():
        """Pick-a-track-from-your-library search for the share flow: title or
        artist match, only tracks with a stored file path in the caller's
        library, 20 max, A to Z."""
        db = _db()
        if db is None:
            return jsonify({"tracks": []})
        query = str(request.args.get("q") or "").strip()
        if len(query) < 2:
            return jsonify({"tracks": []})
        conn = None
        try:
            from core.library2 import song_search
            conn = db._get_connection()
            ids = _share_search_ids(conn, query)
            rows = _share_search_rows(conn, ids)
            return jsonify({"tracks": [
                {"id": r["id"], "title": r["title"], "artist": r["artist"],
                 "album": r["album"], "size": r["size"]}
                for r in rows]})
        except Exception as e:
            logger.debug("chat: library search failed: %s", e)
            return jsonify({"tracks": []})
        finally:
            if conn:
                conn.close()
            # build the index (or catch it up) for the next keystroke, as
            # opening the Songs tab does
            try:
                song_search.refresh_in_background(db)
            except Exception:  # noqa: BLE001
                logger.debug("chat: song index refresh failed", exc_info=True)

    @bp.route("/api/chat/wanted/resolve-share", methods=["POST"])
    @requires("chat.use")
    def chat_wanted_resolve_share():
        """Look up local library files matching a Wanted/ISO card, computing the
        relative share filenames for Soulseek P2P direct sharing."""
        if not _can_send():
            return jsonify({"error": _err("sendingDisabled", "Sending is disabled for this profile")}), 403

        db = _db()
        if db is None:
            return jsonify({"ok": False, "error": _err("databaseIsUnavailable", "Database is unavailable")}), 503

        payload = request.get_json(silent=True) or {}
        title = str(payload.get("title") or "").strip()
        artist = str(payload.get("artist") or "").strip()
        album = str(payload.get("album") or "").strip()
        req_type = str(payload.get("type") or "album").strip().lower()

        if not title and not artist:
            return jsonify({"ok": False, "error": _err("titleOrArtistRequired", "Title or artist required")}), 400

        # Try to resolve configured slskd share directories
        share_dirs = []
        client = _client()
        if client is not None and _run_async is not None:
            try:
                if hasattr(client, "get_share_directories"):
                    share_dirs = _run_async(client.get_share_directories()) or []
            except Exception as e:
                logger.debug("chat: resolve-share could not get share dirs: %s", e)
                share_dirs = []

        conn = None
        try:
            # Library v2: a track's file is its (scoped) primary file row, its
            # artist the first track credit, else the album's artist. Only rows
            # with a live file can be shared.
            from core.library2.sql_util import owned_sql, scoped_primary_file_join
            track_select = f"""SELECT t.id, t.title, t.track_number, t.duration,
                                     tf.path AS file_path, tf.size AS file_size, tf.bitrate,
                                     COALESCE(credited.name, ar.name, '') as artist,
                                     COALESCE(al.title, '') as album,
                                     al.image_url as album_thumb_url,
                                     ar.image_url as artist_thumb_url
                              FROM lib2_tracks t
                              JOIN lib2_albums al ON al.id = t.album_id
                              JOIN lib2_track_files tf ON {scoped_primary_file_join('t', 'tf')}
                              LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                              LEFT JOIN lib2_artists credited ON credited.id = (
                                   SELECT ta.artist_id FROM lib2_track_artists ta
                                    WHERE ta.track_id = t.id
                                    ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END,
                                             ta.position, ta.artist_id LIMIT 1)
                              WHERE COALESCE(tf.file_state, 'active') = 'active'
                                AND tf.path IS NOT NULL AND tf.path != ''"""
            conn = db._get_connection()
            album_row = None
            tracks_rows = []

            # 1. Match album if requested or if not strictly a single track
            if req_type in ("album", "ep", "single") or not req_type:
                alb_query = title or album
                if alb_query:
                    like_alb = "%" + alb_query.replace("%", "\\%") + "%"
                    like_art = "%" + artist.replace("%", "\\%") + "%" if artist else "%"
                    album_row = conn.execute(
                        f"""SELECT al.id, al.title, al.year, COALESCE(ar.name, '') as artist,
                                  al.image_url AS thumb_url, ar.image_url as artist_thumb_url
                           FROM lib2_albums al
                           LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                           WHERE al.title LIKE ? AND (ar.name LIKE ? OR ? LIKE ('%' || ar.name || '%') OR ? = '%')
                             AND {owned_sql('album', 'al')}
                           ORDER BY CASE WHEN LOWER(al.title) = LOWER(?) THEN 0 ELSE 1 END,
                                    al.id LIMIT 1""",
                        (like_alb, like_art, artist if artist else "%", like_art, alb_query)
                    ).fetchone()

                    # Fall back to album title if artist naming has slight discrepancy
                    if not album_row and artist:
                        album_row = conn.execute(
                            f"""SELECT al.id, al.title, al.year, COALESCE(ar.name, '') as artist,
                                      al.image_url AS thumb_url, ar.image_url as artist_thumb_url
                               FROM lib2_albums al
                               LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                               WHERE al.title LIKE ? AND {owned_sql('album', 'al')}
                               ORDER BY CASE WHEN LOWER(al.title) = LOWER(?) THEN 0 ELSE 1 END,
                                        al.id LIMIT 1""",
                            (like_alb, alb_query)
                        ).fetchone()

                if album_row:
                    tracks_rows = conn.execute(
                        track_select + """
                             AND t.album_id = ?
                           ORDER BY t.track_number, t.id""",
                        (album_row["id"],)
                    ).fetchall()

            # 2. If no album matched or if req_type is 'track', try track search
            if not tracks_rows:
                track_query = title
                like_trk = "%" + track_query.replace("%", "\\%") + "%"
                like_art = "%" + artist.replace("%", "\\%") + "%" if artist else "%"
                tracks_rows = conn.execute(
                    track_select + """
                         AND t.title LIKE ? AND (ar.name LIKE ? OR credited.name LIKE ? OR ? LIKE ('%' || ar.name || '%') OR ? = '%')
                       ORDER BY CASE WHEN LOWER(t.title) = LOWER(?) THEN 0 ELSE 1 END,
                                t.id LIMIT ?""",
                    (like_trk, like_art, like_art, artist if artist else "%", like_art, track_query,
                     1 if req_type == "track" else 50)
                ).fetchall()

                # Fallback to track title alone if artist string differs
                if not tracks_rows and track_query and artist:
                    tracks_rows = conn.execute(
                        track_select + """
                             AND t.title LIKE ?
                           ORDER BY CASE WHEN LOWER(t.title) = LOWER(?) THEN 0 ELSE 1 END,
                                    t.id LIMIT ?""",
                        (like_trk, track_query, 1 if req_type == "track" else 50)
                    ).fetchall()

            if not tracks_rows:
                return jsonify({"ok": True, "found": False, "message": "No matching local files found"})

            # Helper to strip share directory from file path for Soulseek
            def _to_share_path(fp: str) -> str:
                norm_fp = fp.replace("\\", "/")
                for sd in share_dirs:
                    if not sd:
                        continue
                    norm_sd = sd.rstrip("/") + "/"
                    if norm_fp.lower().startswith(norm_sd.lower()):
                        rel = norm_fp[len(norm_sd):]
                        return rel.replace("/", "\\")
                parts = [p for p in norm_fp.split("/") if p]
                if len(parts) >= 3:
                    return "\\".join(parts[-3:])
                elif len(parts) >= 2:
                    return "\\".join(parts[-2:])
                return norm_fp.replace("/", "\\")

            def _to_share_dir(rel_fn: str) -> str:
                norm = rel_fn.replace("/", "\\")
                if "\\" in norm:
                    return norm.rsplit("\\", 1)[0]
                return ""

            out_tracks = []
            total_size = 0
            for r in tracks_rows:
                fp = str(r["file_path"] or "")
                sz = int(r["file_size"] or 0)
                if sz == 0 and os.path.exists(fp):
                    try:
                        sz = os.path.getsize(fp)
                    except Exception as exc:
                        logger.debug("Failed to get size for %s: %s", fp, exc)
                total_size += sz
                share_fn = _to_share_path(fp)
                out_tracks.append({
                    "id": r["id"],
                    "title": r["title"] or "Unknown",
                    "track_number": r["track_number"] or 1,
                    "duration": r["duration"] or 0,
                    "size": sz,
                    "bitrate": r["bitrate"] or 0,
                    "filename": share_fn,
                    "artist": r["artist"] or artist,
                    "album": r["album"] or (album_row["title"] if album_row else "")
                })

            resolved_title = (album_row["title"] if album_row else (out_tracks[0]["album"] or out_tracks[0]["title"]))
            resolved_artist = (album_row["artist"] if album_row else out_tracks[0]["artist"])
            primary_dir = _to_share_dir(out_tracks[0]["filename"]) if out_tracks else ""
            res_img = (album_row["thumb_url"] if (album_row and "thumb_url" in album_row.keys() and album_row["thumb_url"])
                       else (tracks_rows[0]["album_thumb_url"] if (tracks_rows and "album_thumb_url" in tracks_rows[0].keys() and tracks_rows[0]["album_thumb_url"]) else ""))
            res_ar_img = (album_row["artist_thumb_url"] if (album_row and "artist_thumb_url" in album_row.keys() and album_row["artist_thumb_url"])
                          else (tracks_rows[0]["artist_thumb_url"] if (tracks_rows and "artist_thumb_url" in tracks_rows[0].keys() and tracks_rows[0]["artist_thumb_url"]) else ""))

            return jsonify({
                "ok": True,
                "found": True,
                "type": "album" if (album_row or len(out_tracks) > 1) else "track",
                "title": resolved_title,
                "artist": resolved_artist,
                "year": album_row["year"] if album_row else "",
                "image_url": res_img or "",
                "artist_image_url": res_ar_img or "",
                "directory": primary_dir,
                "track_count": len(out_tracks),
                "total_size": total_size,
                "tracks": out_tracks
            })
        except Exception as e:
            logger.exception("chat: resolve-share failed")
            return jsonify({"ok": False, "error": str(e)}), 500
        finally:
            if conn:
                conn.close()

    @bp.route("/api/chat/files/upload", methods=["POST"])
    @requires("chat.use")
    def chat_files_upload():
        """Upload to filepost.dev and hand back the CDN link + metadata.

        Two sources: a browser file (multipart 'file') or a LIBRARY track
        (json {track_id} — the file path resolves server-side, so sharing a
        track is search → click, no filesystem browsing). Requires the
        user's filepost API key (Settings → chat cog); size-capped at 50MB
        (filepost free tier). Same gate as talking — this SENDS content."""
        if not _can_send():
            return jsonify({"error": _err("sendingDisabled", "Sending is disabled for this profile")}), 403
        try:
            api_key = str(_config_get("soulseek.chat_filepost_key", "") or "").strip()
        except Exception:
            api_key = ""
        if not api_key:
            return jsonify({"error": _err("filepostKeyMissing", "No filepost.dev API key configured "
                                     "(chat settings cog)")}), 503

        max_bytes = 50 * 1024 * 1024
        name = None
        stream = None
        size = None
        if "file" in request.files:
            # REVIEW CATCH: the cap must hold server-side for browser uploads
            # too — content_length covers the whole multipart body (slightly
            # over the file size, never under), so this rejects before any
            # bytes stream to filepost or hang the worker.
            if (request.content_length or 0) > max_bytes + 1024 * 1024:
                return jsonify({"error": _err("fileTooBig", "File is too big — filepost.dev caps "
                                         "uploads at 50 MB")}), 413
            fs = request.files["file"]
            name = str(fs.filename or "file")[:200]
            stream = fs.stream
        else:
            body = request.get_json(silent=True) or {}
            track_id = body.get("track_id")
            if not track_id:
                return jsonify({"error": _err("noFileOrTrack", "No file or track_id given")}), 400
            db = _db()
            path = _resolve_track_path(db, track_id) if db is not None else None
            if not path:
                return jsonify({"error": _err("trackFileUnreachable", "Can't reach that track's file — it's "
                                         "stored at your media server's path. Add "
                                         "where SoulSync sees your music under "
                                         "Settings → Library → Music Paths.")}), 404
            import os as _os
            size = _os.path.getsize(path)
            if size > max_bytes:
                return jsonify({"error": _err("fileTooBigSize", "File is %.0f MB — filepost.dev caps "
                                         "uploads at 50 MB" % (size / 1048576), mb="%.0f" % (size / 1048576))}), 413
            name = _os.path.basename(path)
            stream = open(path, "rb")

        try:
            expiry = str(_config_get("soulseek.chat_filepost_expiry", "") or "").strip()
        except Exception:
            expiry = ""
        try:
            result = _filepost_upload(api_key, name, stream, expiry or None)
        except Exception as e:
            logger.exception("chat: filepost upload failed")
            return jsonify({"error": _err("uploadFailed", "Upload failed: %s" % e, error=e)}), 502
        finally:
            try:
                if stream is not None and hasattr(stream, "close"):
                    stream.close()
            except Exception:
                logger.debug("chat: upload stream close failed", exc_info=True)
        url = None
        if isinstance(result, dict):
            url = result.get("url") or result.get("cdn_url") or result.get("link")
            if not url and isinstance(result.get("file"), dict):
                url = result["file"].get("url")
        if not url:
            return jsonify({"error": _err("filepostNoUrl", "filepost.dev returned no URL")}), 502
        import mimetypes as _mt
        mime = _mt.guess_type(name)[0] or ""
        return jsonify({"ok": True, "url": url, "name": name,
                        "size": size, "mime": mime})

    @bp.route("/api/chat/files/import", methods=["POST"])
    @requires("chat.use")
    def chat_files_import():
        """Save a shared audio file into YOUR library: fetch the filepost link
        into the auto-import staging folder, where the import pipeline picks it
        up (automatically if Auto-Import is on, else it's waiting on the Import
        page). Audio only — video needs library matching, a separate flow.
        Admin-only: it writes a file into your library's intake folder."""
        import os as _os
        if not bool(getattr(g, "is_admin", True)):
            return jsonify({"error": _err("saveAdminOnly", "Saving to the library is admin-only")}), 403
        body = request.get_json(silent=True) or {}
        url = str(body.get("url") or "").strip()
        name = _os.path.basename(str(body.get("name") or "").strip())
        mime = str(body.get("mime") or "").lower()

        if not _is_safe_filepost_url(url):
            return jsonify({"error": _err("onlyFilepostLinks", "Only filepost.dev links can be saved")}), 400
        is_audio = mime.startswith("audio/") or name.lower().endswith(_AUDIO_EXTS)
        if not is_audio:
            return jsonify({"error": _err("onlyAudioFiles", "Only audio files can be saved to your "
                                     "library right now")}), 400
        if not name or name in (".", ".."):
            name = "shared-track"
            for ext in _AUDIO_EXTS:
                if mime.endswith(ext.lstrip(".")):
                    name += ext
                    break

        try:
            from core.imports.paths import docker_resolve_path
            staging = docker_resolve_path(
                str(_config_get("import.staging_path", "./Staging") or "./Staging"))
            _os.makedirs(staging, exist_ok=True)
        except Exception as e:
            logger.exception("chat: staging dir unavailable")
            return jsonify({"error": _err("stagingUnreachable", "Couldn't reach the import staging folder: %s" % e, error=e)}), 500

        dest = _os.path.join(staging, name)
        if _os.path.exists(dest):
            return jsonify({"error": _err("fileWaiting", "A file named %r is already waiting to "
                                     "import" % name, name=repr(name))}), 409

        # 60MB ceiling — a little above the 50MB filepost upload cap, room for
        # the encoding overhead a re-hosted file can carry.
        max_bytes = 60 * 1024 * 1024
        try:
            got = _fetch_url_to_file(url, dest, max_bytes)
        except Exception as e:
            logger.warning("chat: library import fetch failed: %s", e)
            return jsonify({"error": _err("fetchFailed", "Couldn't fetch that file (%s)" % e, error=e)}), 502

        auto = bool(_config_get("auto_import.enabled", False))
        logger.info("chat: saved shared file to staging (%s, %d bytes, auto=%s)",
                    name, got, auto)
        return jsonify({"ok": True, "name": name, "bytes": got, "auto_import": auto})

    @bp.route("/api/chat/rooms", methods=["GET"])
    @requires("chat.use")
    def chat_rooms():
        """The rooms rail: home room + joined extras. Any profile can read;
        managing the set is admin-only (the account's room memberships are
        visible to the whole Soulseek network)."""
        return jsonify({
            "home": _room_name(),
            "rooms": [{"name": _room_name(), "home": True}] +
                     [{"name": r, "home": False} for r in _extra_rooms()],
            "can_manage": bool(getattr(g, "is_admin", True)),
        })

    @bp.route("/api/chat/rooms/available", methods=["GET"])
    @requires("chat.use")
    def chat_rooms_available():
        """The room browser: every public Soulseek room with its user count.
        The full list is a few thousand rooms — cached 5 minutes; the page
        filters client-side."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        import time as _time
        now = _time.time()
        if _AVAILABLE["rooms"] is None or now - _AVAILABLE["at"] > 300:
            try:
                raw = _run_async(client.get_available_rooms()) or []
            except Exception as e:
                logger.exception("chat: available rooms failed")
                return jsonify({"error": str(e)}), 502
            rooms = []
            for r in raw:
                if isinstance(r, dict) and r.get("name"):
                    rooms.append({"name": str(r["name"]),
                                  "users": int(r.get("userCount") or r.get("users") or 0),
                                  "private": bool(r.get("isPrivate") or r.get("private"))})
            rooms.sort(key=lambda r: -r["users"])
            _AVAILABLE.update(rooms=rooms, at=now)
        joined = {_room_name(), *_extra_rooms()}
        return jsonify({"rooms": _AVAILABLE["rooms"],
                        "joined": sorted(joined),
                        "can_manage": bool(getattr(g, "is_admin", True))})

    @bp.route("/api/chat/rooms/join", methods=["POST"])
    @requires("chat.use")
    def chat_rooms_join():
        """Admin joins a public room: persisted to config (slskd forgets rooms
        on restart; the hydrate re-joins on demand) + joined now."""
        if not bool(getattr(g, "is_admin", True)):
            return jsonify({"error": _err("joinRoomsAdminOnly", "Only the admin can join rooms — the app is one "
                                     "shared Soulseek account")}), 403
        if _config_set is None:
            return jsonify({"error": _err("settingsNotWired", "settings backend not wired")}), 500
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        room = str((request.get_json(silent=True) or {}).get("room") or "").strip()[:64]
        if not room:
            return jsonify({"error": _err("roomNameRequired", "room name required")}), 400
        if room != _room_name():
            rooms = _extra_rooms()
            if room not in rooms:
                _config_set("soulseek.chat_rooms", rooms + [room])
        try:
            if not _ensure_joined(client, room):
                return jsonify({"error": _err("joinRoom", "Could not join room '%s'" % room, room=room)}), 502
        except Exception as e:
            logger.exception("chat: room join failed")
            return jsonify({"error": str(e)}), 502
        return jsonify({"ok": True, "room": room})

    @bp.route("/api/chat/rooms/leave", methods=["POST"])
    @requires("chat.use")
    def chat_rooms_leave():
        """Admin leaves an extra room (config + slskd). The home room is left
        via the auto-join setting, not here — one obvious path each."""
        if not bool(getattr(g, "is_admin", True)):
            return jsonify({"error": _err("leaveRoomsAdminOnly", "Only the admin can leave rooms")}), 403
        if _config_set is None:
            return jsonify({"error": _err("settingsNotWired", "settings backend not wired")}), 500
        room = str((request.get_json(silent=True) or {}).get("room") or "").strip()
        if not room or room == _room_name():
            return jsonify({"error": _err("leaveHomeRoom", "Leave the community room by turning auto-join off "
                                     "in chat settings")}), 400
        rooms = _extra_rooms()
        if room not in rooms:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        _config_set("soulseek.chat_rooms", [r for r in rooms if r != room])
        client = _client()
        if client is not None:
            try:
                _run_async(client.leave_room(room))
            except Exception:
                logger.debug("chat: could not leave room %r", room, exc_info=True)
        return jsonify({"ok": True})

    @bp.route("/api/chat/status", methods=["GET"])
    @requires("chat.use")
    def chat_status():
        """Cheap page hydrate: is chat usable, which room, may I send."""
        client = _client()
        connection = connection_state(client) if client is not None else {"connected": False}
        return jsonify({
            **connection,
            "configured": client is not None,
            "room": _room_name(),
            "can_send": _can_send() and connection.get("connected", False),
            "is_admin": bool(getattr(g, "is_admin", True)),   # shows the settings cog
            # our slskd account name — the page needs it for @mention highlights
            "username": _self_username(client) if client is not None else "",
            # our own face and flair: the page draws and sends both, also in a
            # browser where nobody ever opened the settings
            "avatar": int(_config_get("soulseek.chat_avatar", 0) or 0) if _config_get else 0,
            "badge": str(_config_get("soulseek.chat_badge", "") or "") if _config_get else "",
        })

    @bp.route("/api/chat/room", methods=["GET"])
    @requires("chat.use")
    def chat_room():
        """A joined room (?room=…, default the community room): ensure joined,
        then messages + user list."""
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        room = _resolve_room(request.args.get("room"))
        if room is None:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        # popwaffle9000: auto-join OFF must mean OUT. This endpoint used to
        # _ensure_joined unconditionally, so the page's 4s poll silently
        # re-joined within seconds of the settings cog walking you out —
        # "uncheck auto-join to leave" simply didn't work. With the opt-out
        # set, return a not-joined payload; the page renders a join gate,
        # and Join = the settings POST flipping auto_join back on.
        # (Home room only — extra rooms are explicit admin joins; leaving
        # them removes them from the rail entirely.)
        try:
            _auto_join = bool(_config_get("soulseek.chat_auto_join", True)) if _config_get else True
        except Exception:
            _auto_join = True
        if room == _room_name() and not _auto_join:
            return jsonify({"room": room, "joined": False, "messages": [],
                            "users": [], "can_send": _can_send()})
        try:
            if not _ensure_joined(client, room):
                return jsonify({"error": _err("joinRoomUnavailable", "Could not join room '%s' — is slskd connected "
                                         "to the Soulseek network?" % room, room=room)}), 502
            # timeout=5: the chat page hydrates this every 4s, and the app has
            # 8 request threads total — an unbounded wait on a slow slskd let
            # one hung hydrate pin a slot indefinitely (perf sweep, Aug 2026).
            # A miss 502s and the next poll simply tries again.
            messages = _run_async(client.get_room_messages(room), timeout=5)
            users = _run_async(client.get_room_users(room), timeout=5)
        except Exception as e:
            logger.exception("chat: room hydrate failed")
            return jsonify({"error": str(e)}), 502
        live, reactions, protocol_events = _unwrap_room_messages(messages)
        # Archive-first (chatbic P2): slskd forgets the room on restart, the
        # archive doesn't. Top it up from the live buffer (idempotent), then
        # serve the archive tail; live is only the fallback when the archive
        # is unavailable. The top-up is THROTTLED — the page polls this every
        # 4s and re-ingesting the whole slskd buffer each tick is the request
        # flood all over again; the push loop archives the deltas in between.
        db = _db()
        out = live
        if db is not None:
            try:
                import time as _time
                now = _time.time()
                if not _INGEST_AT:
                    _INGEST_KEY.clear()
                live_key = (str(live[-1].get("timestamp") or "") + ":" + str(len(live))) if live else ""
                last_key = _INGEST_KEY.get(room)
                should_ingest = (now - _INGEST_AT.get(room, 0) > 60) or (live_key and live_key != last_key)
                if should_ingest:
                    _INGEST_AT[room] = now
                    _INGEST_KEY[room] = live_key
                    db.add_chat_messages(room, live)
                    # The WRITE is throttled with the messages; the read below
                    # is not. Reactions are carriers, so the message archive
                    # never held them and a reaction died with slskd's buffer.
                    db.add_chat_reactions(room, reactions)
                # Merged on EVERY hydrate, never on the 60s tick alone: this
                # page polls every 4s, so folding stored reactions in only when
                # the throttle opens would make old chips appear for one poll
                # and vanish for the next fourteen.
                for _k, _by in (db.get_chat_reactions(room) or {}).items():
                    _live = reactions.setdefault(_k, {})
                    for _e, _users in _by.items():
                        _cur = _live.setdefault(_e, [])
                        for _u in _users:
                            if _u not in _cur:
                                _cur.append(_u)
                # Game carriers ride every hydrate rather than the 60s throttle:
                # they are rare (usually none at all), the natural-key UNIQUE
                # makes repeats free, and losing one loses a move.
                db.add_chat_game_carriers(room, protocol_events)
                arch = db.get_chat_messages(room, limit=100)
                if arch:
                    seen = {}
                    for m in arch:
                        k = (str(m.get("username") or ""), str(m.get("timestamp") or ""), str(m.get("message") or ""))
                        seen[k] = m
                    for m in live:
                        k = (str(m.get("username") or ""), str(m.get("timestamp") or ""), str(m.get("message") or ""))
                        seen[k] = m
                    merged = list(seen.values())
                    merged.sort(key=lambda x: str(x.get("timestamp") or ""))
                    out = merged[-100:]
            except Exception:
                logger.debug("chat: archive unavailable, serving live buffer", exc_info=True)
        # Games outlive slskd's buffer: replay the archived gm.* carriers
        # ahead of the live feed so a match survives a restart even when nobody
        # in the room is still holding it. Asking the room is always the first
        # move (see gm.sync); this is the backstop for a cold room. Deduped on
        # the same natural key the client uses, and ordered oldest-first
        # because the fold depends on stream order.
        feed = protocol_events
        if db is not None:
            try:
                seen = {(e.get("username"), e.get("timestamp"),
                         (e.get("p") or {}).get("k")) for e in protocol_events}
                revived = [e for e in db.get_chat_game_carriers(room)
                           if (e["username"], e["timestamp"], e["p"].get("k")) not in seen]
                if revived:
                    feed = revived + protocol_events
            except Exception:
                logger.debug("chat: game carrier replay unavailable", exc_info=True)
        return jsonify({"room": room, "joined": True,
                        "messages": _attach_reactions(out, reactions),
                        "users": users or [], "can_send": _can_send(),
                        # machine coordination events (jukebox/polls/beacons)
                        # from the live buffer, plus replayed game carriers
                        "protocol": feed})

    @bp.route("/api/chat/room/protocol", methods=["POST"])
    @requires("chat.use")
    def chat_room_protocol_send():
        """Send a PROTOCOL carrier into the room: an empty-text envelope whose
        'p' object coordinates SoulSync clients (a vote, a beacon, a pin).
        Vanilla clients see one line of envelope noise; SoulSync clients
        intercept it before render. Same send gate as talking — a client that
        can't speak can't emit machine chatter either."""
        from core import chat_codec
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        if not _can_send():
            return jsonify({"error": _err("sendingDisabled", "Sending is disabled for this profile")}), 403
        payload = request.get_json(silent=True) or {}
        proto = chat_codec.protocol_of({"p": payload.get("p")})
        if proto is None:
            return jsonify({"error": _err("malformedProtocol", "Malformed protocol payload")}), 400
        room = _resolve_room(payload.get("room"))
        if room is None:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        # NOTE: the avatar rides INSIDE the protocol payload for carriers (the
        # 'hello' beacon sends {k:'hello', av:N}) — an envelope-level field
        # would be dropped here, since pure carriers never reach the message
        # unwrap path that reads it.
        encoded = chat_codec.encode("", {"p": proto})
        if encoded is None:
            return jsonify({"error": _err("protocolTooLarge", "Protocol payload too large")}), 400
        try:
            if not _ensure_joined(client, room):
                return jsonify({"error": _err("joinRoomPlain", "Could not join room")}), 502
            ok = _run_async(client.send_room_message(room, encoded))
        except Exception as e:
            logger.exception("chat: protocol send failed")
            return jsonify({"error": str(e)}), 502
        if not ok:
            return jsonify({"error": _err("messageRefused", "slskd refused the message")}), 502
        return jsonify({"ok": True})

    @bp.route("/api/chat/jukebox/resolve", methods=["POST"])
    @requires("chat.use")
    def chat_jukebox_resolve():
        """Turn a user's jukebox input into candidate tracks.

        A YouTube URL or bare 11-char id resolves via keyless oEmbed (one
        exact result); anything else goes through yt-dlp search when wired
        (up to 5 picks). Gated like sending — submitting to the queue IS
        sending protocol chatter, so a client that can't speak can't make
        the server fetch on its behalf either."""
        if not _can_send():
            return jsonify({"error": _err("sendingDisabled", "Sending is disabled for this profile")}), 403
        payload = request.get_json(silent=True) or {}
        q = str(payload.get("q") or "").strip()
        if not q or len(q) > 200:
            return jsonify({"error": _err("jukeboxQueryRequired", "Give me a YouTube link or a search")}), 400

        vid = _parse_youtube_id(q)
        if vid:
            # oembed is for the title. it answers 401 for a video whose owner
            # disallows embedding (plenty of label uploads) and 404 for a
            # private one; the id plays either way, so a failed lookup means
            # "no title yet", never "no link". links used to die here.
            try:
                meta = _oembed_fetch(vid) or {}
            except Exception as exc:
                logger.debug("chat: jukebox oembed lookup failed for %s: %s", vid, exc)
                meta = {}
            return jsonify({"results": [{
                "id": vid,
                "title": str(meta.get("title") or "")[:120] or vid,
                "channel": str(meta.get("author_name") or "")[:80],
            }]})

        if _youtube_search is None:
            return jsonify({"error": _err("searchUnavailable", "Search is unavailable — paste a YouTube link")}), 503
        try:
            found = _youtube_search(q, _JUKEBOX_SEARCH_POOL) or []
        except Exception:
            logger.exception("chat: jukebox search failed")
            return jsonify({"error": _err("youtubeSearchFailed", "YouTube search failed")}), 502
        results = []
        for v in rank_jukebox_results(found):
            vid2 = str(getattr(v, "video_id", "") or "")
            results.append({
                "id": vid2,
                "title": str(getattr(v, "title", "") or "")[:120],
                "channel": str(getattr(v, "channel", "") or "")[:80],
                "duration": int(getattr(v, "duration", 0) or 0),
                "views": int(getattr(v, "view_count", 0) or 0),
            })
        return jsonify({"results": results})

    @bp.route("/api/chat/link-preview", methods=["GET"])
    @requires("chat.use")
    def chat_link_preview():
        """Fetch OpenGraph and page metadata for an external link in chat."""
        raw_url = str(request.args.get("url") or "").strip()
        if not raw_url or len(raw_url) > 500:
            return jsonify({"error": _err("validUrlRequired", "Valid url parameter required")}), 400

        meta = _fetch_link_preview(raw_url)
        if not meta:
            return jsonify({"error": _err("previewUnavailable", "Preview unavailable")}), 404
        return jsonify(meta)

    # ── Auto-DJ radio brain ────────────────────────────────────────────────
    # The old radio searched YouTube for the PLAYING TRACK'S OWN TITLE, so the
    # top surviving hit was usually the same song again (another upload, a live
    # cut, a cover). This picks a genuinely different NEXT track using the
    # similarity data SoulSync already owns, best source first:
    #   1. Last.fm similar TRACKS  — a real track-level radio graph
    #   2. Last.fm similar ARTISTS — neighbour artist, let YouTube pick the song
    #   3. the local similar_artists graph (built by watchlist scans)
    # `avoid` (artist/track strings the room heard recently) is honoured at
    # every tier, so radio keeps moving instead of circling. Returns a search
    # QUERY; the client resolves it through /jukebox/resolve like any add.
    _RADIO_NOISE = _re.compile(
        r"\((?:[^)]*\b(?:official|lyric|lyrics|audio|video|visualizer|hd|4k|mv|remaster[^)]*)\b[^)]*)\)"
        r"|\[[^\]]*\]", _re.I)

    # Plenty of what gets pasted isn't a song at all — mixes, DJ sets, genre
    # essays ("this is what deep ambient techno is supposed to feel like |
    # PART II"). Those have no artist to branch from, but they DO have a genre,
    # which is the better thing to follow anyway.
    _RADIO_MIXY = _re.compile(
        r"\b(mix|mixtape|set|dj\s*set|liveset|live\s*set|playlist|compilation|"
        r"session|sessions|radio|episode|ep\.?\s*\d|vol\.?\s*\d|part\s+\w+|pt\.?\s*\d|"
        r"hour|hours|minutes|continuous|mixed\s+by|selected\s+by|full\s+album)\b", _re.I)
    # phrase-y titles that are describing a feeling/genre, not naming a track
    _RADIO_ESSAY = _re.compile(
        r"\b(this is what|sounds? like|feel like|feels like|music (?:to|for)|"
        r"songs? (?:to|for)|when you|that make)\b", _re.I)
    _RADIO_STOP = _re.compile(
        r"\b(this|is|what|are|the|a|an|of|to|for|and|you|your|when|it|its|"
        r"supposed|feel|feels|like|sounds?|music|songs?|track|tracks|"
        r"mix|mixtape|set|playlist|compilation|session|sessions|radio|"
        r"part|pt|vol|volume|episode|full|album|best|top|new|old|dj|"
        r"hour|hours|minute|minutes|continuous|official|video|audio|"
        # roman numerals trailing a series title ("… | PART II") would other-
        # wise poison the tag lookup ("deep ambient techno II" matches nothing)
        r"i{1,3}|iv|v|vi{1,3}|ix|x)\b", _re.I)

    def _radio_parse(raw):
        """('track'|'vibe', artist, track, vibe) from a YouTube-style title.

        'track' → a real song we can branch from by artist/track.
        'vibe'  → a mix/genre video; follow its GENRE instead.
        """
        t = _RADIO_NOISE.sub(" ", str(raw or ""))
        t = _re.sub(r"\s+", " ", t).strip()
        if not t:
            return "vibe", "", "", ""
        mixy = bool(_RADIO_MIXY.search(t) or _RADIO_ESSAY.search(t))
        # Only a dash separates artist from track. '|' and '~' are YouTube title
        # decoration ("... | PART II") and must never be read as an artist.
        if not mixy:
            for sep in (" - ", " – ", " — "):
                if sep in t:
                    left, right = t.split(sep, 1)
                    left, right = left.strip()[:80], right.strip()[:80]
                    # An artist name is short. A sentence on the left means this
                    # is a phrase, not "Artist - Track".
                    if left and right and len(left) <= 40 and len(left.split()) <= 6:
                        return "track", left, right, ""
                    break
        # Vibe: strip the filler words and keep the genre-ish remainder.
        words = [w for w in _re.split(r"[^A-Za-z0-9']+", t) if w]
        keep = [w for w in words if not _RADIO_STOP.fullmatch(w) and not w.isdigit()]
        return "vibe", "", "", " ".join(keep[:6])[:80]

    @bp.route("/api/chat/jukebox/radio", methods=["POST"])
    @requires("chat.use")
    def chat_jukebox_radio():
        if not _can_send():
            return jsonify({"error": _err("sendAdminOnly", "Chat sending is admin-only on this server")}), 403
        body = request.get_json(silent=True) or {}
        kind, artist, track, vibe = _radio_parse(body.get("title"))
        avoid = set()
        for x in (body.get("avoid") or [])[:80]:
            s = str(x or "").strip().lower()
            if s:
                avoid.add(s)
        if not artist and not track and not vibe:
            return jsonify({"query": None, "why": "no seed"})

        # #2332: holiday songs out of season, unless the room is on one
        try:
            from core.holiday_music import policy as _holiday_policy
            _season = _holiday_policy()
            if _season.allows_holiday or _season.is_holiday({"title": track, "artist": artist}):
                _season = None
        except Exception:  # noqa: BLE001 - radio degrades, never breaks the room
            _season = None

        def _fresh(a, t=""):
            """Skip anything the room just heard (either field matching)."""
            al, tl = str(a or "").strip().lower(), str(t or "").strip().lower()
            if al and al in avoid:
                return False
            if tl and tl in avoid:
                return False
            if t and _season is not None and _season.is_holiday({"title": t, "artist": a}):
                return False
            return bool(al or tl)

        lastfm = None
        try:
            from core.lastfm_client import LastFMClient
            from core.settings import config_manager as _cfg
            _key = _cfg.get("lastfm.api_key", "")
            if _key:
                lastfm = LastFMClient(api_key=_key)
        except Exception:   # noqa: BLE001 - radio degrades, never breaks the room
            logger.debug("chat radio: lastfm unavailable", exc_info=True)

        # 0) VIBE seeds (a mix, a DJ set, a "this is what X feels like" video).
        # There's no artist to branch from, but the GENRE is the better thread
        # to pull anyway: ask Last.fm who defines that tag and play them.
        if kind == "vibe" and vibe:
            if lastfm:
                try:
                    for cand in (lastfm.get_tag_top_artists(vibe, limit=40) or []):
                        ca = str(cand.get("name") or "")
                        if _fresh(ca):
                            return jsonify({"query": ca, "why": "%s" % vibe})
                except Exception:   # noqa: BLE001
                    logger.debug("chat radio: tag lookup failed", exc_info=True)
            # no last.fm (not set up, or the key refused without pro): the
            # artists on deezer's playlists for the tag
            try:
                from core import lastfm_fallback
                cands, _src = lastfm_fallback.tag_top_artists(vibe, limit=40, lastfm=None)
                for cand in cands:
                    ca = str(cand.get("name") or "")
                    if _fresh(ca):
                        return jsonify({"query": ca, "why": "%s" % vibe})
            except Exception:   # noqa: BLE001
                logger.debug("chat radio: free tag lookup failed", exc_info=True)
            # Unknown tag (or no Last.fm): stay in the same lane by searching
            # for more of the same KIND of thing rather than the same video.
            return jsonify({"query": "%s mix" % vibe, "why": vibe})

        # 1) similar TRACKS — the closest thing to a real station
        if lastfm and artist and track:
            try:
                for cand in (lastfm.get_similar_tracks(artist, track, limit=30) or []):
                    ca = str((cand.get("artist") or {}).get("name")
                             if isinstance(cand.get("artist"), dict) else cand.get("artist") or "")
                    ct = str(cand.get("name") or cand.get("title") or "")
                    if _fresh(ca, ct):
                        return jsonify({"query": ("%s %s" % (ca, ct)).strip(),
                                        "why": "similar to %s" % (track or artist)})
            except Exception:   # noqa: BLE001
                logger.debug("chat radio: similar-tracks failed", exc_info=True)

        # 2) similar ARTISTS — hand YouTube a neighbour and let it choose
        if lastfm and artist:
            try:
                for cand in (lastfm.get_similar_artists(artist, limit=30) or []):
                    ca = str(cand.get("name") or "")
                    if _fresh(ca):
                        return jsonify({"query": ca, "why": "similar to %s" % artist})
            except Exception:   # noqa: BLE001
                logger.debug("chat radio: similar-artists failed", exc_info=True)

        # 3) the local similar-artist graph the watchlist scan already built.
        # It only hits for artists the user owns, so the playing artist is
        # looked up in the library by name — folded, because the seed is a
        # YouTube title and its spelling is not the library's.
        #
        # `similar_artists.source_artist_id` is a PROVIDER id (whichever id the
        # scan ran with — see `similar_artists_worker.pick_source_artist_id`),
        # so the library's job here is to hand over the artist's provider ids.
        # Spotify and MusicBrainz sit in their own columns, every other
        # provider inside `external_ids`.
        if artist:
            conn = None
            try:
                from core.library2.importer import normalize_name
                from core.library2.provider_ids import parse_external_ids
                from core.text.normalize import normalize_for_comparison
                conn = _db()._get_connection()
                source_ids = []
                folded = normalize_for_comparison(artist)
                for row in conn.execute(
                    _RADIO_ARTIST_SQL,
                    {"key": normalize_name(folded), "folded": folded},
                ).fetchall():
                    known = parse_external_ids(row["external_ids"])
                    for value in (row["spotify_id"], known.get("itunes"),
                                  known.get("deezer"), row["musicbrainz_id"]):
                        text = str(value or "").strip()
                        if text and text not in source_ids:
                            source_ids.append(text)
                marks = ",".join("?" for _ in source_ids)
                rows = conn.execute(
                    "SELECT similar_artist_name FROM similar_artists "
                    f"WHERE source_artist_id IN ({marks}) "
                    "ORDER BY similarity_rank LIMIT 30",
                    source_ids,
                ).fetchall() if source_ids else []
                for row in rows:
                    ca = str(row[0] or "")
                    if _fresh(ca):
                        return jsonify({"query": ca, "why": "similar to %s" % artist})
            except Exception:   # noqa: BLE001
                logger.debug("chat radio: local graph unavailable", exc_info=True)
            finally:
                if conn:
                    conn.close()

        # 4) free sources, for when last.fm is not set up or refused the key
        # (pro only from 1 december 2026): deezer's artist radio for a track,
        # then listenbrainz / deezer similar artists
        if artist:
            try:
                from core import lastfm_fallback
                if track:
                    cands, _src = lastfm_fallback.similar_tracks(artist, track, limit=30, lastfm=None)
                    for cand in cands:
                        ca, ct = str(cand.get("artist") or ""), str(cand.get("name") or "")
                        if _fresh(ca, ct):
                            return jsonify({"query": ("%s %s" % (ca, ct)).strip(),
                                            "why": "similar to %s" % (track or artist)})
                cands, _src = lastfm_fallback.similar_artists(artist, limit=30, lastfm=None)
                for cand in cands:
                    ca = str(cand.get("name") or "")
                    if _fresh(ca):
                        return jsonify({"query": ca, "why": "similar to %s" % artist})
            except Exception:   # noqa: BLE001
                logger.debug("chat radio: free similar lookup failed", exc_info=True)

        return jsonify({"query": None, "why": "no similar data"})

    @bp.route("/api/chat/room/history", methods=["GET"])
    @requires("chat.use")
    def chat_room_history():
        """Scrollback: a page of archived messages strictly OLDER than
        ``before`` (a timestamp), oldest-first within the page."""
        db = _db()
        if db is None:
            return jsonify({"messages": [], "done": True})
        before = str(request.args.get("before") or "").strip()
        try:
            limit = max(1, min(int(request.args.get("limit", 100)), 200))
        except (TypeError, ValueError):
            limit = 100
        room = _resolve_room(request.args.get("room"))
        if room is None:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        msgs = db.get_chat_messages(room, before=before or None, limit=limit)
        return jsonify({"messages": msgs, "done": len(msgs) < limit})

    @bp.route("/api/chat/room/search", methods=["GET"])
    @requires("chat.use")
    def chat_room_search():
        """Archive search: ?room=&q= → newest-first matches (message text or
        sender). Local archive only — Soulseek has no server-side history."""
        db = _db()
        if db is None:
            return jsonify({"messages": []})
        room = _resolve_room(request.args.get("room"))
        if room is None:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        qstr = str(request.args.get("q") or "").strip()[:200]
        if not qstr:
            return jsonify({"messages": []})
        return jsonify({"messages": db.search_chat_messages(room, qstr), "q": qstr})

    @bp.route("/api/chat/room/message", methods=["POST"])
    @requires("chat.use")
    def chat_room_send():
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        if not _can_send():
            return jsonify({"error": _err("sendAdminOnly", "Chat sending is admin-only on this server")}), 403
        msg = _clean_message(request.get_json(silent=True))
        # An overlay share carries no text on purpose - the CARD is the message,
        # the way a poll or a game move is - so this guard has to know about it or
        # the feature can never send anything. A file share slips past because its
        # url IS the text.
        _shared_overlay = isinstance((request.get_json(silent=True) or {}).get("overlay"), dict)
        if not msg and not _shared_overlay:
            return jsonify({"error": _err("emptyMessage", "empty message")}), 400
        # Room messages ride the SoulSync envelope (rich format; other clients
        # see line noise). PMs are NEVER encoded — they must stay readable to
        # non-SoulSync users (and the ProveIt bots need literal plaintext).
        from core import chat_codec
        body = request.get_json(silent=True) or {}

        # PLAIN mode. Everything in this room was enveloped unconditionally, so
        # anyone talking to a vanilla Soulseek user was talking to themselves —
        # the room LOOKED shared and was not. `plain` sends the raw text so
        # every Soulseek client can read it.
        #
        # Nothing rich can ride along: there is no envelope to carry a reply
        # ref, a template, a channel tag or an avatar. Those are REFUSED rather
        # than quietly dropped — silently sending a bare sentence when someone
        # attached a template is the same class of lie this mode exists to fix.
        if body.get("plain") is True:
            for field, what_key, label in (
                    ("overlay", "overlay", "an overlay template"), ("file", "file", "a file"),
                    ("reply", "reply", "a reply"), ("edit", "edit", "an edit"),
                    ("np", "np", "a Now Playing card"), ("want", "want", "a Wanted card")):
                if body.get(field):
                    what = _chat_text("chat.server.plainWhat." + what_key, label)
                    return jsonify({"error": _err(
                        "plainCannotCarry",
                        "Plain text can't carry %s — every Soulseek client has to be "
                        "able to read it. Switch back to SoulSync format to send that."
                        % label, what=what)}), 400
            chan = str(body.get("chan") or "").strip().lower()
            if chan and chan != "general":
                return jsonify({"error": _err("plainMainRoomOnly", "Plain text always goes to the main room — a "
                                         "channel tag needs the SoulSync envelope.")}), 400
            if body.get("thread"):
                return jsonify({"error": _err("plainNoThread", "Plain text can't go in a thread — threads need "
                                         "the SoulSync envelope.")}), 400
            room = _resolve_room(body.get("room"))
            if room is None:
                return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
            try:
                if not _ensure_joined(client, room):
                    return jsonify({"error": _err("joinRoom", "Could not join room '%s'" % room, room=room)}), 502
                ok = _run_async(client.send_room_message(room, _flatten_for_wire(msg)))
            except Exception as e:
                logger.exception("chat: plain room send failed")
                return jsonify({"error": str(e)}), 502
            if not ok:
                return jsonify({"error": _err("messageRejected", "slskd rejected the message")}), 502
            return jsonify({"ok": True, "plain": True})

        extra = None
        rep = chat_codec.reply_of({"r": body.get("reply")})
        if rep:
            extra = {"r": rep}
        # A shared overlay template. Validated by the SAME codec the receive
        # path uses, so anything that leaves here is something a reader's card
        # can render. Refused loudly rather than sent as a dud: a template that
        # exceeds the wire limit would otherwise arrive truncated, which reads
        # as a broken design rather than as a message that did not fit.
        ovl = chat_codec.overlay_of({"o": body.get("overlay")})
        if body.get("overlay") is not None and ovl is None:
            return jsonify({"error": _err("overlayCantShare", "That overlay template can't be shared "
                                     "(it needs a name and at least one layer).")}), 400
        if ovl:
            extra = dict(extra or {})
            extra["o"] = ovl
        fmeta = chat_codec.file_of({"f": body.get("file")})
        if fmeta:
            extra = dict(extra or {})
            extra["f"] = fmeta
        npmeta = chat_codec.np_of({"np": body.get("np")})
        if npmeta:
            extra = dict(extra or {})
            extra["np"] = npmeta
        wantmeta = chat_codec.want_of({"want": body.get("want")})
        if wantmeta:
            extra = dict(extra or {})
            extra["want"] = wantmeta
        # Virtual channel tag. Slug-validated here so a hostile client can't
        # stuff arbitrary text into the envelope; the default channel is left
        # untagged so old clients (and vanilla Soulseek) read it as #general.
        chan = str(body.get("chan") or "").strip().lower()[:24]
        if chan and chan != "general" and _re.fullmatch(r"[a-z0-9][a-z0-9-]*", chan):
            extra = dict(extra or {})
            extra["c"] = chan
        # Preset avatar id, validated to the known range. Riding it on messages
        # you're already sending costs a few bytes and adds NO extra carrier
        # messages (so no extra line noise for vanilla Soulseek clients).
        try:
            _av = int(body.get("avatar"))
            if 1 <= _av <= AVATAR_COUNT and _avatar_allowed(_av, _self_username(client)):
                extra = dict(extra or {})
                extra["av"] = _av
        except (TypeError, ValueError):
            pass
        # User flair badge. Validated by the SAME codec the receive path
        # uses, so anything that leaves here renders on every client.
        # Refused loudly rather than silently dropped: a staff-impersonation
        # word ("admin", "dev") failing quiet would leave the user thinking
        # their badge was live.
        _badge_raw = body.get("badge")
        if _badge_raw:
            _bd = chat_codec.badge_of({"bg": _badge_raw})
            if _bd is None:
                return jsonify({"error": _err("badgeRefused", 'That badge can\'t be used — keep it short, plain text, and nothing staff-like ("admin", "dev"…) or profane.')}), 400
            extra = dict(extra or {})
            extra["bg"] = _bd
        # Thread membership (parent message key + carried display name).
        thread = str(body.get("thread") or "").strip()[:160]
        if thread:
            extra = dict(extra or {})
            extra["th"] = thread
            tname = str(body.get("thread_name") or "").strip()[:80]
            if tname:
                extra["tn"] = tname
        # Message edit: 'ed' targets one of the sender's OWN earlier messages
        # by key; this envelope's text is the replacement. Author-match and
        # the 2-edit cap are enforced by the client fold on every machine —
        # the server only shape-checks (edit_of).
        edit = chat_codec.edit_of({"ed": body.get("edit")})
        if edit:
            extra = dict(extra or {})
            extra["ed"] = edit
        wrapped = chat_codec.encode(msg, extra)
        if wrapped is None:
            # Name the half that did not fit. With a template attached the text
            # is almost never the problem, and "message too long" sends someone
            # to shorten a sentence that was already short.
            if ovl:
                layers = len((ovl.get("d") or {}).get("layers") or [])
                return jsonify({"error": _err("templateTooBig", "That template is too big to send over chat "
                                         "(%d layers). Export it to a file instead."
                                         % layers, layers=layers)}), 400
            return jsonify({"error": _err("messageTooLong", "message too long for Soulseek chat")}), 400
        room = _resolve_room(body.get("room"))
        if room is None:
            return jsonify({"error": _err("notInRoom", "Not in that room")}), 404
        try:
            if not _ensure_joined(client, room):
                return jsonify({"error": _err("joinRoom", "Could not join room '%s'" % room, room=room)}), 502
            ok = _run_async(client.send_room_message(room, wrapped))
        except Exception as e:
            logger.exception("chat: room send failed")
            return jsonify({"error": str(e)}), 502
        if not ok:
            return jsonify({"error": _err("messageRejected", "slskd rejected the message")}), 502
        return jsonify({"ok": True})

    @bp.route("/api/chat/conversations", methods=["GET"])
    @requires("chat.use")
    def chat_conversations():
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        # private messages are the shared account's: a member who may not act
        # as it gets an empty list, not the admin's inbox
        if not _can_use_shared_account():
            return jsonify({"conversations": [], "can_send": False})
        try:
            convos = _run_async(client.get_conversations())
        except Exception as e:
            logger.exception("chat: conversations list failed")
            return jsonify({"error": str(e)}), 502
        return jsonify({"conversations": convos or [], "can_send": _can_send()})

    @bp.route("/api/chat/conversations/<path:username>", methods=["GET"])
    @requires("chat.use")
    def chat_conversation(username):
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        if not _can_use_shared_account():
            return jsonify({"error": _err("pmAdminOnly", "Private messages on the shared Soulseek account are the admin's")}), 403
        try:
            convo = _run_async(client.get_conversation(username))
            # Reading a conversation marks it read (clears slskd's unread flag).
            # Best-effort: an ack hiccup must not hide the messages.
            try:
                _run_async(client.acknowledge_conversation(username))
            except Exception:
                logger.debug("chat: acknowledge failed for %r", username, exc_info=True)
        except Exception as e:
            logger.exception("chat: conversation fetch failed")
            return jsonify({"error": str(e)}), 502
        # slskd version drift: object-with-.messages vs a bare message list.
        if isinstance(convo, list):
            messages = convo
        elif isinstance(convo, dict):
            messages = convo.get("messages") or []
        else:
            messages = []
        return jsonify({"username": username, "messages": messages,
                        "can_send": _can_send()})

    @bp.route("/api/chat/conversations/<path:username>", methods=["POST"])
    @requires("chat.use")
    def chat_conversation_send(username):
        client = _client()
        if client is None:
            return jsonify({"error": _err("slskdNotConfigured", "Soulseek (slskd) is not configured")}), 503
        if not _can_send():
            return jsonify({"error": _err("sendAdminOnly", "Chat sending is admin-only on this server")}), 403
        msg = _clean_message(request.get_json(silent=True))
        if not msg:
            return jsonify({"error": _err("emptyMessage", "empty message")}), 400
        try:
            ok = _run_async(client.send_private_message(username, _flatten_for_wire(msg)))
        except Exception as e:
            logger.exception("chat: PM send failed")
            return jsonify({"error": str(e)}), 502
        if not ok:
            return jsonify({"error": _err("messageRejected", "slskd rejected the message")}), 502
        return jsonify({"ok": True})

    return bp
