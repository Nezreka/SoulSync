"""playlists the user makes inside soulsync.

a user playlist is a mirrored playlist with no upstream: source 'soulsync',
a random source_playlist_id, owned by the profile that made it. everything
else (identify, sync to the server, auto-sync, download missing) is the
mirrored machinery as-is, so there is no second playlist system to keep
in step.

tracks are just artist + title, like a listenbrainz list. album and
duration ride along when the page had them because identify uses them to
pick the right version.

every edit rewrites the whole track list through mirror_playlist. that path
keeps each track's discovery data (keyed on source_track_id), so a match
survives an add, a remove or a reorder. the lock keeps two quick adds from
reading the same list and one of them losing its track.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import time
import unicodedata
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger
from core.matching.artist_credit import split_names

logger = get_logger("playlists.user_playlists")

USER_PLAYLIST_SOURCE = 'soulsync'

# a profile's Liked Songs is a user playlist with this fixed source id, so
# there is one per profile and it can always be found again. it is made the
# first time something is liked.
LIKED_SOURCE_ID = 'liked'
LIKED_NAME = 'Liked Songs'

# sources with nothing upstream to pull from (a newpipe import is a phone
# backup, re-imported by hand). refresh skips them; the
# pipeline still runs identify / sync / download on them. beatport isn't one:
# a beatport mirror keyed by its list ref refreshes like any other source,
# only an old random-hash mirror or a release doesn't (has_upstream).
# 'metasync' charts are pushed by the MetaSync node each week
# (core/metasync_charts.py updates every copy), never pulled.
# 'soulsync_mix' is a mix you kept: a copy of that day, on purpose, or one that
# renews with its recipe (core/personalized/recipe_playlist, has_upstream).
# 'road_trip' is made for one drive, and the link isn't kept: it can start at
# someone's home (core/playlists/road_trip).
NO_UPSTREAM_SOURCES = ('file', USER_PLAYLIST_SOURCE, 'newpipe', 'metasync', 'soulsync_mix', 'road_trip')

# sources the pipeline won't run at all (it 400s them). user playlists are
# NOT in here, they get the whole pipeline. beatport is decided per mirror
# (pipeline_runs): a live list gets the whole pipeline, an old random-hash
# mirror stays out like it always was, so an all-playlists run never starts
# syncing and downloading a chart frozen months ago.
PIPELINE_SKIPPED_SOURCES = ('file',)


def has_upstream(playlist) -> bool:
    """whether a mirror has a source refresh can pull it from again."""
    source = (playlist or {}).get('source', '')
    if source == 'soulsync_mix':
        from core.personalized.recipe_playlist import recipe_of
        return recipe_of(playlist) is not None
    if source in NO_UPSTREAM_SOURCES:
        return False
    if source == 'beatport':
        from core.playlists.sources.beatport import is_refreshable_mirror
        return is_refreshable_mirror(playlist)
    return True


def pipeline_runs(playlist) -> bool:
    """whether the playlist pipeline takes this mirror at all."""
    source = (playlist or {}).get('source', '')
    if source in PIPELINE_SKIPPED_SOURCES:
        return False
    if source == 'beatport':
        # a live list, or a dated snapshot you chose to keep: it never
        # refreshes, but identify / sync / download are why you took it
        from core.playlists.sources.beatport import is_refreshable_mirror, is_snapshot_mirror
        return is_refreshable_mirror(playlist) or is_snapshot_mirror(playlist)
    return True


MAX_NAME_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 1000
MAX_COVER_URL_LENGTH = 2000

# uploaded covers are re-encoded to a square webp, like profile avatars:
# nothing but pixels is kept (no metadata, no svg, no scripts).
COVER_MAX_BYTES = 3 * 1024 * 1024
COVER_SIDE = 640

_edit_lock = threading.Lock()


class UserPlaylistError(ValueError):
    """a bad request: the message is safe to show the user."""


def is_user_playlist(playlist: Optional[Dict[str, Any]]) -> bool:
    return bool(playlist) and playlist.get('source') == USER_PLAYLIST_SOURCE


def is_curated_mirror(playlist: Optional[Dict[str, Any]]) -> bool:
    """a mirror you arrange yourself (#2506, core/playlists/curated)"""
    return bool(playlist) and not is_user_playlist(playlist) and bool(playlist.get('curated'))


def is_editable(playlist: Optional[Dict[str, Any]]) -> bool:
    """can its songs be edited here: your own playlist, or a curated mirror"""
    return is_user_playlist(playlist) or is_curated_mirror(playlist)


def is_liked_playlist(playlist: Optional[Dict[str, Any]]) -> bool:
    return is_user_playlist(playlist) and playlist.get('source_playlist_id') == LIKED_SOURCE_ID


def clean_name(name: Any) -> str:
    cleaned = ' '.join(str(name or '').split())
    if not cleaned:
        raise UserPlaylistError('Give the playlist a name')
    return cleaned[:MAX_NAME_LENGTH]


def clean_track(raw: Any) -> Optional[Dict[str, Any]]:
    """artist + title, plus album / duration / art when present. None when
    there's no title or no artist, since identify can't do anything with it."""
    if not isinstance(raw, dict):
        return None
    title = ' '.join(str(raw.get('track_name') or raw.get('title') or raw.get('name') or '').split())
    artist = ' '.join(str(raw.get('artist_name') or raw.get('artist') or '').split())
    if not title or not artist:
        return None
    album = ' '.join(str(raw.get('album_name') or raw.get('album') or '').split())
    try:
        duration_ms = max(0, int(raw.get('duration_ms') or 0))
    except (TypeError, ValueError):
        duration_ms = 0
    image = raw.get('image_url')
    track = {
        'track_name': title,
        'artist_name': artist,
        'album_name': album,
        'duration_ms': duration_ms,
        'image_url': image if isinstance(image, str) and image.startswith(('http://', 'https://', '/')) else None,
    }
    # where the page got it, when it knows: identify fetches that exact track
    # by id instead of searching for it (core/playlists/track_origin)
    from core.playlists.track_origin import clean_origin
    origin = clean_origin(raw.get('source'), raw.get('source_id'))
    if origin:
        track['extra_data'] = {'origin': origin}
    # every artist of a collab, when the page knows them: 'artist_name' is
    # the joined display string, and a song liked in a music app came back
    # from Liked Songs as one artist 'A, B, C' (#2753)
    names: List[str] = []
    for a in raw.get('artists') if isinstance(raw.get('artists'), list) else ():
        name = ' '.join(str((a.get('name') if isinstance(a, dict) else a) or '').split())
        if name and name not in names:
            names.append(name)
    if len(names) > 1:
        track['extra_data'] = dict(track.get('extra_data') or {}, artists=names)
    # a song picked from the library (a music app) names its library track,
    # so it never has to be found again by name
    lib2_id = raw.get('lib2_track_id')
    if isinstance(lib2_id, int) and not isinstance(lib2_id, bool) and lib2_id > 0:
        track['extra_data'] = dict(track.get('extra_data') or {}, in_library=True,
                                   library_track_id=lib2_id, library_track_id_kind='lib2')
    return track


_BRACKETED = re.compile(r'\s*[\(\[][^\)\]]*[\)\]]')
_DASH_SUFFIX = re.compile(r'\s+-\s+.*$')
_FEAT = re.compile(r'\s+(feat\.?|ft\.?|featuring|with)\s+.*$', re.I)
_NON_WORD = re.compile(r'[^\w\s]')


def _plain(text: str) -> str:
    folded = unicodedata.normalize('NFKD', text)
    folded = ''.join(c for c in folded if not unicodedata.combining(c))
    return ' '.join(_NON_WORD.sub(' ', folded.lower()).split())


def track_key(track: Dict[str, Any]) -> Tuple[str, str]:
    """what counts as LIKELY the same song for the already-in-this-playlist
    check. loose on purpose: "Alright", "Alright (Remastered 2015)" and
    "Alright - Radio Edit" by "Kendrick Lamar, Zacari" all land on one key.
    the user is asked, never blocked, so a false match costs a click."""
    title = str(track.get('track_name') or '')
    stripped = _FEAT.sub('', _DASH_SUFFIX.sub('', _BRACKETED.sub('', title)))
    # a title that is ALL brackets ("(Interlude)") keeps them rather than
    # collapsing to nothing and matching every other such title
    title_key = _plain(stripped) or _plain(title)
    artist = str(track.get('artist_name') or '')
    main = (split_names(_FEAT.sub('', artist)) or [''])[0]
    artist_key = _plain(main) or _plain(artist)
    if artist_key.startswith('the '):
        artist_key = artist_key[4:]
    return (artist_key, title_key)


def _origin_of(track: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    extra = track.get('extra_data')
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except (json.JSONDecodeError, TypeError):
            extra = None
    origin = extra.get('origin') if isinstance(extra, dict) else None
    if isinstance(origin, dict) and origin.get('source') and origin.get('id'):
        return (str(origin['source']), str(origin['id']))
    return None


def _names_of(track: Dict[str, Any]) -> Tuple[str, str, str]:
    return tuple(' '.join(str(track.get(k) or '').split()).casefold()
                 for k in ('track_name', 'artist_name', 'album_name'))


def _same_song(track: Dict[str, Any], row: Dict[str, Any]) -> bool:
    """exactly this song, not one LIKELY the same (track_key): by the id it
    came with when both have one, else by its exact title, artist and album.
    a heart on a song you don't own isn't "Song (Remastered)" you liked
    before (#2753)"""
    mine, theirs = _origin_of(track), _origin_of(row)
    if mine and theirs:
        return mine == theirs
    return _names_of(track) == _names_of(row)


def _stored_tracks(db: Any, playlist_id: int) -> List[Dict[str, Any]]:
    """the current rows in mirror_playlist's input shape, discovery data kept."""
    out = []
    for row in db.get_mirrored_playlist_tracks(playlist_id):
        extra = row.get('extra_data')
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except (json.JSONDecodeError, TypeError):
                extra = None
        out.append({
            'track_name': row.get('track_name') or '',
            'artist_name': row.get('artist_name') or '',
            'album_name': row.get('album_name') or '',
            'duration_ms': row.get('duration_ms') or 0,
            'image_url': row.get('image_url'),
            'source_track_id': row.get('source_track_id'),
            'extra_data': extra or None,
            # carried explicitly so a rewrite keeps each track's date added,
            # even a duplicate that shares another row's source_track_id
            'added_at': row.get('added_at'),
            # and who put it there, for a shared playlist's faces
            'added_by_profile_id': row.get('added_by_profile_id'),
            # a curated mirror's row: from the source, yours, or kept (#2506)
            'origin': row.get('origin'),
        })
    return out


def _write(
    db: Any,
    playlist: Dict[str, Any],
    tracks: List[Dict[str, Any]],
    *,
    image_url: Optional[str] = None,
    description: Optional[str] = None,
) -> None:
    if not is_curated_mirror(playlist):
        # only a curated mirror keeps where its rows came from (#2506): a copy
        # into your own playlist (Copy to My Playlists, Duplicate) starts plain
        tracks = [{k: v for k, v in t.items() if k != 'origin'} for t in tracks]
    # the mirror upsert keeps the row's image_url / description when these are
    # not passed, so a cover or description set on the playlist survives every
    # add, remove and reorder. duplicate_playlist passes them for the new row.
    saved = db.mirror_playlist(
        # a curated mirror stays its source's mirror (#2506)
        source=playlist.get('source') or USER_PLAYLIST_SOURCE,
        source_playlist_id=playlist['source_playlist_id'],
        name=playlist['name'],
        tracks=tracks,
        profile_id=int(playlist.get('profile_id') or 1),
        image_url=image_url,
        description=description,
        # the upsert takes owner as given: a curated mirror keeps its source's
        owner=playlist.get('owner'),
        edit=True,
    )
    if saved is None:
        raise RuntimeError('could not save the playlist')


def unused_name(db: Any, profile_id: int, name: str) -> str:
    """``name``, or ``name (2)``, ``(3)``... when the profile already has a
    playlist called that. copying the same playlist twice made two playlists
    with one name, and nothing told them apart (#1927)."""
    from core.playlists.naming import effective_mirrored_name
    taken = {
        str(effective_mirrored_name(p) or '').strip().casefold()
        for p in (db.get_mirrored_playlists(profile_id=int(profile_id)) or [])
        if is_user_playlist(p)
    }
    if name.casefold() not in taken:
        return name
    n = 2
    while f"{name} ({n})".casefold() in taken:
        n += 1
    return f"{name} ({n})"


def create_playlist(db: Any, profile_id: int, name: Any, is_request_list: bool = False) -> int:
    cleaned = unused_name(db, profile_id, clean_name(name))
    playlist_id = db.mirror_playlist(
        source=USER_PLAYLIST_SOURCE,
        source_playlist_id=uuid.uuid4().hex,
        name=cleaned,
        tracks=[],
        profile_id=int(profile_id),
        is_request_list=1 if is_request_list else 0,
    )
    if playlist_id is None:
        raise RuntimeError('could not create the playlist')
    kind = 'request list' if is_request_list else 'user playlist'
    logger.info("created %s '%s' (%s) for profile %s", kind, cleaned, playlist_id, profile_id)
    return int(playlist_id)


def _editable_playlists(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """this profile's user playlists plus the shared ones it may add songs to."""
    from core.playlists import collab
    rows = [p for p in db.get_mirrored_playlists(profile_id=int(profile_id)) if is_user_playlist(p)]
    for playlist, _role in collab.shared_with(db, profile_id, roles=(collab.EDITOR,)):
        playlist['shared_role'] = collab.EDITOR
        rows.append(playlist)
    return rows


def list_playlists(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """this profile's user playlists, newest edit first, for the picker. the
    shared ones it can edit come too, marked, so a song can go on them."""
    from core.playlists.naming import effective_mirrored_name
    rows = _editable_playlists(db, profile_id)
    owners = _owner_names(db, {int(p.get('profile_id') or 1) for p in rows if p.get('shared_role')})
    rows.sort(key=lambda p: str(p.get('updated_at') or p.get('mirrored_at') or ''), reverse=True)
    # Liked Songs is pinned first, like every music app pins it
    rows.sort(key=lambda p: not is_liked_playlist(p))
    return [{
        'id': p['id'],
        'name': effective_mirrored_name(p),
        'track_count': int(p.get('track_count') or 0),
        'image_url': p.get('image_url'),
        # the collage the playlists page falls back to when there's no cover of
        # its own. without it the picker drew a letter where the page drew art.
        'cover_tiles': _cover_tiles(p.get('cover_tiles')),
        'liked': is_liked_playlist(p),
        # someone else's playlist you can edit: whose it is
        'shared': bool(p.get('shared_role')),
        'owner_name': owners.get(int(p.get('profile_id') or 1)) if p.get('shared_role') else None,
    } for p in rows]


def _owner_names(db: Any, ids) -> Dict[int, str]:
    if not ids:
        return {}
    from core.playlists.collab import _profiles
    with db._get_connection() as conn:
        return {pid: f['name'] for pid, f in _profiles(conn, ids).items()}


def _cover_tiles(raw: Any) -> List[str]:
    """the cover_tiles column (json text, or NULL until the backfill runs)."""
    if isinstance(raw, list):
        tiles = raw
    else:
        try:
            tiles = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            return []
    return [t for t in tiles if isinstance(t, str) and t] if isinstance(tiles, list) else []


def add_tracks(
    db: Any,
    playlist: Dict[str, Any],
    raw_tracks: Iterable[Any],
    *,
    allow_duplicates: bool = False,
    prepend: bool = False,
    actor: Optional[int] = None,
    at: Optional[int] = None,
    exact: bool = False,
) -> Dict[str, Any]:
    """append tracks. a song already in the playlist is skipped and reported
    unless allow_duplicates, so the ui can ask "add anyway?". prepend puts
    them at the top instead (Liked Songs: newest first). ``at`` puts them in
    before that 1-based position (past the end appends). actor is the
    profile adding them: each row remembers it, and a shared playlist's
    activity says so. on a curated mirror the rows are yours (#2506): they
    stay where you put them through every refresh."""
    incoming = [t for t in (clean_track(r) for r in raw_tracks or []) if t]
    by = _actor_id(actor)
    if by is not None:
        for track in incoming:
            track['added_by_profile_id'] = by
    if is_curated_mirror(playlist):
        for track in incoming:
            track['origin'] = 'manual'
    if not incoming:
        raise UserPlaylistError('No track to add')
    with _edit_lock:
        current = _stored_tracks(db, playlist['id'])
        # key -> the copy already there, so the prompt can name it
        have = {track_key(t): t for t in current}
        added: List[Dict[str, Any]] = []
        duplicates: List[Dict[str, Any]] = []
        for track in incoming:
            key = track_key(track)
            if exact:
                # exact: the same song, not a likely one (_same_song)
                same = next((t for t in current + added if _same_song(track, t)), None)
                if same is not None and not allow_duplicates:
                    duplicates.append({'track': track, 'existing': same})
                    continue
            elif key in have and not allow_duplicates:
                duplicates.append({'track': track, 'existing': have[key]})
                continue
            have.setdefault(key, track)
            added.append(track)
        if added:
            if prepend:
                tracks = added + current
            elif at is not None:
                cut = max(0, min(len(current), int(at) - 1))
                tracks = current[:cut] + added + current[cut:]
            else:
                tracks = current + added
            _write(db, playlist, tracks)
    if added and by is not None:
        _log(db, playlist, by, 'added', len(added))
    return {
        'added': len(added),
        'duplicates': [{
            'track_name': d['track']['track_name'],
            'artist_name': d['track']['artist_name'],
            # the copy it matched, which may be spelled differently
            'existing_track_name': d['existing']['track_name'],
            'existing_artist_name': d['existing']['artist_name'],
        } for d in duplicates],
        'track_count': len(current) + len(added),
    }


def _actor_id(actor: Any) -> Optional[int]:
    try:
        return int(actor) if actor is not None else None
    except (TypeError, ValueError):
        return None


def _log(db: Any, playlist: Dict[str, Any], actor: int, action: str, count: int = 1) -> None:
    from core.playlists import collab
    collab.log(db, playlist, actor, action, count=count)


def replace_tracks(db: Any, playlist: Dict[str, Any], raw_tracks: Iterable[Any]) -> int:
    """the playlist becomes exactly these songs (a music app saving its
    edit). returns the new count."""
    incoming = [t for t in (clean_track(r) for r in raw_tracks or []) if t]
    with _edit_lock:
        _write(db, playlist, incoming)
    return len(incoming)


def add_exact_track(db: Any, playlist: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    """append one exact soundcloud upload (core/wishlist/soundcloud_exact),
    already identified: a manual match identify never redoes, carrying the
    payload so a playlist sync wishlists that exact id. one row per upload,
    keyed on source_track_id, not the loose track_key."""
    track_id = str(payload.get('id') or '')
    if not track_id:
        raise UserPlaylistError('No track to add')
    artists = payload.get('artists') or []
    first = artists[0] if artists else {}
    artist = first.get('name') if isinstance(first, dict) else str(first or '')
    images = (payload.get('album') or {}).get('images') or []
    image = images[0].get('url') if images and isinstance(images[0], dict) else None
    with _edit_lock:
        current = _stored_tracks(db, playlist['id'])
        if any(str(t.get('source_track_id') or '') == track_id for t in current):
            return {'added': False, 'already_present': True, 'track_count': len(current)}
        current.append({
            'track_name': str(payload.get('name') or ''),
            'artist_name': artist or '',
            'album_name': '',
            'duration_ms': int(payload.get('duration_ms') or 0),
            'image_url': image,
            'source_track_id': track_id,
            'extra_data': {
                'discovered': True,
                'manual_match': True,
                'provider': 'soundcloud_exact',
                'confidence': 1.0,
                'matched_data': payload,
            },
        })
        _write(db, playlist, current)
    return {'added': True, 'already_present': False, 'track_count': len(current)}


def remove_track(db: Any, playlist: Dict[str, Any], position: int, *, actor: Optional[int] = None) -> int:
    """drop the track at a 1-based position; returns the new count."""
    with _edit_lock:
        current = _stored_tracks(db, playlist['id'])
        if not 1 <= int(position) <= len(current):
            raise UserPlaylistError('That track is not in the playlist')
        gone = current.pop(int(position) - 1)
        if is_curated_mirror(playlist) and (gone.get('origin') or 'source') != 'manual':
            # a source song you took out stays out, refresh after refresh
            db.hide_curated_source_track(playlist['id'], gone.get('source_track_id'))
        _write(db, playlist, current)
    if _actor_id(actor) is not None:
        _log(db, playlist, _actor_id(actor), 'removed', 1)
    return len(current)


def reorder_tracks(db: Any, playlist: Dict[str, Any], order: Iterable[Any], *,
                   actor: Optional[int] = None) -> None:
    """order is every current 1-based position, each once, in the new order.
    a stale list (someone added a track since) is refused, not guessed at."""
    try:
        positions = [int(p) for p in order]
    except (TypeError, ValueError):
        raise UserPlaylistError('Bad track order') from None
    with _edit_lock:
        current = _stored_tracks(db, playlist['id'])
        if sorted(positions) != list(range(1, len(current) + 1)):
            raise UserPlaylistError('The playlist changed, reload it and try again')
        _write(db, playlist, [current[p - 1] for p in positions])
    if _actor_id(actor) is not None and positions != sorted(positions):
        _log(db, playlist, _actor_id(actor), 'reordered')


def remove_matching(db: Any, playlist: Dict[str, Any], raw_tracks: Iterable[Any], *,
                    actor: Optional[int] = None, exact: bool = False) -> Dict[str, Any]:
    """drop every row that is LIKELY one of these songs (track_key), for the
    picker's untick and for unliking; ``exact``: only rows that are exactly
    one of them (_same_song). returns how many went."""
    tracks = [t for t in (clean_track(r) for r in raw_tracks or []) if t]
    keys = {track_key(t) for t in tracks}
    if not keys:
        raise UserPlaylistError('No track to remove')
    with _edit_lock:
        current = _stored_tracks(db, playlist['id'])
        if exact:
            kept = [t for t in current if not any(_same_song(x, t) for x in tracks)]
        else:
            kept = [t for t in current if track_key(t) not in keys]
        removed = len(current) - len(kept)
        if removed:
            _write(db, playlist, kept)
    if removed and _actor_id(actor) is not None:
        _log(db, playlist, _actor_id(actor), 'removed', removed)
    return {'removed': removed, 'track_count': len(kept)}


def membership(db: Any, profile_id: int, raw_tracks: Iterable[Any]) -> Dict[str, Any]:
    """for the picker's ticks: how many of these songs each of the profile's
    playlists (and the shared ones it edits) already has. only playlists that
    have at least one are listed."""
    keys = {track_key(t) for t in (clean_track(r) for r in raw_tracks or []) if t}
    counts: Dict[int, int] = {}
    if keys:
        for p in _editable_playlists(db, profile_id):
            have = {track_key(t) for t in _stored_tracks(db, p['id'])}
            hit = len(keys & have)
            if hit:
                counts[int(p['id'])] = hit
    return {'total': len(keys), 'playlists': counts}


def liked_playlist(db: Any, profile_id: int, *, create: bool = False) -> Optional[Dict[str, Any]]:
    """the profile's Liked Songs, made on first use when create is set."""
    for p in db.get_mirrored_playlists(profile_id=int(profile_id)):
        if is_liked_playlist(p):
            return p
    if not create:
        return None
    playlist_id = db.mirror_playlist(
        source=USER_PLAYLIST_SOURCE,
        source_playlist_id=LIKED_SOURCE_ID,
        name=LIKED_NAME,
        tracks=[],
        profile_id=int(profile_id),
        description='Songs you liked, newest first.',
    )
    if playlist_id is None:
        raise RuntimeError('could not make Liked Songs')
    logger.info("made Liked Songs (%s) for profile %s", playlist_id, profile_id)
    return db.get_mirrored_playlist(playlist_id, profile_id=int(profile_id))


def like(db: Any, profile_id: int, raw_tracks: Iterable[Any], *, exact: bool = False) -> Dict[str, Any]:
    """heart these songs. one already liked stays where it is. ``exact``:
    already liked means this very song (_same_song), not a likely one"""
    playlist = liked_playlist(db, profile_id, create=True)
    raw_tracks = list(raw_tracks)
    from core.playlists import apart
    apart.liked(db, profile_id, raw_tracks)
    result = add_tracks(db, playlist, raw_tracks, prepend=True, actor=profile_id, exact=exact)
    return {'id': int(playlist['id']), 'added': result['added'], 'track_count': result['track_count']}


def unlike(db: Any, profile_id: int, raw_tracks: Iterable[Any], *, exact: bool = False) -> Dict[str, Any]:
    playlist = liked_playlist(db, profile_id)
    if not playlist:
        return {'id': None, 'removed': 0, 'track_count': 0}
    result = remove_matching(db, playlist, raw_tracks, exact=exact)
    return {'id': int(playlist['id']), **result}


def copy_mirror(db: Any, mirror: Dict[str, Any], profile_id: int, name: Any = None) -> Dict[str, Any]:
    """make a mirrored playlist one of yours: a new user playlist with its
    tracks (identify matches and dates added kept), cover and description.
    the mirror stays as it is, still syncing from its source."""
    from core.playlists.naming import effective_mirrored_name
    new_name = clean_name(name if name is not None else effective_mirrored_name(mirror) or 'Playlist')
    image = mirror.get('image_url')
    # a remote poster copies over, and so does the picture of one followed on
    # another server; anything else (a media-server path) would not load as a
    # cover, and the collage covers it anyway
    image = image if isinstance(image, str) and image.startswith(
        ('http://', 'https://', '/api/playlist-covers/')) else None
    with _edit_lock:
        new_name = unused_name(db, int(profile_id), new_name)
        new_id = create_playlist(db, int(profile_id), new_name)
        new_playlist = db.get_mirrored_playlist(new_id, profile_id=int(profile_id))
        if not new_playlist:
            raise RuntimeError('could not copy the playlist')
        _write(
            db, new_playlist, _stored_tracks(db, mirror['id']),
            image_url=image,
            description=mirror.get('description'),
        )
    logger.info("copied mirror '%s' (%s) into user playlist '%s' (%s)",
                mirror.get('name'), mirror['id'], new_name, new_id)
    return {'id': int(new_id), 'name': new_name}


def keep_list(db: Any, profile_id: int, name: Any, tracks: List[Dict[str, Any]],
              description: Optional[str] = None) -> Dict[str, Any]:
    """a list of songs from somewhere else as one of your own playlists, in one
    go. nothing ties it to where it came from"""
    kept = [t for t in (clean_track(raw) for raw in tracks) if t]
    if not kept:
        raise UserPlaylistError("There's no song in it to copy")
    with _edit_lock:
        new_id = create_playlist(db, int(profile_id), name)
        playlist = db.get_mirrored_playlist(new_id, profile_id=int(profile_id))
        if not playlist:
            raise RuntimeError('could not copy the playlist')
        _write(db, playlist, kept, description=description or None)
    return db.get_mirrored_playlist(new_id, profile_id=int(profile_id)) or playlist


# ── cover, description, duplicate ─────────────────────────────────────────


def cover_dir(base_dir: Optional[str] = None, *, mkdir: bool = True) -> str:
    """where uploaded playlist covers live: the data folder's
    playlist_covers (core/data_dir.py), or the env var. callers pass the app
    folder as base_dir, which is where they used to be (storage/), and is
    replaced by an update on a native install; any other base_dir keeps the
    old storage/ layout under it (tests)."""
    d = os.environ.get("SOULSYNC_PLAYLIST_COVER_DIR")
    if not d:
        from core.data_dir import APP_ROOT, _norm, playlist_cover_dir
        if not base_dir or _norm(base_dir) == _norm(APP_ROOT):
            d = playlist_cover_dir()
        else:
            d = os.path.join(str(base_dir), "storage", "playlist_covers")
    if mkdir:
        os.makedirs(d, exist_ok=True)
    return d


def cover_path(playlist_id: int, base_dir: Optional[str] = None, *, mkdir: bool = True) -> str:
    # fixed name, no user input in the path: nothing to traverse.
    return os.path.join(cover_dir(base_dir, mkdir=mkdir), f"user-{int(playlist_id)}.webp")


def cover_url(playlist_id: int) -> str:
    # cache-buster so a re-uploaded cover shows up without a hard refresh.
    return f"/api/user-playlists/{int(playlist_id)}/cover?v={int(time.time())}"


def _encode_cover(raw: bytes) -> bytes:
    from PIL import Image, ImageOps
    try:
        img = Image.open(io.BytesIO(raw))
        img.verify()
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        img = ImageOps.fit(img.convert("RGBA"), (COVER_SIDE, COVER_SIDE), method=Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "WEBP", quality=88)
        return out.getvalue()
    except Exception:
        raise UserPlaylistError("That file isn't an image we can read") from None


def set_cover_upload(db: Any, playlist: Dict[str, Any], file_storage: Any,
                     *, base_dir: Optional[str] = None) -> str:
    """multipart upload -> square webp on disk, row points at the serve endpoint."""
    raw = file_storage.read(COVER_MAX_BYTES + 1)
    if len(raw) > COVER_MAX_BYTES:
        raise UserPlaylistError("That image is over 3 MB")
    if not raw:
        raise UserPlaylistError("No image")
    data = _encode_cover(raw)
    path = cover_path(playlist['id'], base_dir)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    url = cover_url(playlist['id'])
    _save_custom_cover(db, playlist, url)
    return url


def _save_custom_cover(db: Any, playlist: Dict[str, Any], url: str) -> None:
    """the user's pick, on any playlist (#2280): marked custom so a refresh
    from the source leaves it, with the source's own poster kept for restore."""
    if not db.set_mirrored_playlist_custom_cover(
        playlist['id'], url, profile_id=playlist.get('profile_id'),
    ):
        raise RuntimeError('could not save the cover')


def set_cover_url(db: Any, playlist: Dict[str, Any], url: Any) -> str:
    """point the cover at a remote image. http(s) only: nothing local, nothing
    scriptable, and the <img> tag was never going to load it anyway."""
    cleaned = str(url or '').strip()
    if len(cleaned) > MAX_COVER_URL_LENGTH:
        raise UserPlaylistError('That URL is too long')
    if not cleaned.startswith(('http://', 'https://')):
        raise UserPlaylistError('Cover needs an http(s) image URL')
    _save_custom_cover(db, playlist, cleaned)
    return cleaned


def set_cover_from_track(db: Any, playlist: Dict[str, Any], position: Any) -> str:
    """borrow a track's artwork for the cover. position is 1-based, as the
    detail payload numbers them."""
    try:
        pos = int(position)
    except (TypeError, ValueError):
        raise UserPlaylistError('Pick a track from the playlist') from None
    tracks = _stored_tracks(db, playlist['id'])
    if not 1 <= pos <= len(tracks):
        raise UserPlaylistError('Pick a track from the playlist')
    art = tracks[pos - 1].get('image_url')
    if not art:
        raise UserPlaylistError('That track has no artwork')
    _save_custom_cover(db, playlist, art)
    return art


def remove_cover_file(playlist_id: int, base_dir: Optional[str] = None) -> None:
    """best-effort delete of a playlist's cover file: an upload, or a generated
    cover and any preview left over. a no-op for playlists with neither."""
    try:
        os.remove(cover_path(playlist_id, base_dir))
    except OSError:
        pass
    from core.playlists import cover_art
    cover_art.discard_preview(playlist_id, base_dir)


def clear_cover(db: Any, playlist: Dict[str, Any], *, base_dir: Optional[str] = None) -> None:
    """back to the original cover (#2281): the source's own poster, or none
    and the views fall back to the collage. the uploaded or generated file,
    if there ever was one, is deleted best-effort."""
    if not db.restore_mirrored_playlist_source_cover(
        playlist['id'], profile_id=playlist.get('profile_id'),
    ):
        raise RuntimeError('could not clear the cover')
    try:
        os.remove(cover_path(playlist['id'], base_dir, mkdir=False))
    except OSError:
        pass


def carry_cover_file(db: Any, from_id: int, playlist: Dict[str, Any],
                     *, base_dir: Optional[str] = None) -> None:
    """a copy whose cover is the original's local file gets its own copy of
    the file, so deleting or restoring the original never breaks it."""
    image = str(playlist.get('image_url') or '')
    if not image.startswith(f"/api/user-playlists/{int(from_id)}/cover"):
        return
    src = cover_path(from_id, base_dir, mkdir=False)
    if os.path.isfile(src):
        shutil.copyfile(src, cover_path(playlist['id'], base_dir))
        url = cover_url(playlist['id'])
        if playlist.get('custom_cover'):
            db.set_mirrored_playlist_custom_cover(playlist['id'], url, profile_id=playlist.get('profile_id'))
        else:
            db.set_mirrored_playlist_image_url(playlist['id'], url, profile_id=playlist.get('profile_id'))
    else:
        db.restore_mirrored_playlist_source_cover(playlist['id'], profile_id=playlist.get('profile_id'))


def rename_playlist(db: Any, playlist: Dict[str, Any], name: Any) -> str:
    """a new name for one of your playlists. Liked Songs keeps its own, that's
    what everyone calls it."""
    if is_liked_playlist(playlist):
        raise UserPlaylistError("Liked Songs can't be renamed")
    cleaned = clean_name(name)
    if not db.set_mirrored_playlist_custom_name(playlist['id'], cleaned, profile_id=playlist.get('profile_id')):
        raise RuntimeError('could not save the name')
    return cleaned


def tell_removed(playlist: Optional[Dict[str, Any]]) -> None:
    """somebody deleted it: plugins that listen for that hear it"""
    if playlist:
        from core.plugins.background import heard
        heard("playlist_removed", {"playlist_name": playlist.get('custom_name') or playlist.get('name'),
                                   "playlist_id": playlist.get('id')}, playlist.get('profile_id'))


def delete_playlist(db: Any, playlist: Dict[str, Any], base_dir: Optional[str]) -> None:
    """the playlist and its cover go. no song's file does."""
    if is_liked_playlist(playlist):
        raise UserPlaylistError("Liked Songs can't be deleted")
    if not db.delete_mirrored_playlist(playlist['id'], profile_id=playlist.get('profile_id')):
        raise RuntimeError('could not delete the playlist')
    remove_cover_file(playlist['id'], base_dir)
    tell_removed(playlist)


def set_description(db: Any, playlist: Dict[str, Any], description: Any) -> str:
    """one short blurb on the playlist. blank clears it."""
    cleaned = re.sub(r'\n{3,}', '\n\n', str(description or '').strip())[:MAX_DESCRIPTION_LENGTH]
    if not db.set_mirrored_playlist_description(
        playlist['id'], cleaned or None, profile_id=playlist.get('profile_id'),
    ):
        raise RuntimeError('could not save the description')
    return cleaned


def duplicate_playlist(db: Any, playlist: Dict[str, Any], name: Any = None,
                       *, base_dir: Optional[str] = None,
                       profile_id: Optional[int] = None) -> Dict[str, Any]:
    """a full copy under a new id: tracks (with their identify matches),
    cover and description. the copy is independent from here on. profile_id
    is who gets the copy (someone copying a playlist shared with them);
    the owner when not given."""
    owner = int(profile_id) if profile_id is not None else int(playlist.get('profile_id') or 1)
    if name is not None:
        new_name = clean_name(name)
    else:
        new_name = str(playlist.get('name') or 'Playlist')
        if not new_name.endswith(' (copy)'):
            new_name = f"{new_name} (copy)"
        new_name = ' '.join(new_name.split())[:MAX_NAME_LENGTH]
    with _edit_lock:
        new_id = create_playlist(db, owner, new_name)
        new_playlist = db.get_mirrored_playlist(new_id, profile_id=owner)
        if not new_playlist:
            raise RuntimeError('could not copy the playlist')
        # an uploaded cover points at the old playlist's serve endpoint, so
        # the copy gets its own file; a remote URL or track art is just copied.
        src_image = playlist.get('image_url')
        new_image_url = src_image
        old_prefix = f"/api/user-playlists/{int(playlist['id'])}/cover"
        if src_image and src_image.startswith(old_prefix):
            src_file = cover_path(playlist['id'], base_dir)
            if os.path.isfile(src_file):
                shutil.copyfile(src_file, cover_path(new_id, base_dir))
                new_image_url = cover_url(new_id)
            else:
                new_image_url = None  # file's gone; don't point the copy at a 404
        _write(
            db, new_playlist, _stored_tracks(db, playlist['id']),
            image_url=new_image_url,
            description=playlist.get('description'),
        )
    logger.info("duplicated user playlist '%s' (%s) -> '%s' (%s)",
                playlist.get('name'), playlist['id'], new_name, new_id)
    return {'id': int(new_id), 'name': new_name}
