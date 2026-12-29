"""Discover endpoints - lifted from web_server.py.

the discover page's backend mass: shelves, daily mixes, stations,
resolve-playable, genre explorer + deep-dive, seasonal, release radar,
discovery weekly, hidden gems, curated storage reads, the recs family,
and the personalized manager builder. the image-cache/image-proxy and
music blocklist families ride along - they sat inside the band and are
thin and self-contained.

bodies byte-identical; only the decorator changed and the rebindable
clients/workers became getters.
"""

import functools
import hashlib
import json
import os
import random
import threading
import time
from datetime import datetime, timedelta

import re
import types

import requests
from flask import Blueprint, Response, jsonify, make_response, redirect, request, send_file

from api.source_playlists import (
    _get_deezer_client,
    _get_metadata_fallback_client,
    _get_metadata_fallback_source,
    _save_source_bubble_snapshot,
)
from core.connect.device_access import device_playback
from core.discovery import shelf_store
from core.discovery.hero import get_discover_hero as _discover_hero_get
from core.discovery.blocked import (  # noqa: E402
    ARTISTS, GRAPH, NAMES, WORKS, hide_blocked_in_response as _hide_blocked,
)
from core.discovery.explain import (  # noqa: E402
    consensus_confidence as _consensus_confidence, explanation as _explanation,
)
from core.library.service_search import _search_service
from core.metadata import normalize_image_url as fix_artist_image_url
from core.i18n import request_language as _request_language
from core.i18n import tr as _i18n_tr
from core.metadata.artwork import usable_image_url
from core.metadata.cache import get_metadata_cache
from core.profile_context import admin_only, get_current_profile_id
from core.runtime_state import download_batches, tasks_lock
from core.spotify_client import _is_globally_rate_limited as _spotify_rate_limited
from utils.logging_config import get_logger
from core.permissions import requires, signed_in

logger = get_logger("web_server")

# ── the shelf cache: applied at import time, so it lives HERE, not injected ──
# Cache the discover shelf payloads per (path+query, profile) for 30 minutes;
# the warmer recomputes in the background so users only hit warm answers.
_DISCOVER_SHELF_CACHE = {}
_DISCOVER_SHELF_TTL_S = 1800
# bumped when the words inside a shelf answer change: the kept answers on disk
# are keyed by this, so an older copy with the previous language is not served
_SHELF_FORMAT = 2
# one request at a time computes a shelf; the others asking for it wait for
# that answer instead of reading the library again next to it
_discover_shelf_builds = {}
_discover_shelf_guard = threading.Lock()


def _shelf_database():
    """The database the kept answers live next to; None when it can't be had,
    which leaves the shelf to answer for itself."""
    try:
        return get_database()
    except Exception:  # noqa: BLE001
        return None


# A TTL alone leaves every profile, query and generation resident until
# expiry. Bound both payload bytes and the number of keys held per process.
_MAX_SHELVES = 256
_MAX_SHELF_BYTES = 32 * 1024 * 1024


def shelf_counts():
    with _discover_shelf_guard:
        return {"shelves": len(_DISCOVER_SHELF_CACHE),
                "shelf_bytes": sum(len(v[1][0]) for v in _DISCOVER_SHELF_CACHE.values()),
                "shelf_builds": len(_discover_shelf_builds)}


def _remember_shelf(key, answer):
    now = time.time()
    cache = _DISCOVER_SHELF_CACHE
    with _discover_shelf_guard:
        cache.pop(key, None)
        for stale in [k for k, v in cache.items() if v[0] <= now]:
            del cache[stale]
        size = len(answer[0])
        if size > _MAX_SHELF_BYTES:
            return
        size += sum(len(v[1][0]) for v in cache.values())
        while cache and (len(cache) >= _MAX_SHELVES or size > _MAX_SHELF_BYTES):
            size -= len(cache.pop(next(iter(cache)))[1][0])
        cache[key] = (now + _DISCOVER_SHELF_TTL_S, answer)


#: a visit that waited longer than this keeps its answer for a restart too
_SLOW_SHELF_S = 3.0
_VISIT_KEPT_S = 2 * 3600.0


def _store_shelf(key, resp, warmed, took=0.0):
    if resp.status_code != 200:
        return
    answer = (resp.get_data(), resp.status_code, resp.content_type)
    _remember_shelf(key, answer)
    # only what the warmer asks for: it asks again, so a kept answer is
    # replaced soon after it is served. a slow visit doesn't wait for the
    # sweep to get there (#2816), but its answer isn't good for days
    kept = [answer[0].decode("utf-8"), answer[1], answer[2]] if warmed else None
    if not warmed and took > _SLOW_SHELF_S:
        from core.discovery.warm_scope import renews
        if renews(key[1]):
            kept = [answer[0].decode("utf-8"), answer[1], answer[2], time.time() + _VISIT_KEPT_S]
    if kept:
        shelf_store.save(_shelf_database(), f"shelf_{key[0]}", key, kept)


def shelf_key(name, path, profile_id, extra, language):
    """what a shelf answer is kept under, in memory and on disk"""
    return (name, path, profile_id, extra, language, _SHELF_FORMAT)


def _kept_shelf(key, *, remember=True):
    """The warmer's last answer, from before a restart or a late sweep."""
    kept = shelf_store.load(_shelf_database(), f"shelf_{key[0]}", key)
    if not kept or (len(kept) > 3 and time.time() > kept[3]):
        return None
    answer = (kept[0].encode("utf-8"), kept[1], kept[2])
    if remember:
        _remember_shelf(key, answer)
    return answer


def _discover_shelf_cache(key_extra=None):
    def deco(fn):

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            extra = key_extra() if key_extra else None
            # the language rides in the key: a shelf now carries text the
            # server translated (the shared-history note, the reason label),
            # and one reader's language must not be served to the next
            key = shelf_key(fn.__name__, request.full_path, get_current_profile_id(), extra,
                            _request_language())
            from core.discovery.warm_refresh import refreshing
            warm = refreshing()

            def cached():
                hit = _DISCOVER_SHELF_CACHE.get(key)
                return hit[1] if hit and time.time() < hit[0] else None

            def reply(answer):
                return Response(answer[0], status=answer[1], content_type=answer[2])

            # A valid answer stays available throughout the warm refresh.
            initial = cached()
            if initial and not warm:
                return reply(initial)
            with _discover_shelf_guard:
                building = _discover_shelf_builds.setdefault(key, [threading.Lock(), 0])
                building[1] += 1
            try:
                if not warm and building[0].locked():
                    # After a restart, a sweep can already be rebuilding a
                    # shelf that has a valid disk copy. Do not queue readers
                    # behind it or overwrite a just-refreshed memory entry.
                    kept = _kept_shelf(key, remember=False)
                    if kept:
                        return reply(cached() or kept)
                with building[0]:
                    found = cached()
                    if warm:
                        # Refresh even inside the TTL, except when a concurrent
                        # builder already supplied a fresh answer.
                        if found and found is not initial:
                            return reply(found)
                    else:
                        found = found or _kept_shelf(key)
                        if found:
                            return reply(found)
                    began = time.monotonic()
                    resp = make_response(fn(*args, **kwargs))
                    _store_shelf(key, resp, warmed=warm, took=time.monotonic() - began)
                    return resp
            finally:
                with _discover_shelf_guard:
                    building[1] -= 1
                    if not building[1]:
                        _discover_shelf_builds.pop(key, None)
        return wrapper
    return deco


def invalidate_discover_shelf_cache(prefix=None):
    """Drop cached shelf responses. Called after curation stores new content.

    the cache is keyed by (handler, query, profile, extra); a prefix drops one
    handler's entries and no prefix drops everything. without this a freshly
    curated generation sat behind a 30-minute-old response, which looked
    exactly like curation having done nothing.
    """
    shelf_store.drop(_shelf_database(), "shelf_*" if prefix is None else f"shelf_{prefix}")
    with _discover_shelf_guard:
        if prefix is None:
            _DISCOVER_SHELF_CACHE.clear()
            return
        for key in [k for k in _DISCOVER_SHELF_CACHE if k[0] == prefix]:
            _DISCOVER_SHELF_CACHE.pop(key, None)


def _discover_bylt_key():
    """The BYLT cache key's extra: active source + stored generation id.

    the key used to carry neither, so a source switch or a fresh generation
    kept serving the previous answer for up to half an hour. reading the
    generation id here is one indexed row and it makes the cache follow the
    content instead of the clock. the taste fingerprint rides along so a
    more/less answer re-ranks the shelf on the next request, the way the
    other re-ranked shelves do.
    """
    try:
        from core.discovery.bylt_store import read_generation
        from core.discovery.feedback import Taste
        source = _get_active_discovery_source()
        gen = read_generation(get_database(), get_current_profile_id()) or {}
        taste = Taste.load(get_database(), get_current_profile_id()).fingerprint()
        return f"{source}:{gen.get('generation_id') or 'none'}:{taste}"
    except Exception:
        return 'unknown'


def _profile_dial():
    """This profile's adventurousness: its own dial, else the global default."""
    from core.discovery.adventurousness import profile_level
    cfg = config_manager
    if cfg is None:
        from core.settings import config_manager as cfg
    return profile_level(get_database(), get_current_profile_id(), cfg)


def _discover_dial_key():
    # The dial re-ranks similar-artists live; committing it must bust the key.
    # Per profile: one person's dial never re-ranks another's shelf.
    try:
        return str(_profile_dial())
    except Exception:
        return '0.3'


def _discover_source_key():
    """The active metadata source, for shelves drawn from it. without it a
    source switch kept serving the old source's ids until the warmer's next
    pass or the 30-minute ttl (review 5 W3-TB-3)."""
    try:
        return _get_active_discovery_source()
    except Exception:
        return 'unknown'


def _discover_taste_key():
    """What this profile told discovery, for shelves made from its listening:
    an answer, or something left out of its taste, makes them again."""
    try:
        from core.discovery.feedback import Taste
        return Taste.load(get_database(), get_current_profile_id()).fingerprint()
    except Exception:
        return 'unknown'


def _discover_rank_key():
    """The two re-ranked artist shelves: the dial, and this profile's more /
    less feedback, so an answer re-ranks that profile's shelf and no other."""
    from core.discovery.feedback import Taste
    return (_discover_dial_key(),
            Taste.load(get_database(), get_current_profile_id()).fingerprint())


# injected by configure()
get_database = None
config_manager = None
download_orchestrator = None
_get_active_discovery_source = None


def _catalogue_name_key(name):
    """The catalogue's folded artist key. SQLite's LOWER() is ASCII-only, so a
    stored "Björk" never answered a searched "björk" (iss29-D13)."""
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ""))

_spotify_client = None
_tidal_client = None
_hydrabase_client = None
_hydrabase_worker = None
_lastfm_worker = None
_dev_mode_enabled = None
_is_hydrabase_active = None


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"discover_routes.configure: unknown dep {name!r}")
        g[name] = value


bp = Blueprint('discover_routes', __name__)

from core.single_flight import SingleFlight  # noqa: E402

# hidden gems, one draw per profile and library scope at a time (#2816)
_hidden_gems_builds = SingleFlight("discover-hidden-gems")


def create_blueprint():
    return bp

@bp.route('/api/discover/stations', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'stations': ARTISTS, 'stations[].with': NAMES, 'stations[].related': NAMES})
def get_recommended_stations():
    """Recommended Stations - the user's heaviest recent artists as one-click
    artist radio (startArtistRadioById plays the library's own tracks)."""
    try:
        from core.discovery.stations import build_stations
        stations = build_stations(get_database(), get_current_profile_id())
        return jsonify({"success": True, "stations": stations})
    except Exception as e:
        logger.error(f"[Discover] stations failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/layout', methods=['GET'])
@requires("music.discover")
def get_discover_layout():
    """The profile's discover page layout: saved rows merged over the
    defaults, so newly shipped sections appear. Empty saved layout ==
    exactly the current page order."""
    try:
        from core.discovery import layout as layout_mod
        db = get_database()
        saved = db.get_discovery_layout(get_current_profile_id())
        response = jsonify({"success": True,
                            "sections": layout_mod.merge_over_defaults(saved)})
        # The user edits this in the layout modal: a cached copy would show
        # the pre-save order until it expires.
        response.headers['Cache-Control'] = 'no-store'
        return response
    except Exception as e:
        logger.error(f"[Discover] layout read failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/layout', methods=['PUT'])
@requires("music.discover")
def save_discover_layout():
    """Replace the profile's discover page layout. Unknown section ids and
    missing sections are 400s; duplicates are deduped; invalid zones fall
    back to the section's default zone."""
    try:
        from core.discovery import layout as layout_mod
        data = request.get_json(silent=True) or {}
        try:
            entries = layout_mod.sanitize(data.get('sections'))
        except layout_mod.LayoutValidationError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        db = get_database()
        if not db.save_discovery_layout(get_current_profile_id(), entries):
            return jsonify({"success": False, "error": "could not save layout"}), 500
        return jsonify({"success": True, "sections": entries})
    except Exception as e:
        logger.error(f"[Discover] layout save failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/stations/<artist_id>/snapshot', methods=['POST'])
@requires("music.discover")
@_hide_blocked({'snapshot.tracks': WORKS})
def get_station_snapshot(artist_id):
    """A finite, inspectable preview of one station.

    the card only ever offered endless radio, so there was nothing to select,
    download or sync - the queue lived in the player and kept refilling. this
    returns a bounded list of library tracks for the seed and stores it, so a
    selection cannot move under an open dialog.

    it is side-effect free with respect to playback: nothing here starts audio,
    pauses audio or touches the current queue. pass refresh=1 to cut a new
    revision on purpose.
    """
    try:
        from core.discovery.stations import build_station_snapshot
        refresh = str(request.args.get('refresh', '')).lower() in ('1', 'true', 'yes')
        snapshot = build_station_snapshot(
            get_database(), artist_id, get_current_profile_id(), refresh=refresh)
        return jsonify({"success": True, "snapshot": snapshot})
    except Exception as e:
        logger.error(f"[Discover] station snapshot failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/resolve-playable', methods=['POST'])
@requires("music.access")
def resolve_playable_endpoint():
    """Match a mix's artist/title list against owned tracks so the player can
    play what the user already has (window.playTrackList wants file_path
    rows). The missing remainder stays with the download button."""
    try:
        from core.discovery.playable import resolve_playable_tracks
        payload = request.get_json(silent=True) or {}
        wanted = payload.get('tracks')
        if not isinstance(wanted, list):
            return jsonify({"success": False, "error": "tracks list required"}), 400
        result = resolve_playable_tracks(get_database(), wanted)
        result["success"] = "error" not in result
        return jsonify(result)
    except Exception as e:
        logger.error(f"[Discover] resolve-playable failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover_downloads/snapshot', methods=['POST'])
@requires("music.discover")
def save_discover_download_snapshot():
    """
    Saves a snapshot of current discover download state for persistence across page refreshes.
    """
    return _save_source_bubble_snapshot("downloads", "No download data provided", "discover_downloads", "downloads", "discover download snapshot", "downloads")

@bp.route('/api/discover_downloads/hydrate', methods=['GET'])
@requires("music.discover")
def hydrate_discover_downloads():
    """
    Loads discover downloads with live status by cross-referencing snapshots with active processes.
    """
    try:
        from datetime import datetime, timedelta

        db = get_database()
        snapshot = db.get_bubble_snapshot('discover_downloads', profile_id=get_current_profile_id())

        # Load snapshot if it exists
        if not snapshot:
            return jsonify({
                'success': True,
                'downloads': {},
                'message': 'No snapshots found'
            })

        saved_downloads = snapshot['data']
        snapshot_time = snapshot['timestamp']

        # Clean up old snapshots (older than 48 hours)
        try:
            if snapshot_time:
                snapshot_dt = datetime.fromisoformat(snapshot_time.replace('Z', '+00:00'))
                cutoff = datetime.now() - timedelta(hours=48)
                if snapshot_dt < cutoff:
                    logger.info(f"Cleaning up old discover download snapshot from {snapshot_time}")
                    db.delete_bubble_snapshot('discover_downloads', profile_id=get_current_profile_id())
                    return jsonify({
                        'success': True,
                        'downloads': {},
                        'message': 'Old snapshot cleaned up'
                    })
        except ValueError as e:
            logger.error(f"Error checking discover snapshot age: {e}")

        # Get current active download processes for live status
        current_processes = {}
        try:
            with tasks_lock:
                for batch_id, batch_data in download_batches.items():
                    if batch_data.get('phase') not in ['complete', 'error', 'cancelled']:
                        playlist_id = batch_data.get('playlist_id')
                        if playlist_id:
                            current_processes[playlist_id] = {
                                'status': 'in_progress' if batch_data.get('phase') == 'downloading' else 'analyzing',
                                'batch_id': batch_id,
                                'phase': batch_data.get('phase')
                            }
        except Exception as e:
            logger.error(f"Error fetching active processes for discover download hydration: {e}")

        # If no active processes exist, the app likely restarted - clean up snapshots
        if not current_processes:
            logger.warning("No active processes found - app likely restarted, cleaning up discover download snapshot")
            db.delete_bubble_snapshot('discover_downloads', profile_id=get_current_profile_id())
            return jsonify({
                'success': True,
                'downloads': {},
                'message': 'No active processes - returning empty downloads'
            })

        # Update download statuses with live data
        hydrated_downloads = {}
        for playlist_id, download_data in saved_downloads.items():
            # Determine current live status
            if playlist_id in current_processes:
                process_info = current_processes[playlist_id]
                live_status = 'in_progress'
                logger.info(f"Found active process for discover download {playlist_id}: {process_info['phase']}")
            else:
                # No active process - likely completed
                live_status = 'completed'
                logger.warning(f"No active process for discover download {playlist_id} - marking as completed")

            # Create updated download entry
            hydrated_downloads[playlist_id] = {
                'name': download_data.get('name'),
                'type': download_data.get('type'),
                'status': live_status,
                'virtualPlaylistId': playlist_id,
                'imageUrl': download_data.get('imageUrl'),
                'startTime': download_data.get('startTime', datetime.now().isoformat())
            }

        download_count = len(hydrated_downloads)
        active_count = sum(1 for d in hydrated_downloads.values() if d['status'] == 'in_progress')
        completed_count = sum(1 for d in hydrated_downloads.values() if d['status'] == 'completed')

        logger.info(f"Hydrated {download_count} discover downloads: {active_count} active, {completed_count} completed")

        return jsonify({
            'success': True,
            'downloads': hydrated_downloads,
            'stats': {
                'total_downloads': download_count,
                'active_downloads': active_count,
                'completed_downloads': completed_count
            }
        })

    except Exception as e:
        logger.error(f"Error hydrating discover downloads: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@bp.route('/api/discover/hero', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS, 'artists[].explanation.seeds': NAMES})
def get_discover_hero():
    return _discover_hero_get()


_discover_taste_cache = {}            # profile_id -> (expiry_ts, {genre: 0..1})
# Genre/novelty weights now come from adventurousness_weights(dial) (core.discovery) — the dial blends
# them, single source of truth — instead of the old fixed _DISCOVER_GENRE_WEIGHT / _NOVELTY_PENALTY.


def _discover_genre_taste(database, profile_id):
    """Cached genre-taste profile for a profile — ``{genre_lower: 0..1}`` from the genres of your
    top-played artists, weighted by plays. Cached 5 min (it changes slowly) so the live dial-drag
    re-fetch doesn't recompute it. Fail-soft -> ``{}`` (no genre data -> no boost, never a penalty)."""
    now = time.time()
    cached = _discover_taste_cache.get(profile_id)
    if cached and now < cached[0]:
        return cached[1]
    from core.personalized_playlists import PersonalizedPlaylistsService
    profile = PersonalizedPlaylistsService(database).genre_taste_profile(profile_id)
    _discover_taste_cache[profile_id] = (now + 300, profile)
    return profile


def _discover_primary_genre(item):
    """First genre of a discover candidate for diversity grouping — its ``genres`` may be a JSON
    string, an already-parsed list, or missing. Returns a normalized genre string or None."""
    g = item.get('genres')
    if isinstance(g, str):
        try:
            g = json.loads(g)
        except (ValueError, TypeError):
            g = None
    if isinstance(g, list) and g and isinstance(g[0], str) and g[0].strip():
        return g[0].strip().lower()
    return None


@bp.route('/api/discover/similar-artists', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS, 'artists[].explanation.seeds': NAMES})
@_discover_shelf_cache(key_extra=_discover_rank_key)
def get_discover_similar_artists():
    """Get all recommended similar artists (basic data, no enrichment for speed)"""
    try:
        database = get_database()
        active_source = _get_active_discovery_source()
        from core.settings import config_manager
        active_server = config_manager.get_active_media_server()
        _adv_level = _profile_dial()

        # The dial drives candidate SELECTION here (not just the re-rank below): the pool shifts from
        # consensus picks toward obscure long-tail deep cuts as you turn it up.
        similar_artists = database.get_top_similar_artists(
            limit=200,
            profile_id=get_current_profile_id(),
            require_source=active_source,
            exclude_library_server=active_server,
            adventurousness=_adv_level,
        )

        if not similar_artists:
            # a new profile: fill the shelf from the charts until it has taste
            # of its own (core/discovery/cold_start.py)
            from core.discovery import cold_start
            if cold_start.is_new_profile(database, get_current_profile_id()):
                starter = _starter_cards(database)
                return jsonify({"success": True, "artists": starter, "source": 'deezer',
                                "count": len(starter), "starter": True})
            return jsonify({"success": True, "artists": [], "source": active_source, "count": 0})

        # Explainability: resolve which of the user's OWN artists point to each
        # recommendation, so the UI can show "because you have X, Y, Z".
        try:
            sources_by_name = database.get_recommendation_sources(
                [a.similar_artist_name for a in similar_artists],
                profile_id=get_current_profile_id(),
            )
        except Exception as e:
            logger.debug("recommendation-sources lookup failed: %s", e)
            sources_by_name = {}
        # artists picked on discover's starter banner: "because you picked X"
        try:
            from core.discovery.cold_start import picked_sources
            picked_by_name = picked_sources(
                database, get_current_profile_id(),
                [a.similar_artist_name for a in similar_artists
                 if a.similar_artist_name not in sources_by_name])
        except Exception as e:  # noqa: BLE001
            logger.debug("picked-sources lookup failed: %s", e)
            picked_by_name = {}

        # Artists already filtered by source in SQL
        result_artists = []
        for artist in similar_artists:

            if active_source == 'spotify':
                artist_id = artist.similar_artist_spotify_id
            elif active_source == 'deezer':
                artist_id = getattr(artist, 'similar_artist_deezer_id', None) or artist.similar_artist_itunes_id
            elif active_source == 'musicbrainz':
                artist_id = getattr(artist, 'similar_artist_musicbrainz_id', None) or artist.similar_artist_itunes_id
            else:
                artist_id = artist.similar_artist_itunes_id

            artist_data = {
                "artist_id": artist_id,
                "spotify_artist_id": artist.similar_artist_spotify_id,
                "itunes_artist_id": artist.similar_artist_itunes_id,
                "musicbrainz_artist_id": getattr(artist, 'similar_artist_musicbrainz_id', None),
                "artist_name": artist.similar_artist_name,
                "occurrence_count": artist.occurrence_count,
                "similarity_rank": artist.similarity_rank,
                "source": active_source,
            }
            # Include cached metadata if available
            # a placeholder url is a grey silhouette, not a photo. leave it
            # out so the card falls back and image enrichment can try
            if usable_image_url(artist.image_url):
                artist_data["image_url"] = artist.image_url
            if artist.genres:
                artist_data["genres"] = artist.genres[:3]
            if artist.popularity:
                artist_data["popularity"] = artist.popularity
            # "because you have X, Y, Z" — the artists of yours that point here
            because = sources_by_name.get(artist.similar_artist_name) or []
            picked = picked_by_name.get(artist.similar_artist_name) or []
            if not because and picked:
                artist_data["explanation"] = _explanation(
                    'picked', picked, _consensus_confidence(len(picked)))
            else:
                artist_data["explanation"] = _explanation(
                    'similar_to', because,
                    _consensus_confidence(len(because) or artist.occurrence_count))
            result_artists.append(artist_data)

        # Re-rank: genre/tag affinity (always-on) + the adventurousness popularity penalty (dial).
        # Score from the SQL signals (occurrence primary, similarity a minor tiebreak), boosted by how
        # well the candidate's genres match your taste, then popularity-penalised by the dial. We only
        # re-rank when there's a reason (genre data OR dial > 0) — with neither, the fetch order is
        # left untouched (no regression). Fail-soft. (_adv_level was read above for the fetch.)
        _pid = get_current_profile_id()
        _taste = _discover_genre_taste(database, _pid)
        _plays = database.get_play_counts_by_name(
            [a.get('artist_name') for a in result_artists], _pid) if result_artists else {}
        from core.discovery.feedback import Taste
        _taste_fb = Taste.load(database, _pid)
        if result_artists and (_adv_level > 0 or _taste or _plays or not _taste_fb.is_empty):
            try:
                from core.discovery.listening_recommendations import (
                    apply_adventurous_blend, genre_affinity, novelty_score)
                for a in result_artists:
                    _oc = float(a.get('occurrence_count') or 0)
                    _rank = min(float(a.get('similarity_rank') or 10), 10.0)
                    a['_base'] = _oc + (10.0 - _rank) * 0.1              # consensus base
                    # more / less like this, through the artists of yours that point here
                    a['_base'] *= _taste_fb.rec_factor(
                        a.get('artist_name'), sources_by_name.get(a.get('artist_name')) or [])
                    a['_base'] *= _taste_fb.genre_factor(a.get('genres'), a.get('artist_name'))
                    _aff = genre_affinity(a.get('genres') or [], _taste) if _taste else 0.0
                    a['_aff'] = a['_why_genre'] = _aff                    # _why_genre feeds the "why" chips
                    a['_nov'] = novelty_score(_plays.get((a.get('artist_name') or '').strip().lower(), 0))
                # Blend the sort axis consensus<->obscurity by the dial (scaled by genre/novelty
                # quality). dial 0 = most-recommended first; dial 1 = least-popular (deep cuts) first.
                result_artists = apply_adventurous_blend(
                    result_artists, _adv_level, base_key='_base', pop_key='popularity',
                    tiebreak_key='occurrence_count')
                for a in result_artists:
                    a.pop('_base', None); a.pop('_aff', None); a.pop('_nov', None)
            except Exception as _adv_err:
                logger.debug(f"similar-artists re-rank skipped: {_adv_err}")

        # "Why this rec" chips — built unconditionally so they show even when the re-rank block above
        # was skipped (no genre data, no plays, dial 0). Deep-cut/consensus tags don't need taste.
        try:
            from core.discovery.listening_recommendations import why_chips
            for a in result_artists:
                _w = why_chips(genre_affinity=a.get('_why_genre', 0.0), popularity=a.get('popularity'),
                               seed_count=len(sources_by_name.get(a.get('artist_name')) or [])
                               or int(a.get('occurrence_count') or 0),
                               level=_adv_level)   # adaptive: "Off your usual path" on the adventurous end
                if _w:
                    a['why'] = _w
                a.pop('_why_genre', None)
        except Exception as _why_err:
            logger.debug(f"similar-artists why chips skipped: {_why_err}")

        # Diversity: spread the shown picks across genres so one genre can't hog the row (broader
        # discovery). No-ops on small lists. Then mark the shown set featured so the next load
        # rotates in different deep cuts (freshness).
        try:
            from core.discovery.listening_recommendations import diversify_by_genre
            result_artists = diversify_by_genre(result_artists, _discover_primary_genre, cap=3)
            _shown = [a.get('artist_name') for a in result_artists[:18] if a.get('artist_name')]
            if _shown:
                database.mark_artists_featured(_shown)
        except Exception as _div_err:
            logger.debug(f"similar-artists diversify/rotate skipped: {_div_err}")

        logger.info(
            f"[Similar Artists] {len(similar_artists)} from DB, {len(result_artists)} valid for "
            f"{active_source} after excluding {active_server} library artists"
        )

        return jsonify({
            "success": True,
            "artists": result_artists,
            "source": active_source,
            "count": len(result_artists)
        })

    except Exception as e:
        logger.error(f"Error getting similar artists: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/adventurousness', methods=['GET', 'POST'])
@requires("music.discover")
def discover_adventurousness():
    """Get/set this profile's Discover adventurousness dial (0..1).

    GET returns ``{value, default, own}``: the dial this profile's Discover
    uses, the global default (Settings > Discovery), and whether the profile
    has its own value. POST ``{value}`` stores the profile's own dial
    (clamped to [0, 1]); POST ``{reset: true}`` clears it so the profile
    follows the default again. The global default is only changed in
    Settings, by an admin.
    """
    from core.discovery import adventurousness as adv
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        if request.method == 'POST':
            data = request.get_json(silent=True) or {}
            if data.get('reset') is True:
                adv.set_own_level(database, profile_id, None)
            else:
                try:
                    v = adv.clamp(data.get('value'))
                except ValueError:
                    return jsonify({"success": False, "error": "value must be a number"}), 400
                if not adv.set_own_level(database, profile_id, v):
                    return jsonify({"success": False, "error": "could not save the dial"}), 500
        own = adv.own_level(database, profile_id)
        default = adv.global_level(config_manager)
        return jsonify({"success": True, "value": own if own is not None else default,
                        "default": default, "own": own is not None})
    except Exception as e:
        logger.error(f"adventurousness endpoint error: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def _resolve_popularity_sources():
    """Best-effort handles for the popularity cascade — each may be None (then it's skipped)."""
    spotify_free = lastfm = deezer = None
    try:
        from core.spotify_free_metadata import SpotifyFreeMetadataClient, spotify_free_installed
        if spotify_free_installed():
            spotify_free = SpotifyFreeMetadataClient()
    except Exception as e:
        logger.debug(f"spotify-free unavailable for backfill: {e}")
    try:
        from core.lastfm_client import LastFMClient
        _key = config_manager.get('lastfm.api_key', '')
        if _key:
            lastfm = LastFMClient(api_key=_key)
    except Exception as e:
        logger.debug(f"lastfm unavailable for backfill: {e}")
    try:
        deezer = _get_deezer_client()
    except Exception as e:
        logger.debug(f"deezer unavailable for backfill: {e}")
    return spotify_free, lastfm, deezer


@bp.route('/api/discover/popularity-backfill/start', methods=['POST'])
@admin_only
def start_popularity_backfill():
    """Kick off the background popularity backfill (fills similar_artists.popularity via the Spotify
    Free -> Last.fm -> Deezer cascade). Rate-limited + resumable; safe to call repeatedly."""
    try:
        from core.discovery import popularity_backfill as pb
        if pb.is_running():
            return jsonify({"success": False, "error": "Backfill already running", "state": pb.get_state()})
        spotify_free, lastfm, deezer = _resolve_popularity_sources()
        if not any([spotify_free, lastfm, deezer]):
            return jsonify({"success": False,
                            "error": "No popularity source available — configure Last.fm, Spotify Free, or Deezer."})
        pb.start_background(get_database(), spotify_free=spotify_free, lastfm=lastfm, deezer=deezer,
                            profile_id=get_current_profile_id())
        return jsonify({"success": True, "state": pb.get_state()})
    except Exception as e:
        logger.error(f"start popularity backfill error: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/popularity-backfill/status', methods=['GET'])
@requires("music.discover")
def popularity_backfill_status():
    from core.discovery import popularity_backfill as pb
    return jsonify({"success": True, "state": pb.get_state()})


@bp.route('/api/discover/popularity-backfill/cancel', methods=['POST'])
@admin_only
def cancel_popularity_backfill():
    from core.discovery import popularity_backfill as pb
    pb.cancel()
    return jsonify({"success": True, "state": pb.get_state()})


def _popularity_backfill_tick():
    """Run one autostart popularity-backfill tick across EVERY profile.

    S7: the old tick hardcoded profile 1 — every other profile's
    similar-artist popularity gaps stayed empty forever. Extracted from
    _autostart_popularity_backfill so tests can drive a single tick
    without the sleeps.
    """
    from core.discovery import popularity_backfill as pb
    database = get_database()
    for profile in database.get_all_profiles() or []:
        profile_id = profile.get('id') if isinstance(profile, dict) else getattr(profile, 'id', None)
        if profile_id is None:
            continue
        if pb.is_running():
            return
        missing = database.count_similar_artists_missing_popularity(profile_id)
        if missing <= 0:
            continue
        spotify_free, lastfm, deezer = _resolve_popularity_sources()
        if not any([spotify_free, lastfm, deezer]):
            logger.debug("Popularity backfill: %d missing for profile %s but no source configured",
                         missing, profile_id)
            continue
        logger.info("Popularity backfill: filling %d artist(s) for profile %s in the background",
                    missing, profile_id)
        # run synchronously — the caller thread IS the background worker
        pb.run_backfill(database, spotify_free=spotify_free, lastfm=lastfm,
                        deezer=deezer, profile_id=profile_id)


def _autostart_popularity_backfill():
    """Self-maintaining popularity fill — no button, no restart, no cost to scans.

    Sweeps ~90s after boot, then re-checks hourly so new similar-artist data (added by watchlist scans)
    tops up on its own. It's deliberately DECOUPLED from the scan worker — the worker stays fast and
    never makes popularity lookups mid-scan; this loop fills the gaps afterwards, rate-limited inside
    the sweep. Each tick: if there's nothing missing, or no source configured, it just sleeps again."""
    import time as _t
    _t.sleep(90)  # let the server finish its own startup work first
    while True:
        try:
            from core.library2.migration_gate import migration_required
            from core import music_side
            if migration_required(get_database()) or music_side.is_off():
                _t.sleep(30)
                continue
            _popularity_backfill_tick()
        except Exception as e:
            logger.debug(f"popularity backfill tick skipped: {e}")
        _t.sleep(3600)  # re-check hourly; new artists fill within the hour


@bp.route('/api/discover/listening-recommendations', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS, 'artists[].explanation.seeds': NAMES})
@_discover_shelf_cache(key_extra=_discover_rank_key)
def get_discover_listening_recommendations():
    """#913: artists you'd love based on what you actually LISTEN to (play-weighted).

    Distinct from /api/discover/similar-artists (which is driven by your whole library /
    watchlist): this is seeded by your most-PLAYED artists, consensus-ranked across the
    similar-artist graph, and recency-boosted. The heavy lifting + storage happen during the
    watchlist scan (core.watchlist_scanner._build_listening_recommendations -> the
    'listening_recs_artists' metadata key); this endpoint just reshapes the stored list to the
    same card shape the recommended-artists row already renders. Read-only, fail-soft.
    """
    try:
        database = get_database()
        active_source = _get_active_discovery_source()
        from core.discovery.listening_recommendations import RECS_ARTISTS_KEY, read_recs_raw
        raw = read_recs_raw(database.get_metadata, RECS_ARTISTS_KEY, get_current_profile_id())
        if not raw:
            return jsonify({"success": True, "artists": [], "source": active_source, "count": 0})
        try:
            stored = json.loads(raw) or []
        except (ValueError, TypeError):
            stored = []

        level = _profile_dial()

        # Quality re-rank (always on): the adventurousness dial BLENDS the weights —
        # genre/tag affinity boosts on-taste candidates (leash loosens as you get adventurous); novelty
        # penalises recs you've already heard (pull tightens). Additive — no genre match / no plays
        # leaves the score untouched, and at the default dial the weights equal the old constants.
        try:
            from core.discovery.listening_recommendations import (
                apply_adventurous_blend, genre_affinity, novelty_score)
            _pid = get_current_profile_id()
            taste = _discover_genre_taste(database, _pid)
            _names = [a.get('name') for a in stored]
            plays = database.get_play_counts_by_name(_names, _pid) if stored else {}
            pops = database.get_similar_artist_popularities(_names) if stored else {}  # for the "why" chips + dial
            # what you told discovery (more / less like this) scales the score
            from core.discovery.feedback import Taste
            _taste_fb = Taste.load(database, _pid)
            for a in stored:
                if not _taste_fb.is_empty:
                    a['score'] = (float(a.get('score') or 0)
                                  * _taste_fb.rec_factor(a.get('name'), a.get('seeds') or [])
                                  * _taste_fb.genre_factor(a.get('genres'), a.get('name')))
                if a.get('popularity') is None:
                    a['popularity'] = pops.get((a.get('name') or '').strip().lower())
                aff = genre_affinity(a.get('genres') or [], taste) if taste else 0.0
                a['_aff'] = a['_why_genre'] = aff   # _why_genre also feeds the "why this rec" chips
                a['_nov'] = novelty_score(plays.get((a.get('name') or '').strip().lower(), 0))
            # Blend the sort axis consensus<->obscurity by the dial (base = the recommendation score),
            # so the adventurous end genuinely surfaces the least-popular on-taste picks.
            stored = apply_adventurous_blend(
                stored, level, base_key='score', pop_key='popularity', tiebreak_key='seed_count')
            for a in stored:
                a.pop('_aff', None); a.pop('_nov', None)
        except Exception as _qual_err:
            logger.debug(f"genre/novelty re-rank skipped: {_qual_err}")

        result_artists = []
        for a in stored:
            name = a.get('name')
            if not name:
                continue
            if active_source == 'spotify':
                artist_id = a.get('spotify_artist_id')
            elif active_source == 'deezer':
                artist_id = a.get('deezer_artist_id') or a.get('itunes_artist_id')
            else:
                artist_id = a.get('itunes_artist_id')
            entry = {
                "artist_id": artist_id,
                "spotify_artist_id": a.get('spotify_artist_id'),
                "itunes_artist_id": a.get('itunes_artist_id'),
                "deezer_artist_id": a.get('deezer_artist_id'),
                "artist_name": name,
                "seed_count": a.get('seed_count'),
                "source": active_source,
            }
            try:
                from core.discovery.listening_recommendations import why_chips
                _why = why_chips(genre_affinity=a.get('_why_genre', 0.0),
                                 popularity=a.get('popularity'), seed_count=a.get('seed_count'),
                                 level=level)   # adaptive: "Off your usual path" on the adventurous end
                if _why:
                    entry["why"] = _why
            except Exception as _why_err:
                logger.debug(f"why chips skipped: {_why_err}")
            img = a.get('image_url')
            if usable_image_url(img):
                entry["image_url"] = fix_artist_image_url(img)
            if a.get('genres'):
                entry["genres"] = a['genres'][:3]
            # "because you listen to X, Y, Z" — written by the scan that made the
            # rec; recs stored before the shape existed get it from their seeds
            entry["explanation"] = a.get('explanation') or _explanation(
                'listened', a.get('seeds') or [], _consensus_confidence(a.get('seed_count')))
            result_artists.append(entry)

        # Spread the shown picks across genres (broader discovery). No-ops on small lists.
        try:
            from core.discovery.listening_recommendations import diversify_by_genre
            result_artists = diversify_by_genre(result_artists, _discover_primary_genre, cap=3)
        except Exception as _div_err:
            logger.debug(f"listening-recs diversify skipped: {_div_err}")

        return jsonify({
            "success": True,
            "artists": result_artists,
            "source": active_source,
            "count": len(result_artists),
        })
    except Exception as e:
        logger.error(f"Error getting listening recommendations: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/personalized/listening-mix', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_discover_listening_mix():
    """#913: the "Listening Mix" playlist row — a playable track mix from the artists you'd
    love based on what you actually listen to.

    The tracks are built during the watchlist scan (core.watchlist_scanner
    ._build_listening_recommendations -> the 'listening_recs_tracks_full' metadata key) as full
    render-ready dicts, so this endpoint just hands them back — no discovery-pool re-hydration,
    which means it can't shrink when the pool rotates (the failure mode Fresh Tape/Archives hit).
    Same {success, tracks} shape renderCompactPlaylist + the sync/download chains expect.
    """
    try:
        database = get_database()
        active_source = _get_active_discovery_source()
        from core.discovery.listening_recommendations import RECS_TRACKS_KEY, read_recs_raw
        raw = read_recs_raw(database.get_metadata, RECS_TRACKS_KEY, get_current_profile_id())
        tracks = []
        if raw:
            try:
                tracks = json.loads(raw) or []
            except (ValueError, TypeError):
                tracks = []
        return jsonify({"success": True, "tracks": tracks, "source": active_source})
    except Exception as e:
        logger.error(f"Error getting listening mix: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/similar-artists/enrich', methods=['POST'])
@requires("music.discover")
def enrich_similar_artists():
    """Enrich a batch of artist IDs with images/genres from Spotify or iTunes.
    Uses cached metadata from DB when available, only makes API calls for uncached artists,
    and saves new results back to DB for future use."""
    try:
        data = request.get_json()
        artist_ids = data.get('artist_ids', [])
        source = data.get('source', 'spotify')

        if not artist_ids:
            return jsonify({"success": True, "artists": {}})

        database = get_database()
        enriched = {}
        uncached_ids = []

        # Check DB cache first — get all similar artists and index by external ID
        cached_artists = database.get_top_similar_artists(limit=500, profile_id=get_current_profile_id())
        cache_map = {}
        for artist in cached_artists:
            if source == 'spotify':
                ext_id = artist.similar_artist_spotify_id
            elif source == 'deezer':
                ext_id = getattr(artist, 'similar_artist_deezer_id', None) or artist.similar_artist_itunes_id
            elif source == 'musicbrainz':
                ext_id = getattr(artist, 'similar_artist_musicbrainz_id', None) or artist.similar_artist_itunes_id
            else:
                ext_id = artist.similar_artist_itunes_id
            if ext_id and ext_id not in cache_map:
                cache_map[ext_id] = artist

        for aid in artist_ids[:50]:
            cached = cache_map.get(aid)
            if cached and cached.image_url:
                # Use cached metadata
                enriched[aid] = {
                    "artist_name": cached.similar_artist_name,
                    "image_url": cached.image_url,
                    "genres": cached.genres[:3] if cached.genres else [],
                    "popularity": cached.popularity or 0
                }
            else:
                uncached_ids.append(aid)

        # Only make API calls for uncached artists
        if uncached_ids:
            if source == 'spotify' and _spotify_client() and _spotify_client().is_authenticated() and not _spotify_rate_limited():
                try:
                    from core.api_call_tracker import api_call_tracker
                    api_call_tracker.record_call('spotify', endpoint='artists_batch')
                    batch_result = _spotify_client().sp.artists(uncached_ids[:50])
                    if batch_result and 'artists' in batch_result:
                        for sp_artist in batch_result['artists']:
                            if sp_artist:
                                img_url = sp_artist['images'][0].get('url') if sp_artist.get('images') else None
                                genres = sp_artist.get('genres', [])[:3]
                                pop = sp_artist.get('popularity', 0)
                                enriched[sp_artist['id']] = {
                                    "artist_name": sp_artist.get('name'),
                                    "image_url": img_url,
                                    "genres": genres,
                                    "popularity": pop
                                }
                                # Cache to DB for future use
                                database.update_similar_artist_metadata_by_external_id(
                                    sp_artist['id'], 'spotify',
                                    image_url=img_url, genres=genres, popularity=pop
                                )
                except Exception as e:
                    from core.spotify_client import _detect_and_set_rate_limit
                    _detect_and_set_rate_limit(e, 'enrich_similar_artists')
                    logger.error(f"Error enriching Spotify batch: {e}")
            else:
                fallback_client = _get_metadata_fallback_client()
                fallback_source = _get_metadata_fallback_source()
                for aid in uncached_ids[:50]:
                    try:
                        fb_artist = fallback_client.get_artist(aid)
                        if fb_artist:
                            img_url = fb_artist.get('images', [{}])[0].get('url') if fb_artist.get('images') else None
                            genres = fb_artist.get('genres', [])[:3]
                            enriched[aid] = {
                                "artist_name": fb_artist.get('name'),
                                "image_url": img_url,
                                "genres": genres,
                                "popularity": 0
                            }
                            # Cache to DB for future use
                            database.update_similar_artist_metadata_by_external_id(
                                aid, fallback_source,
                                image_url=img_url, genres=genres, popularity=0
                            )
                    except Exception as e:
                        logger.debug("similar artist enrichment failed: %s", e)

        cached_count = len(enriched) - len([aid for aid in uncached_ids if aid in enriched])
        api_count = len([aid for aid in uncached_ids if aid in enriched])
        if uncached_ids:
            logger.warning(f"[Enrich] {cached_count} from cache, {api_count} from API ({len(uncached_ids) - api_count} missed)")

        return jsonify({"success": True, "artists": enriched})

    except Exception as e:
        logger.error(f"Error enriching similar artists: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/spotify-library', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
def get_spotify_library():
    """Get cached Spotify library albums with ownership status. Only available when Spotify is authenticated."""
    try:
        # Skip entirely if Spotify is not the active source
        if not _spotify_client() or not _spotify_client().is_spotify_authenticated():
            return jsonify({
                "success": True, "albums": [], "total": 0,
                "offset": 0, "limit": 0,
                "stats": {"total": 0, "owned": 0, "missing": 0}
            })

        database = get_database()
        profile_id = get_current_profile_id()

        offset = request.args.get('offset', 0, type=int)
        limit = request.args.get('limit', 48, type=int)
        search = request.args.get('search', '', type=str)
        status_filter = request.args.get('status', 'all', type=str)
        sort = request.args.get('sort', 'date_saved', type=str)
        sort_dir = request.args.get('sort_dir', 'desc', type=str)

        # Fetch all matching albums (ownership requires post-query computation)
        all_albums, total = database.get_spotify_library_albums(
            offset=0, limit=10000,
            search=search, sort=sort, sort_dir=sort_dir, profile_id=profile_id
        )

        if not all_albums:
            return jsonify({
                "success": True, "albums": [], "total": 0,
                "offset": offset, "limit": limit,
                "stats": {"total": 0, "owned": 0, "missing": 0}
            })

        # Cross-reference with local library for ownership status
        library_spotify_ids = database.get_library_spotify_album_ids(profile_id)
        library_album_names = database.get_library_album_names()

        owned_count = 0
        for album in all_albums:
            # Check by Spotify album ID first, then fuzzy match by name
            if album['spotify_album_id'] in library_spotify_ids:
                album['in_library'] = True
            elif (album['artist_name'].lower(), album['album_name'].lower()) in library_album_names:
                album['in_library'] = True
            else:
                album['in_library'] = False

            if album['in_library']:
                owned_count += 1

        # Apply status filter then paginate
        if status_filter == 'missing':
            filtered = [a for a in all_albums if not a['in_library']]
        elif status_filter == 'owned':
            filtered = [a for a in all_albums if a['in_library']]
        else:
            filtered = all_albums

        filtered_total = len(filtered)
        albums = filtered[offset:offset + limit]

        stats = {
            'total': total,
            'owned': owned_count,
            'missing': total - owned_count,
        }

        return jsonify({
            "success": True,
            "albums": albums,
            "total": filtered_total,
            "offset": offset,
            "limit": limit,
            "stats": stats,
        })

    except Exception as e:
        logger.error(f"Error getting Spotify library: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/spotify-library/refresh', methods=['POST'])
@requires("music.discover")
def refresh_spotify_library():
    """Manually trigger a re-sync of the Spotify library cache"""
    try:
        def _run_sync():
            try:
                from core.watchlist_scanner import get_watchlist_scanner
                scanner = get_watchlist_scanner(_spotify_client())
                if scanner:
                    # Force full sync by clearing last_sync timestamp
                    database = get_database()
                    database.set_metadata('spotify_library_last_sync', '')
                    database.set_metadata('spotify_library_last_full_sync', '')
                    scanner.sync_spotify_library_cache(profile_id=get_current_profile_id())
                    logger.info("Manual Spotify library refresh complete")
            except Exception as e:
                logger.error(f"Error in manual Spotify library refresh: {e}")

        import threading
        thread = threading.Thread(target=_run_sync, daemon=True)
        thread.start()

        return jsonify({"success": True, "message": "Spotify library refresh started"})

    except Exception as e:
        logger.error(f"Error starting Spotify library refresh: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recent-releases', methods=['GET'])
@requires("music.access")
@_hide_blocked({'albums': WORKS})
@_discover_shelf_cache()
def get_discover_recent_releases():
    """Get cached recent albums from watchlist and similar artists"""
    try:
        database = get_database()

        # Determine active source
        active_source = _get_active_discovery_source()

        # Get cached recent albums filtered by source (max 20)
        albums = database.get_discovery_recent_albums(limit=20, source=active_source, profile_id=get_current_profile_id())

        # Backfill missing cover art from metadata source
        for album in albums:
            if not album.get('album_cover_url'):
                cover = None
                album_id = album.get('album_deezer_id') or album.get('album_itunes_id') or album.get('album_spotify_id')
                try:
                    # Try direct ID lookup first
                    if album_id:
                        fallback = _get_metadata_fallback_client()
                        if fallback:
                            album_data = fallback.get_album(str(album_id))
                            if album_data:
                                imgs = album_data.get('images', [])
                                cover = album_data.get('image_url') or (imgs[0].get('url') if imgs else None)

                    # Fallback: search by name
                    if not cover and album.get('album_name') and album.get('artist_name'):
                        fallback = _get_metadata_fallback_client()
                        if fallback:
                            results = fallback.search_albums(f"{album['artist_name']} {album['album_name']}", limit=1)
                            if results and hasattr(results[0], 'image_url') and results[0].image_url:
                                cover = results[0].image_url
                                album_id = str(results[0].id)

                    if cover:
                        album['album_cover_url'] = cover
                        if album_id:
                            try:
                                database.update_discovery_recent_album_cover(album_id, cover)
                            except Exception as e:
                                logger.debug("recent album cover update failed: %s", e)
                except Exception as e:
                    logger.debug("recent album cover fetch failed: %s", e)

        # Ownership: which of these new releases are ALREADY in the library.
        # The fuzzy matcher the download pipeline itself uses, so the badge
        # agrees with what a download would decide. ~20 checks per 30-min
        # shelf-cache fill — free at request time. Fail-soft per album.
        for a in albums:
            try:
                match, _conf = database.check_album_exists(
                    a.get('album_name') or '', a.get('artist_name') or '')
                a['in_library'] = match is not None
            except Exception as own_err:
                logger.debug("recent-release ownership check failed: %s", own_err)

        return jsonify({"success": True, "albums": albums, "source": active_source})

    except Exception as e:
        logger.error(f"Error getting recent releases: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/release-radar', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_discover_release_radar():
    """Get release radar playlist - curated selection that stays consistent until next update"""
    try:
        database = get_database()

        # Determine active source - release radar works with any source now
        active_source = _get_active_discovery_source()

        # Try source-specific playlist first, then fall back to generic
        pid = get_current_profile_id()
        # full-row snapshot first: immune to pool rotation (the silent-shrink
        # bug). the id path below stays for pre-snapshot curated rows.
        from core.discovery.curated_full import read_curated_full
        full_rows = read_curated_full(database, 'release_radar', active_source, pid)
        if full_rows:
            return jsonify({"success": True, "tracks": full_rows, "source": active_source})
        curated_track_ids = database.get_curated_playlist(f'release_radar_{active_source}', profile_id=pid)
        if not curated_track_ids:
            curated_track_ids = database.get_curated_playlist('release_radar', profile_id=pid)

        if curated_track_ids:
            # Use curated selection - fetch track data from discovery pool filtered by source
            discovery_tracks = database.get_discovery_pool_tracks(limit=5000, new_releases_only=False, source=active_source, profile_id=pid)

            # Build lookup dict with source-appropriate IDs
            tracks_by_id = {}
            for track in discovery_tracks:
                if active_source == 'spotify' and track.spotify_track_id:
                    tracks_by_id[track.spotify_track_id] = track
                elif active_source == 'deezer' and getattr(track, 'deezer_track_id', None):
                    tracks_by_id[track.deezer_track_id] = track
                elif active_source == 'itunes' and track.itunes_track_id:
                    tracks_by_id[track.itunes_track_id] = track

            selected_tracks = []
            for track_id in curated_track_ids:
                if track_id in tracks_by_id:
                    track = tracks_by_id[track_id]

                    # Parse track_data_json if it's a string
                    track_data = track.track_data_json
                    if isinstance(track_data, str):
                        try:
                            track_data = json.loads(track_data)
                        except:
                            track_data = None

                    selected_tracks.append({
                        "track_id": track.spotify_track_id or getattr(track, 'deezer_track_id', None) or track.itunes_track_id,
                        "spotify_track_id": track.spotify_track_id,
                        "itunes_track_id": track.itunes_track_id,
                        "deezer_track_id": getattr(track, 'deezer_track_id', None),
                        "track_name": track.track_name,
                        "artist_name": track.artist_name,
                        "album_name": track.album_name,
                        "album_cover_url": track.album_cover_url,
                        "duration_ms": track.duration_ms,
                        "track_data_json": track_data,
                        "source": track.source
                    })

            return jsonify({"success": True, "tracks": selected_tracks, "source": active_source})

        # Fallback: no curated playlist exists (shouldn't happen after first scan)
        return jsonify({"success": True, "tracks": [], "source": active_source})

    except Exception as e:
        logger.error(f"Error getting release radar: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/because-you-listen-to', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'sections': ARTISTS, 'sections[].tracks': WORKS})
@_discover_shelf_cache(key_extra=_discover_bylt_key)
def get_discover_because_you_listen_to():
    """'Because You Listen To' - one stored generation, served whole.

    the shelves come from a single versioned record written by the scanner
    (core/discovery/bylt_store.py), so headings and tracks arrive together and
    an old shelf can never stand beside a new one. a profile that has not been
    curated since this shipped still gets its legacy ordinal rows, hydrated by
    exact id rather than against a recency window, and labelled as legacy.

    failures are failures: the old handler answered 200 with an empty section
    list when it threw, which cached a lie for half an hour.
    """
    try:
        from core.discovery import bylt_store, bylt_view

        database = get_database()
        active_source = _get_active_discovery_source()
        pid = get_current_profile_id()

        history_scope = 'shared'
        history_note = None
        try:
            history_scope = database.listening_history_scope(pid)
            if history_scope == 'shared' and _profile_count(database) > 1:
                history_note = _i18n_tr('discover.bylt.historyShared')
                # a profile can have its own now (#1293), the admin can't
                if pid and pid != 1:
                    history_note += ' ' + _i18n_tr('discover.bylt.historySharedConnect')
        except Exception as e:  # noqa: BLE001 - the note is not the feature
            logger.debug("listening scope probe failed: %s", e)

        failure = bylt_store.read_failure(database, profile_id=pid)
        generation = bylt_store.read_generation(database, profile_id=pid)

        if generation:
            payload = bylt_view.payload_from_generation(
                generation, failure=failure, history_scope=history_scope,
                history_note=history_note,
                owned_lookup=_bylt_owned_lookup(database, generation.get('sections')),
                image_fix=fix_artist_image_url)
            return jsonify(payload)

        slots = bylt_store.read_legacy_slots(database, profile_id=pid)
        if not slots:
            return jsonify(bylt_view.empty_payload(
                source=active_source, history_scope=history_scope,
                history_note=history_note, failure=failure))

        wanted = [tid for slot in slots for tid in slot['track_ids']]
        hydrated = {
            tid: bylt_view.pool_row_to_dict(track)
            for tid, track in database.get_discovery_pool_tracks_by_ids(
                wanted, active_source, profile_id=pid).items()
        }
        legacy_sections = [{'tracks': list(hydrated.values())}]
        payload = bylt_view.payload_from_legacy(
            slots, hydrated, active_source,
            history_scope=history_scope, history_note=history_note,
            owned_lookup=_bylt_owned_lookup(database, legacy_sections),
            image_fix=fix_artist_image_url,
            seed_image_lookup=lambda name: _artist_thumb(database, name))
        return jsonify(payload)

    except Exception as e:
        logger.error(f"Error getting BYLT: {e}")
        return jsonify({'success': False, 'error': str(e), 'sections': []}), 500


def _profile_count(database) -> int:
    try:
        with database._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM profiles")
            return int(cur.fetchone()[0] or 0)
    except Exception:
        return 1


def _artist_thumb(database, name):
    """Seed image for a legacy BYLT slot, read from the v2 catalogue.

    Upstream reads `artists.thumb_url` here; that table is gone. The key is
    the folded name rather than LOWER(name) for the reason _catalogue_name_key
    documents - SQLite's LOWER() is ASCII-only, so a stored "Bjork" spelled
    with the diacritic never answered its own lookup (iss29-D13).
    """
    if not name:
        return None
    try:
        with database._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT image_url FROM lib2_artists WHERE name_key = ? LIMIT 1",
                        (_catalogue_name_key(name),))
            row = cur.fetchone()
            return row[0] if row and row[0] else None
    except Exception as e:
        logger.debug("artist image lookup failed: %s", e)
        return None


def _bylt_owned_lookup(database, sections):
    """One batched library read for every recording the shelves show.

    owned tracks are labelled, not hidden: a shelf may legitimately contain
    something you already have, but calling it new to the library would be a
    lie and the download action would have nothing to do.
    """
    from core.discovery import bylt_view
    try:
        pairs = bylt_view.library_pairs(sections or [])
        if not pairs:
            return None
        return bylt_view.owned_lookup_from_library(
            database.resolve_library_tracks(pairs))
    except Exception as e:  # noqa: BLE001 - ownership is a label, not the shelf
        logger.debug("library ownership lookup failed: %s", e)
        return None


def _owned_album_keys_for(conn, artist_names):
    """album_presence_key of every album you own by these artists.

    the shelf only ever drops albums by its 25 top artists, so it asks for
    those artists' albums and not the whole library's: 70k album keys and an
    ownership check on each was 3.9s live (Nov 4 2026). names fold in python
    because sqlite's LOWER only folds ascii, and a listened "Björk" has to
    meet the library's "BJÖRK" (and a "Bjork"). the key is the one the shelf
    folds its candidates with, so punctuation and a pressing tag never make
    an owned album look missing (#2083). ownership is the asker's own library."""
    from core.library2.sql_util import owned_sql
    from core.wishlist.presence import album_presence_key, artist_presence_key

    wanted = {artist_presence_key(n) for n in artist_names if n}
    if not wanted:
        return set()
    ids = [int(r[0]) for r in conn.execute("SELECT id, name FROM lib2_artists")
           if r[1] and artist_presence_key(r[1]) in wanted]
    keys = set()
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows = conn.execute(f"""
            SELECT al.title, ar.name
              FROM lib2_albums al
              JOIN lib2_artists ar ON ar.id = al.primary_artist_id
             WHERE al.primary_artist_id IN ({','.join('?' * len(chunk))})
               AND al.title IS NOT NULL
               AND {owned_sql('album', 'al')}
        """, chunk)
        keys.update(album_presence_key(t, a) for t, a in rows)
    return keys


@bp.route('/api/discover/undiscovered-albums', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
@_discover_shelf_cache(_discover_taste_key)
def get_discover_undiscovered_albums():
    """Albums by artists you listen to that aren't in your library — from cache."""
    try:
        database = get_database()
        cache = get_metadata_cache()
        active_source = _get_active_discovery_source()

        # Get top played artists
        top = database.get_top_artists('all', 25, profile_id=get_current_profile_id(), taste=True)
        artist_names = [a['name'] for a in top if a.get('name')]
        if not artist_names:
            return jsonify({'success': True, 'albums': []})

        # Build library album keys for exclusion
        with database._get_connection() as conn:
            library_keys = _owned_album_keys_for(conn, artist_names)

        albums = cache.get_undiscovered_albums(artist_names, library_keys, source=active_source, limit=20)
        return jsonify({'success': True, 'albums': albums})
    except Exception as e:
        logger.error(f"Undiscovered albums endpoint error: {e}")
        return jsonify({'success': True, 'albums': []})

@bp.route('/api/discover/genre-new-releases', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
@_discover_shelf_cache(_discover_taste_key)
def get_discover_genre_new_releases():
    """Recent releases matching your top genres — from cache."""
    try:
        database = get_database()
        cache = get_metadata_cache()
        genres = database.get_genre_breakdown('all', profile_id=get_current_profile_id(), taste=True)
        genre_names = [g['genre'] for g in (genres or [])[:10] if g.get('genre')]
        if not genre_names:
            return jsonify({'success': True, 'albums': []})
        allowed = _get_genre_allowed_sources()
        albums = cache.get_genre_new_releases(genre_names, sources=allowed, limit=20)
        return jsonify({'success': True, 'albums': albums})
    except Exception as e:
        logger.error(f"Genre new releases endpoint error: {e}")
        return jsonify({'success': True, 'albums': []})

@bp.route('/api/discover/label-explorer', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
@_discover_shelf_cache()
def get_discover_label_explorer():
    """Popular albums from labels in your library — from cache."""
    try:
        database = get_database()
        cache = get_metadata_cache()
        # the labels you play (then the ones you own most of), not whichever
        # 30 sqlite hit first
        from core.discovery.labels import your_labels
        with database._get_connection() as conn:
            labels = set(your_labels(conn))
        active_source = _get_active_discovery_source()
        if not labels:
            return jsonify({'success': True, 'albums': [], 'labels': []})
        albums = cache.get_label_explorer(labels, source=active_source, limit=20)
        return jsonify({'success': True, 'albums': albums, 'labels': sorted(labels)})
    except Exception as e:
        logger.error(f"Label explorer endpoint error: {e}")
        return jsonify({'success': True, 'albums': [], 'labels': []})

@bp.route('/api/discover/deep-cuts', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
@_discover_shelf_cache(_discover_taste_key)
def get_discover_deep_cuts():
    """Low-popularity tracks by the artists you listen to — from cache."""
    try:
        database = get_database()
        cache = get_metadata_cache()
        top = database.get_top_artists('all', 15, profile_id=get_current_profile_id(), taste=True)
        artist_names = [a['name'] for a in top if a.get('name')]
        active_source = _get_active_discovery_source()
        if not artist_names:
            return jsonify({'success': True, 'tracks': []})
        tracks = cache.get_deep_cuts(artist_names, source=active_source, popularity_cap=30, limit=20)
        return jsonify({'success': True, 'tracks': tracks})
    except Exception as e:
        logger.error(f"Deep cuts endpoint error: {e}")
        return jsonify({'success': True, 'tracks': []})

def _get_genre_allowed_sources():
    """Get allowed metadata sources for genre features.
    Spotify authed → ['spotify', 'itunes', 'deezer']
    Not authed → ['itunes', 'deezer']"""
    sources = ['itunes', 'deezer']
    if _spotify_client() and _spotify_client().is_spotify_authenticated():
        sources.append('spotify')
    return sources

@bp.route('/api/discover/genre-explorer', methods=['GET'])
@requires("music.discover")
@_discover_shelf_cache(_discover_taste_key)
def get_discover_genre_explorer():
    """Genre landscape from cached artists — highlights unexplored genres."""
    try:
        database = get_database()
        cache = get_metadata_cache()
        genres = database.get_genre_breakdown('all', profile_id=get_current_profile_id(), taste=True)
        user_genres = {g['genre'] for g in (genres or []) if g.get('genre')}
        allowed = _get_genre_allowed_sources()
        data = cache.get_genre_explorer(user_genres, sources=allowed)
        return jsonify({'success': True, 'genres': data})
    except Exception as e:
        logger.error(f"Genre explorer endpoint error: {e}")
        return jsonify({'success': True, 'genres': []})

@bp.route('/api/discover/genre-deep-dive', methods=['GET'])
@requires("music.access")
@_hide_blocked({'artists': ARTISTS, 'albums': WORKS, 'tracks': WORKS})
def get_discover_genre_deep_dive():
    """Get artists + albums for a genre — from cache."""
    try:
        genre = request.args.get('genre', '').strip()
        if not genre:
            return jsonify({'success': False, 'error': 'genre required'}), 400
        cache = get_metadata_cache()
        allowed = _get_genre_allowed_sources()
        data = cache.get_genre_deep_dive(genre, sources=allowed)
        return jsonify({'success': True, **data})
    except Exception as e:
        logger.error(f"Genre albums endpoint error: {e}")
        return jsonify({'success': True, 'albums': []})

@bp.route('/api/discover/resolve-cache-album', methods=['GET'])
@requires("music.discover")
def resolve_cache_album():
    """Look up a real album entity in the cache by name+artist (avoids playlist ID confusion)."""
    try:
        name = request.args.get('name', '').strip()
        artist = request.args.get('artist', '').strip()
        if not name or not artist:
            return jsonify({'success': False, 'error': 'name and artist required'}), 400

        active_source = _get_active_discovery_source()
        database = get_database()
        with database._get_connection() as conn:
            cursor = conn.cursor()
            # Strategy 1: exact match, prefer active source
            cursor.execute("""
                SELECT entity_id, source FROM metadata_cache_entities
                WHERE entity_type = 'album'
                  AND name COLLATE NOCASE = ? COLLATE NOCASE
                  AND artist_name COLLATE NOCASE = ? COLLATE NOCASE
                ORDER BY CASE WHEN source = ? THEN 0 ELSE 1 END
                LIMIT 1
            """, (name, artist, active_source))
            row = cursor.fetchone()
            if row:
                return jsonify({'success': True, 'entity_id': row['entity_id'], 'source': row['source']})

            # Strategy 2: partial match (handles "Album - Single" vs "Album" naming)
            cursor.execute("""
                SELECT entity_id, source FROM metadata_cache_entities
                WHERE entity_type = 'album'
                  AND name COLLATE NOCASE LIKE ? COLLATE NOCASE
                  AND artist_name COLLATE NOCASE LIKE ? COLLATE NOCASE
                ORDER BY CASE WHEN source = ? THEN 0 ELSE 1 END
                LIMIT 1
            """, (f'%{name}%', f'%{artist}%', active_source))
            row = cursor.fetchone()
            if row:
                return jsonify({'success': True, 'entity_id': row['entity_id'], 'source': row['source']})

            # Strategy 3: not in cache — try searching the fallback client directly
            fallback = _get_metadata_fallback_client()
            if fallback:
                try:
                    results = fallback.search_albums(f"{artist} {name}", limit=3)
                    if results:
                        r = results[0]
                        return jsonify({'success': True, 'entity_id': str(r.id), 'source': _get_metadata_fallback_source()})
                except Exception as e:
                    logger.debug("fallback album search failed: %s", e)

            return jsonify({'success': False, 'error': 'Album not found in cache'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/discover/weekly', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_discover_weekly():
    """Get discovery weekly playlist - curated selection that stays consistent until next update"""
    try:
        database = get_database()

        # Determine active source
        active_source = _get_active_discovery_source()

        # Try source-specific playlist first, then fall back to generic
        pid = get_current_profile_id()
        # full-row snapshot first - see release-radar above
        from core.discovery.curated_full import read_curated_full
        full_rows = read_curated_full(database, 'discovery_weekly', active_source, pid)
        if full_rows:
            return jsonify({"success": True, "tracks": full_rows, "source": active_source})
        curated_track_ids = database.get_curated_playlist(f'discovery_weekly_{active_source}', profile_id=pid)
        if not curated_track_ids:
            curated_track_ids = database.get_curated_playlist('discovery_weekly', profile_id=pid)

        if curated_track_ids:
            # Use curated selection - fetch track data from discovery pool filtered by source
            discovery_tracks = database.get_discovery_pool_tracks(limit=5000, new_releases_only=False, source=active_source, profile_id=pid)

            # Build lookup dict with source-appropriate IDs
            tracks_by_id = {}
            for track in discovery_tracks:
                if active_source == 'spotify' and track.spotify_track_id:
                    tracks_by_id[track.spotify_track_id] = track
                elif active_source == 'deezer' and getattr(track, 'deezer_track_id', None):
                    tracks_by_id[track.deezer_track_id] = track
                elif active_source == 'itunes' and track.itunes_track_id:
                    tracks_by_id[track.itunes_track_id] = track

            selected_tracks = []
            for track_id in curated_track_ids:
                if track_id in tracks_by_id:
                    track = tracks_by_id[track_id]

                    # Parse track_data_json if it's a string
                    track_data = track.track_data_json
                    if isinstance(track_data, str):
                        try:
                            track_data = json.loads(track_data)
                        except:
                            track_data = None

                    selected_tracks.append({
                        "track_id": track.spotify_track_id or getattr(track, 'deezer_track_id', None) or track.itunes_track_id,
                        "spotify_track_id": track.spotify_track_id,
                        "itunes_track_id": track.itunes_track_id,
                        "deezer_track_id": getattr(track, 'deezer_track_id', None),
                        "track_name": track.track_name,
                        "artist_name": track.artist_name,
                        "album_name": track.album_name,
                        "album_cover_url": track.album_cover_url,
                        "duration_ms": track.duration_ms,
                        "track_data_json": track_data,
                        "source": track.source
                    })

            return jsonify({"success": True, "tracks": selected_tracks, "source": active_source})

        # Fallback: no curated playlist exists (shouldn't happen after first scan)
        return jsonify({"success": True, "tracks": [], "source": active_source})

    except Exception as e:
        logger.error(f"Error getting discovery weekly: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/refresh', methods=['POST'])
@requires("music.discover")
def refresh_discover_data():
    """
    Force refresh discover page data (recent albums cache and curated playlists).
    Useful for initial setup or when data appears stale.
    """
    try:
        from core.watchlist_scanner import WatchlistScanner

        database = get_database()
        scanner = WatchlistScanner(_spotify_client(), database)

        logger.info("[Discover Refresh] Starting forced refresh of discover data...")

        refresh_pid = get_current_profile_id()

        # Cache recent albums from watchlist and similar artists
        logger.info("[Discover Refresh] Caching recent albums...")
        scanner.cache_discovery_recent_albums(profile_id=refresh_pid)

        # Curate playlists
        logger.info("[Discover Refresh] Curating discovery playlists...")
        scanner.curate_discovery_playlists(profile_id=refresh_pid)

        # Get counts for response
        active_source = _get_active_discovery_source()
        pid = get_current_profile_id()
        recent_albums = database.get_discovery_recent_albums(limit=100, source=active_source, profile_id=pid)
        release_radar = database.get_curated_playlist(f'release_radar_{active_source}', profile_id=pid) or []
        discovery_weekly = database.get_curated_playlist(f'discovery_weekly_{active_source}', profile_id=pid) or []

        logger.info(f"[Discover Refresh] Complete! Recent albums: {len(recent_albums)}, Release Radar: {len(release_radar)} tracks, Discovery Weekly: {len(discovery_weekly)} tracks")

        return jsonify({
            "success": True,
            "message": "Discover data refreshed",
            "source": active_source,
            "recent_albums_count": len(recent_albums),
            "release_radar_tracks": len(release_radar),
            "discovery_weekly_tracks": len(discovery_weekly)
        })

    except Exception as e:
        logger.error(f"Error refreshing discover data: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/diagnose', methods=['GET'])
@admin_only
def diagnose_discover_data():
    """
    Diagnostic endpoint to check the state of discover data.
    Returns counts of similar artists, discovery pool, recent albums, etc.
    """
    try:
        database = get_database()
        active_source = _get_active_discovery_source()
        pid = get_current_profile_id()

        with database._get_connection() as conn:
            cursor = conn.cursor()

            # Similar artists stats
            cursor.execute("SELECT COUNT(*) as total FROM similar_artists WHERE profile_id = ?", (pid,))
            total_similar = cursor.fetchone()['total']

            cursor.execute("SELECT COUNT(*) as count FROM similar_artists WHERE similar_artist_itunes_id IS NOT NULL AND profile_id = ?", (pid,))
            similar_with_itunes = cursor.fetchone()['count']

            cursor.execute("SELECT COUNT(*) as count FROM similar_artists WHERE similar_artist_spotify_id IS NOT NULL AND profile_id = ?", (pid,))
            similar_with_spotify = cursor.fetchone()['count']

            # Discovery pool stats
            cursor.execute("SELECT source, COUNT(*) as count FROM discovery_pool WHERE profile_id = ? GROUP BY source", (pid,))
            pool_by_source = {row['source']: row['count'] for row in cursor.fetchall()}

            # Recent albums stats
            cursor.execute("SELECT source, COUNT(*) as count FROM discovery_recent_albums WHERE profile_id = ? GROUP BY source", (pid,))
            albums_by_source = {row['source']: row['count'] for row in cursor.fetchall()}

            # Curated playlists
            cursor.execute("SELECT playlist_type, track_ids_json FROM discovery_curated_playlists WHERE profile_id = ?", (pid,))
            playlists = {}
            for row in cursor.fetchall():
                import json
                track_ids = json.loads(row['track_ids_json']) if row['track_ids_json'] else []
                playlists[row['playlist_type']] = len(track_ids)

            # Watchlist artists
            cursor.execute("SELECT COUNT(*) as total FROM watchlist_artists WHERE profile_id = ?", (pid,))
            total_watchlist = cursor.fetchone()['total']

            cursor.execute("SELECT COUNT(*) as count FROM watchlist_artists WHERE itunes_artist_id IS NOT NULL AND profile_id = ?", (pid,))
            watchlist_with_itunes = cursor.fetchone()['count']

        return jsonify({
            "success": True,
            "active_source": active_source,
            "similar_artists": {
                "total": total_similar,
                "with_itunes_id": similar_with_itunes,
                "with_spotify_id": similar_with_spotify
            },
            "discovery_pool": pool_by_source,
            "recent_albums": albums_by_source,
            "curated_playlists": playlists,
            "watchlist_artists": {
                "total": total_watchlist,
                "with_itunes_id": watchlist_with_itunes
            }
        })

    except Exception as e:
        logger.error(f"Error diagnosing discover data: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ========================================
# SEASONAL DISCOVERY ENDPOINTS
# ========================================

@bp.route('/api/discover/seasonal/current', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
@_discover_shelf_cache()
def get_current_seasonal_content():
    """Auto-detect and return current season's content"""
    try:
        from core.seasonal_discovery import get_seasonal_discovery_service

        database = get_database()
        seasonal_service = get_seasonal_discovery_service(_spotify_client(), database)

        # Get current season
        current_season = seasonal_service.get_current_season()

        if not current_season:
            return jsonify({"success": True, "season": None, "albums": [], "playlist_available": False})

        # Get seasonal config
        from core.seasonal_discovery import SEASONAL_CONFIG
        config = SEASONAL_CONFIG[current_season]

        # Get albums for active source (increased limit for more variety)
        active_source = _get_active_discovery_source()
        albums = seasonal_service.get_seasonal_albums(current_season, limit=40, source=active_source)

        # Check if playlist is curated for active source
        playlist_track_ids = seasonal_service.get_curated_seasonal_playlist(current_season, source=active_source)

        return jsonify({
            "success": True,
            "season": current_season,
            "name": config['name'],
            "description": config['description'],
            "icon": config['icon'],
            "albums": albums,
            "playlist_available": len(playlist_track_ids) > 0
        })

    except Exception as e:
        logger.error(f"Error getting current seasonal content: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/seasonal/<season_key>/albums', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
def get_seasonal_albums(season_key):
    """Get albums for a specific season"""
    try:
        from core.seasonal_discovery import get_seasonal_discovery_service, SEASONAL_CONFIG

        if season_key not in SEASONAL_CONFIG:
            return jsonify({"success": False, "error": "Invalid season"}), 400

        database = get_database()
        seasonal_service = get_seasonal_discovery_service(_spotify_client(), database)

        active_source = _get_active_discovery_source()
        albums = seasonal_service.get_seasonal_albums(season_key, limit=40, source=active_source)
        config = SEASONAL_CONFIG[season_key]

        return jsonify({
            "success": True,
            "season": season_key,
            "name": config['name'],
            "description": config['description'],
            "icon": config['icon'],
            "albums": albums
        })

    except Exception as e:
        logger.error(f"Error getting seasonal albums: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/seasonal/current/playlist', methods=['GET'])
@bp.route('/api/discover/seasonal-playlist', methods=['GET'])
@bp.route('/api/discover/seasonal/<season_key>/playlist', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS}, holiday=False)
def get_seasonal_playlist(season_key='current'):
    """Get curated playlist for a specific season (or current season)."""
    try:
        from core.seasonal_discovery import get_seasonal_discovery_service, SEASONAL_CONFIG

        database = get_database()
        seasonal_service = get_seasonal_discovery_service(_spotify_client(), database)

        if season_key == 'current':
            season_key = seasonal_service.get_current_season()
            if not season_key:
                return jsonify({"success": True, "tracks": []})

        if season_key not in SEASONAL_CONFIG:
            return jsonify({"success": False, "error": "Invalid season"}), 400

        # Get curated track IDs for active source
        active_source = _get_active_discovery_source()
        track_ids = seasonal_service.get_curated_seasonal_playlist(season_key, source=active_source)

        if not track_ids:
            return jsonify({"success": True, "tracks": []})

        # Use source-appropriate ID column for lookups (deezer pool rows
        # carry deezer_track_id — the old spotify/itunes binary choice
        # missed them entirely)
        from core.seasonal_vibes import seasonal_track_id_column
        track_id_col = seasonal_track_id_column(active_source)

        # Fetch track details from seasonal tracks or discovery pool (filtered by source)
        tracks = []
        with database._get_connection() as conn:
            cursor = conn.cursor()

            for track_id in track_ids:
                # Try seasonal_tracks first (filtered by source)
                cursor.execute("""
                    SELECT
                        spotify_track_id,
                        track_name,
                        artist_name,
                        album_name,
                        album_cover_url,
                        duration_ms,
                        popularity,
                        track_data_json
                    FROM seasonal_tracks
                    WHERE spotify_track_id = ? AND source = ?
                """, (track_id, active_source))

                result = cursor.fetchone()

                if result:
                    track_dict = dict(result)
                    # Parse track_data_json if available
                    if track_dict.get('track_data_json'):
                        try:
                            import json
                            track_dict['track_data_json'] = json.loads(track_dict['track_data_json'])
                        except Exception as e:
                            logger.debug("track_data_json parse: %s", e)
                    tracks.append(track_dict)
                else:
                    # Try discovery_pool as fallback (filtered by source)
                    cursor.execute(f"""
                        SELECT
                            {track_id_col} as spotify_track_id,
                            track_name,
                            artist_name,
                            album_name,
                            album_cover_url,
                            duration_ms,
                            popularity,
                            track_data_json
                        FROM discovery_pool
                        WHERE {track_id_col} = ? AND source = ?
                    """, (track_id, active_source))

                    result = cursor.fetchone()
                    if result:
                        track_dict = dict(result)
                        # Parse track_data_json if available
                        if track_dict.get('track_data_json'):
                            try:
                                import json
                                track_dict['track_data_json'] = json.loads(track_dict['track_data_json'])
                            except Exception as e:
                                logger.debug("discovery track_data_json parse: %s", e)
                        tracks.append(track_dict)

        config = SEASONAL_CONFIG[season_key]
        if season_key != 'christmas':
            # #2332: the christmas playlist is holiday music on purpose, the
            # other seasons follow the holiday setting
            from core.holiday_music import filter_tracks
            tracks = filter_tracks(tracks)

        return jsonify({
            "success": True,
            "season": season_key,
            "name": config['name'],
            "description": config['description'],
            "icon": config['icon'],
            "tracks": tracks
        })

    except Exception as e:
        logger.error(f"Error getting seasonal playlist: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/seasonal/refresh', methods=['POST'])
@requires("music.discover")
def refresh_seasonal_content():
    """Manually trigger seasonal content refresh (admin function)"""
    try:
        from core.seasonal_discovery import get_seasonal_discovery_service

        database = get_database()
        seasonal_service = get_seasonal_discovery_service(_spotify_client(), database)

        # Force populate current season in background thread (bypass 7-day threshold)
        import threading
        def populate_all():
            try:
                current_season = seasonal_service.get_current_season()
                if current_season:
                    logger.info(f"Force-refreshing seasonal content for: {current_season}")
                    seasonal_service.populate_seasonal_content(current_season)
                    seasonal_service.curate_seasonal_playlist(current_season)
                    logger.info(f"Seasonal content refreshed for: {current_season}")
                else:
                    logger.warning("ℹ️ No active season to refresh")
            except Exception as e:
                logger.error(f"Error in background seasonal population: {e}")

        thread = threading.Thread(target=populate_all, daemon=True)
        thread.start()

        return jsonify({"success": True, "message": "Seasonal content refresh started"})

    except Exception as e:
        logger.error(f"Error refreshing seasonal content: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

# ========================================
# PERSONALIZED PLAYLISTS ENDPOINTS
# ========================================

@bp.route('/api/discover/personalized/decade/<int:decade>', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_decade_playlist(decade):
    """Get tracks from a specific decade"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        tracks = service.get_decade_playlist(decade, limit=100)

        return jsonify({
            "success": True,
            "decade": decade,
            "tracks": tracks
        })

    except Exception as e:
        logger.error(f"Error getting decade playlist: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/popular-picks', methods=['GET'])
@bp.route('/api/discover/personalized/popular-picks', methods=['GET'])
@requires("music.access")
@_hide_blocked({'tracks': WORKS})
# a draw over the whole pool, 10s+ of cpu: kept like the other shelves (and
# warmed by web_server's discover warmer), not redrawn on every visit
@_discover_shelf_cache(key_extra=_discover_source_key)
def get_popular_picks_playlist():
    """Get high popularity tracks from discovery pool"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        tracks = service.get_popular_picks(limit=50)

        return jsonify({
            "success": True,
            "tracks": tracks
        })

    except Exception as e:
        logger.error(f"Error getting popular picks playlist: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/hidden-gems', methods=['GET'])
@bp.route('/api/discover/personalized/hidden-gems', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
# a draw over the whole pool, 10s+ of cpu: kept like the other shelves (and
# warmed by web_server's discover warmer), not redrawn on every visit
@_discover_shelf_cache(key_extra=_discover_source_key)
def get_hidden_gems_playlist():
    """Get hidden gems (low popularity) from discovery pool"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())
        pid = get_current_profile_id()

        # "best obscure, not random obscure" - the cached genre-taste profile
        # ranks candidates before the diversity cut. one draw per profile and
        # library scope at a time: tabs asking at once share it (#2816)
        from core.library_scope import current_library_scope
        from core.single_flight import StillBuilding
        try:
            tracks = _hidden_gems_builds.lead_or_join(
                (pid, repr(current_library_scope())),
                lambda: service.get_hidden_gems(
                    limit=50, taste_profile=_discover_genre_taste(database, pid)),
                20.0)
        except StillBuilding:
            return jsonify({"success": False, "error": "busy",
                            "message": "SoulSync is busy right now, try again in a few seconds."}
                           ), 503, {"Retry-After": "5"}

        return jsonify({
            "success": True,
            "tracks": tracks
        })

    except Exception as e:
        logger.error(f"Error getting hidden gems playlist: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

_DAILY_MIX_NAME = re.compile(r'^Daily Mix (\d+)$')


def _localized_daily_mix(mix):
    """`Daily Mix 3` is a name the builder stores; here it reads in the request's language."""
    name = mix.get('name') if isinstance(mix, dict) else None
    match = _DAILY_MIX_NAME.match(name) if isinstance(name, str) else None
    if not match:
        return mix
    return {**mix, 'name': _i18n_tr('discover.mixes.dailyMixName', n=match.group(1))}


@bp.route('/api/discover/personalized/daily-mixes', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'mixes[].tracks': WORKS, 'mixes[].artists': NAMES,
                'mixes[].explanation.seeds': NAMES})
def get_daily_mixes():
    """Daily Mixes - taste-clustered blends of owned + discovery tracks.

    Rebuilt aug 25 on core/personalized/daily_mixes.py: the legacy service's
    '50% your library' half permanently returned nothing (library tracks
    carry no source ids) so every mix degraded to a relabeled genre playlist,
    and the shelf feeder was rightly marked dead. These are the real thing -
    clustered from listening_history, mostly owned (playable now), flavored
    with similar-artist discovery, regenerated daily via TTL."""
    try:
        from core.personalized.daily_mixes import get_or_build_daily_mixes
        force = request.args.get('refresh') in ('1', 'true')
        payload = get_or_build_daily_mixes(
            get_database(), get_current_profile_id(), force=force)
        return jsonify({
            "success": True,
            "mixes": [_localized_daily_mix(m) for m in payload.get("mixes", [])],
            "generated_at": payload.get("generated_at"),
        })

    except Exception as e:
        logger.error(f"Error getting daily mixes: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/for-you', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'mixes[].tracks': WORKS})
@_discover_shelf_cache(_discover_taste_key)
def get_for_you_mixes():
    """on repeat, repeat rewind and any blends, read straight off listening
    history. owned tracks only, so they play straight away."""
    try:
        from core.personalized.for_you import build_for_you, localized
        payload = build_for_you(get_database(), get_current_profile_id())
        return jsonify({"success": True, "mixes": localized(payload.get("mixes", []))})
    except Exception as e:
        logger.error(f"Error building for-you mixes: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/flow', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_flow():
    """a fresh flow queue every call: favourites, their unplayed tracks, and
    their neighbours in your library. never cached, on purpose."""
    try:
        from core.personalized.for_you import build_flow
        payload = build_flow(get_database(), get_current_profile_id())
        return jsonify({"success": True, "tracks": payload.get("tracks", [])})
    except Exception as e:
        logger.error(f"Error building flow: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/backdrop-video', methods=['GET'])
@requires("music.discover")
def get_backdrop_video():
    """a music video id to play muted behind a banner, or null. the page asks
    only for the one banner on screen; the pick is remembered for a month."""
    artist = (request.args.get('artist') or '').strip()
    title = (request.args.get('title') or '').strip() or None
    if not artist:
        return jsonify({"success": False, "error": "artist required"}), 400
    try:
        from core.discovery.blocked import BlockedArtists
        if BlockedArtists.load(get_database(), get_current_profile_id()).blocks_name(artist):
            return jsonify({"success": True, "video_id": None})
        from core.discovery.video_backdrops import find_backdrop
        client = None
        if download_orchestrator is not None and hasattr(download_orchestrator, 'client'):
            client = download_orchestrator.client('youtube')
        return jsonify({"success": True,
                        "video_id": find_backdrop(get_database(), client, artist, title)})
    except Exception as e:
        logger.error(f"Error finding backdrop video: {e}")
        return jsonify({"success": True, "video_id": None})


@bp.route('/api/discover/moods', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'mixes[].tracks': WORKS})
def get_mood_mixes():
    """chill / focus / energy / feel good / late night, from the owned tracks
    on albums tagged that way. built once a day per profile (?refresh=1
    forces it)."""
    try:
        from core.discovery.moods import get_or_build_mood_mixes
        force = request.args.get('refresh') in ('1', 'true')
        payload = get_or_build_mood_mixes(get_database(), get_current_profile_id(), force=force)
        return jsonify({"success": True, "mixes": payload.get("mixes", []),
                        "generated_at": payload.get("generated_at")})
    except Exception as e:
        logger.error(f"Error building mood mixes: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/sound-mixes', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'mixes[].tracks': WORKS})
def get_sound_mixes():
    """this week's mixes of songs that belong together by sound and style,
    from your own library: the ones nearest what you play first, the rest take
    turns. empty while too little is analysed (``analysed`` of ``needed``) or
    the first sorting runs (``building``). ?refresh=1 draws them again"""
    try:
        from core.personalized.sound_mixes import get_or_build
        force = request.args.get('refresh') in ('1', 'true')
        return jsonify({"success": True, **get_or_build(get_database(), get_current_profile_id(), force=force)})
    except Exception as e:
        logger.error(f"Error building sound mixes: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/discovery-shuffle', methods=['GET'])
@bp.route('/api/discover/personalized/discovery-shuffle', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
# a draw over the whole pool, 10s+ of cpu: kept like the other shelves (and
# warmed by web_server's discover warmer), not redrawn on every visit
@_discover_shelf_cache(key_extra=_discover_source_key)
def get_discovery_shuffle():
    """Get Discovery Shuffle playlist - random tracks from discovery pool"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        limit = int(request.args.get('limit', 50))
        tracks = service.get_discovery_shuffle(limit=limit)

        return jsonify({
            "success": True,
            "tracks": tracks
        })

    except Exception as e:
        logger.error(f"Error getting discovery shuffle playlist: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ========================================================================
# Personalized Playlists v2 — unified storage + manager-backed routes.
# Wraps every personalized playlist (Group A + Group B) behind one API
# surface. Generators in `core/personalized/generators/` register at
# import time; this set of routes exposes the manager for the UI.
# Legacy `/api/discover/personalized/...` endpoints stay alive for
# backward compat during the UI migration window.
# ========================================================================

# Trigger registration of every generator (side-effect import).
from core.personalized import generators as _personalized_generators  # noqa: F401
from core.personalized import api as _personalized_api
from core.personalized.manager import PersonalizedPlaylistManager as _PersonalizedManager


def _build_personalized_manager():
    """Construct a manager wired with whatever each generator needs.

    Per-request construction: the underlying services are cheap
    accessors, so we don't bother caching. If profiling shows
    overhead, this becomes a module-level lazy singleton."""
    from core.personalized_playlists import get_personalized_playlists_service
    from core.seasonal_discovery import get_seasonal_discovery_service
    database = get_database()
    deps = types.SimpleNamespace(
        database=database,
        service=get_personalized_playlists_service(database, _spotify_client()),
        seasonal_service=get_seasonal_discovery_service(_spotify_client(), database),
        get_current_profile_id=get_current_profile_id,
        get_active_discovery_source=_get_active_discovery_source,
    )
    return _PersonalizedManager(database=database, deps=deps)


# ── personalized playlist endpoints live in api/personalized.py now ─────────


# ─── Unified blocklist (artist/album/track) — Phase 1 ───
# Distinct from /api/library/blacklist (download source skipping). Profile-
# scoped. On add, the other metadata sources' IDs are resolved synchronously
# (best-effort) so a ban survives a source switch immediately.

@bp.route('/api/blocklist', methods=['GET'])
@requires("music.access")
def get_blocklist():
    try:
        entity_type = request.args.get('entity_type')
        if entity_type and entity_type not in ('artist', 'album', 'track'):
            return jsonify({"success": False, "error": "invalid entity_type"}), 400
        entries = get_database().get_blocklist(get_current_profile_id(), entity_type=entity_type)
        return jsonify({"success": True, "entries": entries})
    except Exception as e:
        logger.error(f"Error getting blocklist: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def _add_to_blocklist(entity_type, name, ids, parent_name=None):
    """Add to the current profile's blocklist, resolving the OTHER sources now
    (best-effort) so the ban is cross-source from the first scan. Failures
    just leave a source unmatched."""
    ids = {'spotify_id': None, 'itunes_id': None, 'deezer_id': None,
           'musicbrainz_id': None, **{k: v for k, v in ids.items() if v}}
    try:
        from core.blocklist.backfill import resolve_missing_ids
        from core.blocklist.runtime import build_resolvers
        probe = {'entity_type': entity_type, 'name': name,
                 'parent_name': parent_name, **ids}
        ids.update(resolve_missing_ids(probe, build_resolvers()))
    except Exception as e:
        logger.debug("blocklist add backfill skipped: %s", e)
    return get_database().add_blocklist_entry(
        get_current_profile_id(), entity_type, name,
        spotify_id=ids['spotify_id'], itunes_id=ids['itunes_id'],
        deezer_id=ids['deezer_id'], musicbrainz_id=ids['musicbrainz_id'],
        parent_name=parent_name)


@bp.route('/api/blocklist', methods=['POST'])
@requires("music.access")
def add_blocklist():
    try:
        data = request.get_json() or {}
        entity_type = (data.get('entity_type') or '').strip().lower()
        name = (data.get('name') or '').strip()
        if entity_type not in ('artist', 'album', 'track') or not name:
            return jsonify({"success": False, "error": "entity_type and name are required"}), 400

        # The source the user searched + its id for this item.
        source = (data.get('source') or '').strip().lower()
        source_id = (data.get('source_id') or '').strip() or None
        ids = {'spotify_id': None, 'itunes_id': None, 'deezer_id': None, 'musicbrainz_id': None}
        col = {'spotify': 'spotify_id', 'itunes': 'itunes_id',
               'deezer': 'deezer_id', 'musicbrainz': 'musicbrainz_id'}.get(source)
        if col and source_id:
            ids[col] = source_id

        new_id = _add_to_blocklist(entity_type, name, ids, data.get('parent_name'))
        if not new_id:
            return jsonify({"success": False, "error": "Could not add entry"}), 500
        logger.info("Blocklisted %s '%s'", entity_type, name)
        return jsonify({"success": True, "id": new_id})
    except Exception as e:
        logger.error(f"Error adding blocklist entry: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ── discovery feedback (plan 5c): more / less / not now / block ──

_FEEDBACK_ACTIONS = ('more', 'less', 'not_now', 'block', 'save')


@bp.route('/api/discover/feedback', methods=['POST'])
@requires("music.discover")
def post_discovery_feedback():
    """One answer from a recommendation's ⋯ menu. ``entity`` is {type, name,
    artist_name?, ids?: {source: id}}; ``explanation`` is the one it was shown
    with. Block writes the blocklist (the artist, for a track or album); save
    puts it in the inbox's saved list."""
    try:
        from core.discovery import feedback as _feedback
        data = request.get_json() or {}
        action = str(data.get('action') or '')
        entity = data.get('entity') if isinstance(data.get('entity'), dict) else {}
        if action not in _FEEDBACK_ACTIONS:
            return jsonify({"success": False, "error": "unknown action"}), 400
        if action == 'save':
            # keep it for later: the inbox's saved list, not a taste signal
            from core.discovery import inbox as _inbox
            new_id = _inbox.save_rec(get_database(), get_current_profile_id(), entity,
                                     data.get('explanation'), str(data.get('image_url') or ''))
        elif action == 'block':
            is_artist = entity.get('type') == 'artist'
            name = (entity.get('name') if is_artist else entity.get('artist_name')) or ''
            if not str(name).strip():
                return jsonify({"success": False, "error": "nothing to block"}), 400
            ids = {}
            if is_artist:
                ids = {f'{src}_id': v for src, v in (entity.get('ids') or {}).items()
                       if src in ('spotify', 'itunes', 'deezer', 'musicbrainz') and v}
            new_id = _add_to_blocklist('artist', str(name).strip(), ids)
        else:
            new_id = _feedback.record(get_database(), get_current_profile_id(), action,
                                      entity, data.get('explanation'))
        if not new_id:
            return jsonify({"success": False, "error": "that can't be recorded"}), 400
        # nothing to invalidate: hiding runs outside the shelf cache; the
        # re-ranked shelves (similar artists, listening recs) key on this
        # profile's feedback, and BYLT picks it up on its next generation
        return jsonify({"success": True, "id": new_id, "action": action})
    except Exception as e:
        logger.error(f"Error recording discovery feedback: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/feedback', methods=['GET'])
@requires("music.discover")
def list_discovery_feedback():
    """This profile's feedback still in force, newest first."""
    try:
        rows = get_database().get_discovery_feedback(get_current_profile_id())
        return jsonify({"success": True, "feedback": [
            {k: r.get(k) for k in ('id', 'entity_type', 'name', 'artist_name', 'kind',
                                   'created_at', 'expires_at')} for r in rows]})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/feedback/<int:feedback_id>', methods=['DELETE'])
@requires("music.discover")
def undo_discovery_feedback(feedback_id):
    try:
        ok = get_database().remove_discovery_feedback(get_current_profile_id(), feedback_id)
        return jsonify({"success": ok})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/feedback', methods=['DELETE'])
@requires("music.discover")
def reset_discovery_taste():
    """Forget every more / less / not now. Blocks stay: they're the blocklist."""
    try:
        cleared = get_database().clear_discovery_feedback(get_current_profile_id())
        return jsonify({"success": True, "cleared": cleared})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ── left out of your taste (core/personalized/left_out.py) ──

@bp.route('/api/discover/left-out', methods=['GET'])
@requires("music.discover")
@device_playback
def list_left_out():
    """What this profile keeps out of its recommendations, newest first."""
    try:
        from core.personalized import left_out
        return jsonify({"success": True, "items": left_out.items(get_database(), get_current_profile_id())})
    except Exception as e:
        logger.error(f"Error reading what is left out: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/left-out', methods=['POST'])
@requires("music.discover")
@device_playback
def add_left_out():
    """Keep a song, an artist, a playlist or a mix from shaping what this
    profile is recommended. ``{kind, name, artist?, key?}``: a song needs its
    artist, a playlist its id and a mix its key as ``key``. Its plays still
    count in history, stats and scrobbles. ``plays``: how many it has now."""
    try:
        from core.personalized import left_out
        data = request.get_json(silent=True) or {}
        kind, key, pid = str(data.get('kind') or ''), data.get('key'), get_current_profile_id()
        if kind == 'playlist' and not _playlist_is_mine(key, pid):
            return jsonify({"success": False, "error": "Playlist not found"}), 404
        made = left_out.leave_out(get_database(), pid, kind, data.get('name'), artist=data.get('artist'), key=key)
        if not made:
            return jsonify({"success": False, "error": "Say what to leave out"}), 400
        return jsonify({"success": True, **made})
    except Exception as e:
        logger.error(f"Error leaving something out: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/left-out/<int:item_id>', methods=['DELETE'])
@requires("music.discover")
@device_playback
def remove_left_out(item_id):
    """Let it shape recommendations again, its old plays too."""
    try:
        from core.personalized import left_out
        if not left_out.put_back(get_database(), get_current_profile_id(), item_id):
            return jsonify({"success": False, "error": "Not found"}), 404
        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"Error putting something back: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def _playlist_is_mine(playlist_id, profile_id) -> bool:
    """its own, or one shared with it"""
    from core.playlists import collab
    try:
        db = get_database()
        return collab.role_of(db, db.get_mirrored_playlist(int(playlist_id)), profile_id) is not None
    except (TypeError, ValueError):
        return False


# ── further out: artists two steps from your taste (core/discovery/further_out) ──

@bp.route('/api/discover/further-out', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS, 'artists[].explanation.seeds': NAMES, 'artists[].via': NAMES})
def discover_further_out():
    """artists your recommendations are like, each "via" the ones that lead
    there. the dial decides the reach. fetched again weekly in the background"""
    try:
        from core.discovery import further_out as F
        from core.discovery.cold_start import owned_names
        db = get_database()
        pid = get_current_profile_id()
        started = F.refresh_if_stale(db, pid, lambda: F.musicmap_fetcher(_spotify_client))
        level = _profile_dial()
        artists = F.read(db, pid, level, owned=lambda names: owned_names(db, names))
        source = _get_active_discovery_source()
        for a in artists:
            a["artist_id"] = {
                'spotify': a.get("spotify_artist_id"), 'deezer': a.get("deezer_artist_id"),
                'musicbrainz': a.get("musicbrainz_artist_id"),
            }.get(source) or a.get("itunes_artist_id")
            a["source"] = source
            a["explanation"] = _explanation('via', a["via"], _consensus_confidence(len(a["via"])))
        return jsonify({"success": True, "artists": artists, "source": source, "count": len(artists),
                        "refreshing": started or F.is_running(pid), "level": level})
    except Exception as e:
        logger.error(f"Error reading further out: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ── shows near you: one area search, every artist you care about (core/discovery/nearby_shows) ──

def _ticketmaster_key():
    from core import concerts_client
    return concerts_client._cfg("concerts.ticketmaster_api_key") or None


@bp.route('/api/discover/shows', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'shows': ARTISTS, 'shows[].artists': NAMES})
def discover_shows():
    """shows in the profile's area by artists it watches, owns, plays or is
    recommended, from the cached area search (refreshed in the background)"""
    try:
        from core.discovery import nearby_shows as N
        out = N.for_profile(get_database(), get_current_profile_id(), _ticketmaster_key())
        return jsonify({"success": True, **out})
    except Exception as e:
        logger.error(f"Error reading shows near you: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/shows/places', methods=['GET'])
@requires("music.discover")
def discover_show_places():
    """places matching a city or postal code. only the typed text leaves the server"""
    try:
        from core.discovery import nearby_shows as N
        return jsonify({"success": True, "places": N.geocode(request.args.get('q', ''))})
    except Exception as e:
        logger.warning(f"place lookup failed: {e}")
        return jsonify({"success": False, "error": "Couldn't look that place up"}), 502


@bp.route('/api/discover/shows/area', methods=['PUT'])
@requires("music.discover")
def discover_set_show_area():
    """this profile's area: {label, lat, lon, radius_km, country_code}, or {area: null} to clear"""
    try:
        from core.discovery import nearby_shows as N
        body = request.get_json(silent=True) or {}
        area = None if body.get('area', True) is None else body
        db, pid, key = get_database(), get_current_profile_id(), _ticketmaster_key()
        saved = N.set_area(db, pid, area)
        refreshing = bool(saved and key and (N.refresh_if_stale(db, saved, key) or N.is_running(saved)))
        if key:
            # the inbox (and discover's poster) read the same area: bring them along now
            from core.discovery import inbox
            inbox.refresh_in_background(db, pid)
        return jsonify({"success": True, "area": saved, "configured": bool(key), "refreshing": refreshing})
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error saving the show area: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/shows/refresh', methods=['POST'])
@requires("music.discover")
def discover_refresh_shows():
    try:
        from core.discovery import nearby_shows as N
        area = N.get_area(get_database(), get_current_profile_id())
        key = _ticketmaster_key()
        if not area or not key:
            return jsonify({"success": False, "error": "Set your area and a Ticketmaster key first"}), 400
        return jsonify({"success": True, "started": N.refresh_if_stale(get_database(), area, key, force=True)})
    except Exception as e:
        logger.error(f"Error refreshing shows: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/shows.ics', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'shows': ARTISTS})
def discover_shows_calendar():
    """the shows as a calendar file. ?reason=watchlist,library limits them,
    ?id=<show id> (repeatable) is just those shows"""
    try:
        from flask import Response
        from core.discovery import nearby_shows as N
        from core.discovery.blocked import BlockedArtists
        db = get_database()
        pid = get_current_profile_id()
        shows = N.for_profile(db, pid, _ticketmaster_key()).get("shows") or []
        blocked = BlockedArtists.load(db, pid)
        shows = [s for s in shows if not blocked.blocks_artist(s)]
        wanted = {r for r in str(request.args.get('reason') or '').split(',') if r in N.REASONS}
        if wanted:
            shows = [s for s in shows if s.get('reason') in wanted]
        ids = {i for i in request.args.getlist('id') if i}
        if ids:
            shows = [s for s in shows if str(s.get('id')) in ids]
        name = "concert.ics" if len(ids) == 1 else "upcoming-concerts.ics"
        return Response(N.ics(shows), mimetype='text/calendar',
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    except Exception as e:
        logger.error(f"Error building the shows calendar: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ── charts: the most played in a country, with movement (core/discovery/charts) ──

@bp.route('/api/discover/charts', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'rows': WORKS})
def discover_charts():
    """the latest snapshot of a chart (kind songs|albums) for the profile's
    country (or ?region=, "world" for all of them), one style of it with
    ?style=, each row with its movement, peak, days at #1 and
    whether you own it. a chart older than 5 h is fetched again in the
    background; the answer says so (refreshing). ?refresh=1 fetches now (the
    page's try again).

    a chart we've never fetched is fetched as interactive (deezer doesn't keep
    a person waiting behind the scanners) and this waits a few seconds for it,
    so the first answer usually has the rows. it never waits longer: the page
    asks again while refreshing"""
    try:
        from core.discovery import charts as C
        db = get_database()
        kind = request.args.get('kind', 'songs')
        if kind not in C.KINDS:
            return jsonify({"success": False, "error": "kind is songs or albums"}), 400
        region = str(request.args.get('region') or C.profile_region(db, get_current_profile_id())).lower()
        if region not in C.COUNTRIES:
            return jsonify({"success": False, "error": "unknown region"}), 400
        style = str(request.args.get('style') or '').lower() or None
        if style and style not in C.STYLES:
            return jsonify({"success": False, "error": "unknown style"}), 400
        chart = C.chart_key(region, style)
        force = request.args.get('refresh') in ('1', 'true')
        with db._get_connection() as conn:
            out = C.read(conn, chart, kind)
        cold = not out["rows"] and not C.fetched(chart, kind)
        started = C.refresh_if_stale(db, chart, kind, force=force, interactive=cold or force)
        if cold and (started or C.is_running(chart, kind)):
            C.wait_for_rows(chart, kind)
            started = False  # it may have finished (or failed) while we waited
            with db._get_connection() as conn:
                out = C.read(conn, chart, kind)
        if not out["rows"]:
            out = C.fetched(chart, kind) or out
        out["region"], out["style"] = region, style
        out["country"] = C.COUNTRIES[region]
        out["refreshing"] = started or C.is_running(chart, kind)
        out["can_save"] = kind == 'songs' and out.get("source") == 'deezer' and bool(out.get("playlist_id"))
        return jsonify({"success": True, **out})
    except Exception as e:
        logger.error(f"Error reading charts: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/charts/regions', methods=['GET'])
@requires("music.discover")
def discover_chart_regions():
    try:
        from core.discovery import charts as C
        db = get_database()
        return jsonify({"success": True, "regions": C.regions(),
                        "styles": [{"id": key, "name": style[0]} for key, style in C.STYLES.items()],
                        "region": C.profile_region(db, get_current_profile_id())})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/charts/region', methods=['PUT'])
@requires("music.discover")
def discover_chart_region_set():
    from core.discovery import charts as C
    region = str((request.get_json(silent=True) or {}).get('region') or '')
    if not C.set_profile_region(get_database(), get_current_profile_id(), region):
        return jsonify({"success": False, "error": "unknown region"}), 400
    return jsonify({"success": True, "region": region.lower()})


@bp.route('/api/discover/charts/save', methods=['POST'])
@requires("music.discover")
def discover_chart_save():
    """keep a country's song chart as a mirrored playlist of this profile's,
    refreshed like every Deezer mirror, ready to sync or to get the missing
    songs from"""
    try:
        from core.discovery import charts as C
        db = get_database()
        region = str((request.get_json(silent=True) or {}).get('region') or
                     C.profile_region(db, get_current_profile_id())).lower()
        with db._get_connection() as conn:
            chart = C.read(conn, region, 'songs')
        if chart.get("source") != 'deezer' or not chart.get("playlist_id") or not chart["rows"]:
            return jsonify({"success": False, "error": "This chart can't be kept as a playlist yet"}), 400
        # blocked artists stay out of the playlist, as off every discover surface
        from core.discovery.blocked import BlockedArtists
        blocked = BlockedArtists.load(db, get_current_profile_id())
        rows = [r for r in chart["rows"] if not blocked.hides({"artist_name": r["artist"], "name": r["title"]})]
        tracks = [{"track_name": r["title"] or "", "artist_name": r["artist"] or "", "album_name": r["album"] or "",
                   "source_track_id": r["deezer_id"] or "", "image_url": r["image"]} for r in rows]
        pid = db.mirror_playlist(source='deezer', source_playlist_id=str(chart["playlist_id"]),
                                 name=f"Top {C.COUNTRIES.get(region, region.upper())}", tracks=tracks,
                                 profile_id=get_current_profile_id(), owner='Deezer Charts',
                                 description="Deezer's chart for the country, kept up to date")
        if pid is None:
            return jsonify({"success": False, "error": "Couldn't keep it"}), 500
        return jsonify({"success": True, "playlist_id": pid})
    except Exception as e:
        logger.error(f"Error saving a chart: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ── music news: stories from music sites, and the ones about your artists (core/discovery/news) ──

def _news_hidden(db, pid):
    """a story goes when one of its artists is blocked, or its title names a
    blocked artist the profile doesn't have (top stories carry no matches)"""
    from core.discovery import news as N
    from core.discovery.blocked import BlockedArtists
    blocked = BlockedArtists.load(db, pid)
    if blocked.is_empty:
        return None
    by_name = N.Matcher([{"name": n, "names": [n]} for n in blocked.names], loose=True) if blocked.names else None
    return lambda story: blocked.hides(story) or bool(
        by_name and by_name.match(story["title"], story.get("summary") or "", []))


def _news_saved_ids(db, pid):
    """the stories this profile saved to its inbox"""
    out = set()
    try:
        with db._get_connection() as conn:
            for (key,) in conn.execute("SELECT entity_key FROM discovery_inbox WHERE profile_id = ? "
                                       "AND kind = 'artist_news' AND state = 'saved' "
                                       "AND entity_key LIKE '%news:%'", (pid,)).fetchall():
                m = re.search(r"news:(\d+)", key or '')
                if m:
                    out.add(int(m.group(1)))
    except Exception as exc:  # noqa: BLE001 - not knowing what's saved isn't an error
        logger.debug("news saved lookup failed: %s", exc)
    return out


@bp.route('/api/discover/news', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'stories': WORKS})
def discover_news():
    """music news, newest first. mode for-you (about this profile's artists)
    or top (everything), an optional group. read from what the news worker
    stored; this never fetches"""
    try:
        from core.discovery import news as N
        from core.image_cache import cached_image_url
        from core.profile_context import is_admin_request
        db, pid = get_database(), get_current_profile_id()
        mode = 'top' if request.args.get('mode') == 'top' else 'for-you'
        group = str(request.args.get('group') or '')
        if group and group not in N.GROUPS:
            return jsonify({"success": False, "error": "unknown group"}), 400
        try:
            limit = int(request.args.get('limit') or 30)
            offset = int(request.args.get('offset') or 0)
        except ValueError:
            return jsonify({"success": False, "error": "limit and offset are numbers"}), 400
        out = N.read_stories(db, pid, mode=mode, group=group, limit=limit, offset=offset,
                             hidden=_news_hidden(db, pid))
        saved = _news_saved_ids(db, pid)
        for story in out["stories"]:
            story["image"] = cached_image_url(story["image"]) if story["image"] else None
            story["saved"] = story["id"] in saved
        return jsonify({"success": True, "mode": mode, "group": group, **out,
                        "groups": N.groups(db), "failing": N.failing_feeds(db),
                        "enabled": N.enabled(), "refreshing": N.is_running(),
                        "last_run": N.status()["last_run"], "admin": is_admin_request()})
    except Exception as e:
        logger.error(f"Error reading music news: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/news/notify', methods=['GET', 'PUT'])
@requires("music.discover")
def discover_news_notify():
    """tell this profile when an artist on its watchlist is in the news. {on}"""
    from core.discovery import news as N
    db = get_database()
    pid = get_current_profile_id()
    if request.method == 'PUT':
        N.set_notify(db, pid, bool((request.get_json(silent=True) or {}).get('on')))
    return jsonify({"success": True, "on": N.notify_on(db, pid)})


@bp.route('/api/discover/news/artist', methods=['GET'])
@requires("music.access")
@_hide_blocked({'stories': WORKS})
def discover_news_for_artist():
    """the newest stories about one artist, for its page (?name=, and
    &alias= for each other name it goes by). empty while news is off"""
    try:
        from core.discovery import news as N
        name = " ".join(str(request.args.get('name') or '').split())[:200]
        if not name or not N.enabled():
            return jsonify({"success": True, "stories": []})
        aliases = [a for a in request.args.getlist('alias') if a][:10]
        return jsonify({"success": True, "stories": N.artist_stories(get_database(), name, aliases)})
    except Exception as e:
        logger.error(f"Error reading artist news: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/news/<int:story_id>/save', methods=['POST'])
@requires("music.discover")
def discover_news_save(story_id):
    """keep a story in the inbox's saved list"""
    try:
        from core.discovery import inbox as _inbox
        from core.discovery import news as N
        db, pid = get_database(), get_current_profile_id()
        story = N.story(db, pid, story_id)
        if story is None:
            return jsonify({"success": False, "error": "No such story"}), 404
        artist = (story["artists"] or [{}])[0].get("name") or ''
        item_id = _inbox.upsert(db, pid, 'artist_news', _inbox.item_key(artist, f"news:{story_id}", ''),
                                title=story["title"], artist_name=artist, image_url=story["image"] or '',
                                item_date=(story["published"] or '')[:10],
                                payload={'url': story["link"], 'provider': 'music-news',
                                         'site': story["source"]["name"], 'summary': story["summary"] or None},
                                state='saved')
        ok = bool(item_id) and _inbox.set_state(db, pid, item_id, 'saved')
        return jsonify({"success": ok})
    except Exception as e:
        logger.error(f"Error saving a news story: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/news/feeds', methods=['GET'])
@admin_only
def discover_news_feeds():
    """every feed with its health, and the groups"""
    from core.discovery import news as N
    db = get_database()
    feeds = N.feed_list(db)
    groups = [{"id": g, "label": N.group_label(g),
               "feeds": sum(1 for f in feeds if f["group"] == g),
               "enabled": sum(1 for f in feeds if f["group"] == g and f["enabled"])}
              for g in N.GROUPS]
    return jsonify({"success": True, "feeds": feeds, "groups": [g for g in groups if g["feeds"]],
                    "all_groups": [{"id": g, "label": N.group_label(g)} for g in N.GROUPS],
                    "enabled": N.enabled(), "refreshing": N.is_running(), "last_run": N.status()["last_run"]})


@bp.route('/api/discover/news/feeds', methods=['POST'])
@admin_only
def discover_news_feed_add():
    from core.discovery import news as N
    body = request.get_json(silent=True) or {}
    feed, error = N.add_feed(get_database(), body.get('url') or '', body.get('name') or '',
                             body.get('group') or 'custom')
    if feed is None:
        return jsonify({"success": False, "error": error}), 400
    return jsonify({"success": True, "feed": feed})


@bp.route('/api/discover/news/feeds/<int:feed_id>', methods=['PUT'])
@admin_only
def discover_news_feed_set(feed_id):
    from core.discovery import news as N
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get('enabled'), bool):
        return jsonify({"success": False, "error": "enabled is true or false"}), 400
    if not N.set_feed_enabled(get_database(), feed_id, body['enabled']):
        return jsonify({"success": False, "error": "No such feed"}), 404
    return jsonify({"success": True})


@bp.route('/api/discover/news/feeds/<int:feed_id>', methods=['DELETE'])
@admin_only
def discover_news_feed_remove(feed_id):
    from core.discovery import news as N
    ok, error = N.remove_feed(get_database(), feed_id)
    if not ok:
        return jsonify({"success": False, "error": error}), 404 if error == "No such feed" else 400
    return jsonify({"success": True})


@bp.route('/api/discover/news/groups/<group>', methods=['PUT'])
@admin_only
def discover_news_group_set(group):
    from core.discovery import news as N
    body = request.get_json(silent=True) or {}
    if group not in N.GROUPS or not isinstance(body.get('enabled'), bool):
        return jsonify({"success": False, "error": "unknown group, or enabled isn't true or false"}), 400
    return jsonify({"success": True, "changed": N.set_group_enabled(get_database(), group, body['enabled'])})


@bp.route('/api/discover/news/settings', methods=['PUT'])
@admin_only
def discover_news_settings():
    """music news on or off for the whole server: off, no feed is asked"""
    from core.discovery import news as N
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get('enabled'), bool):
        return jsonify({"success": False, "error": "enabled is true or false"}), 400
    N.set_enabled(body['enabled'])
    return jsonify({"success": True, "enabled": body['enabled']})


@bp.route('/api/discover/news/refresh', methods=['POST'])
@admin_only
def discover_news_refresh():
    """ask every enabled feed now, past its wait. the worker does it, not
    this request"""
    from core.discovery import news as N
    if not N.enabled():
        return jsonify({"success": False, "error": "Music news is off"}), 400
    N.nudge(force=True)
    return jsonify({"success": True, "started": True})


# ── blocked genres: never recommended (core/discovery/genre_blocks) ──

@bp.route('/api/discover/genre-blocks', methods=['GET'])
@requires("music.discover")
def list_genre_blocks():
    """This profile's blocked genres, and (?suggest=1) the genres its
    library and suggestions use most, to pick from."""
    try:
        from core.discovery import genre_blocks as _gb
        db = get_database()
        out = {"success": True, "genres": _gb.list_blocks(db, get_current_profile_id())}
        if request.args.get('suggest'):
            out["suggestions"] = _gb.common_genres(db)
        return jsonify(out)
    except Exception as e:
        logger.error(f"Error listing blocked genres: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/genre-blocks', methods=['POST'])
@requires("music.discover")
def add_genre_block():
    try:
        from core.discovery import genre_blocks as _gb
        genre = str((request.get_json(silent=True) or {}).get('genre') or '')
        if not _gb.add_block(get_database(), get_current_profile_id(), genre):
            return jsonify({"success": False, "error": "give a genre"}), 400
        return jsonify({"success": True, "genres": _gb.list_blocks(get_database(), get_current_profile_id())})
    except Exception as e:
        logger.error(f"Error blocking a genre: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/genre-blocks', methods=['DELETE'])
@requires("music.discover")
def remove_genre_block():
    try:
        from core.discovery import genre_blocks as _gb
        genre = str((request.get_json(silent=True) or {}).get('genre') or request.args.get('genre') or '')
        removed = _gb.remove_block(get_database(), get_current_profile_id(), genre)
        return jsonify({"success": True, "removed": removed,
                        "genres": _gb.list_blocks(get_database(), get_current_profile_id())})
    except Exception as e:
        logger.error(f"Error unblocking a genre: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ── the discovery inbox (plan 6) ──

_INBOX_USER_STATES = ('unread', 'saved', 'dismissed')


@bp.route('/api/discover/inbox', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'items': WORKS})
def get_discovery_inbox():
    """What's worth coming back to. ``view`` is new (unread) or saved. A
    stale inbox starts a background refresh and answers with what it has;
    the sources line says which ones didn't answer last time."""
    try:
        from core.discovery import inbox as _inbox
        database, pid = get_database(), get_current_profile_id()
        view = 'saved' if request.args.get('view') == 'saved' else 'new'
        if _inbox.is_stale(database, pid):
            _inbox.refresh_in_background(database, pid)
        status = _inbox.status(database, pid)
        return jsonify({
            "success": True, "view": view,
            "items": _inbox.list_items(database, pid, view),
            "counts": {"unread": _inbox.unread_count(database, pid)},
            "sources": status.get('sources') or {},
            "unanswered": _inbox.unanswered(status),
            "refreshed_at": status.get('refreshed_at'),
            "refreshing": _inbox.is_refreshing(pid),
        })
    except Exception as e:
        logger.error(f"Error reading the discovery inbox: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/inbox/counts', methods=['GET'])
@signed_in
def get_discovery_inbox_counts():
    """The nav badge: how many are new. Asking also lets a stale inbox
    refresh in the background, so the badge can grow without anyone opening
    Discover first."""
    try:
        from core.discovery import inbox as _inbox
        database, pid = get_database(), get_current_profile_id()
        if _inbox.is_stale(database, pid):
            _inbox.refresh_in_background(database, pid)
        return jsonify({"success": True, "unread": _inbox.unread_count(database, pid)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/inbox/<int:item_id>/state', methods=['POST'])
@requires("music.access")
def set_discovery_inbox_state(item_id):
    """Save, dismiss, or put back as new. Added is observed, not set."""
    try:
        from core.discovery import inbox as _inbox
        state = str((request.get_json() or {}).get('state') or '')
        if state not in _INBOX_USER_STATES:
            return jsonify({"success": False, "error": "unknown state"}), 400
        ok = _inbox.set_state(get_database(), get_current_profile_id(), item_id, state)
        return jsonify({"success": ok})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/inbox/dismiss-all', methods=['POST'])
@requires("music.discover")
def dismiss_discovery_inbox():
    try:
        from core.discovery import inbox as _inbox
        n = _inbox.dismiss_all_unread(get_database(), get_current_profile_id())
        return jsonify({"success": True, "dismissed": n})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/inbox/refresh', methods=['POST'])
@requires("music.discover")
def refresh_discovery_inbox():
    try:
        from core.discovery import inbox as _inbox
        started = _inbox.refresh_in_background(get_database(), get_current_profile_id())
        return jsonify({"success": True, "started": started})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ── renewable mixes: recipes (plan 7) ──

def _recipe_card(row, payload, building=False, playlist_id=None):
    """One recipe as a mix card, in the daily-mix shape the page renders.
    ``playlist_id`` is the playlist that renews with it, when there is one."""
    from core.playlists.smart import songs_named
    from core.discovery.explain import explanation as _expl
    recipe = row.get('recipe') or {}
    payload = payload or {}
    return {
        "key": f"recipe_{row['id']}",
        "recipe_id": row['id'],
        "name": recipe.get('name') or 'Mix',
        "recipe": recipe,
        "explanation": payload.get('explanation') or _expl(
            'listened' if recipe.get('seeds') else 'genre',
            recipe.get('seeds') or recipe.get('genres') or []),
        "tracks": payload.get('tracks') or [],
        "counts": payload.get('counts') or {},
        "replaced": payload.get('replaced') or 0,
        # the filters it had to loosen to find anything
        "broadened": payload.get('broadened') or [],
        "generated_at": payload.get('generated_at'),
        "building": building,
        "playlist_id": playlist_id,
        # the songs it should sound like, for the editor: ids alone say nothing
        "sounds": songs_named(get_database(), recipe['sounds_like'], get_current_profile_id())
        if recipe.get('sounds_like') else [],
    }


@bp.route('/api/discover/recipes', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'mixes[].tracks': WORKS})
def list_mix_recipes():
    """Every recipe with its current mix, renewed if its schedule says so."""
    try:
        from core.personalized import recipe_playlist, recipes as _recipes
        database, pid = get_database(), get_current_profile_id()
        kept, rows = recipe_playlist.followed(database, pid), _recipes.list_recipes(database, pid)
        now = _recipes.current(database, pid, rows)
        mixes = [_recipe_card(row, now.get(row['id']), building=_recipes.is_building(pid, row['id']),
                              playlist_id=kept.get(row['id'])) for row in rows]
        return jsonify({"success": True, "mixes": mixes})
    except Exception as e:
        logger.error(f"Error listing mix recipes: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def _recipe_from_request():
    from core.personalized.recipes import Recipe
    return Recipe.from_dict(request.get_json() or {})


def _playlist_of_recipe(database, pid, recipe_id):
    from core.personalized.recipe_playlist import followed
    return followed(database, pid).get(int(recipe_id))


def _recipe_seed():
    """the draw a preview was made with, so what's built is what was shown"""
    seed = (request.get_json(silent=True) or {}).get('seed')
    return seed if isinstance(seed, str) and 0 < len(seed) <= 40 else None


@bp.route('/api/discover/recipes/preview', methods=['POST'])
@requires("music.discover")
@_hide_blocked({'mix.tracks': WORKS})
def preview_mix_recipe():
    """The songs a recipe would give, before it's saved. Nothing is kept."""
    try:
        from core.personalized import recipes as _recipes
        body = request.get_json(silent=True) or {}
        try:
            recipe = _recipes.Recipe.from_dict({**body, 'name': body.get('name') or 'Mix'})
        except ValueError as ve:
            return jsonify({"success": False, "error": str(ve)}), 400
        recipe_id = body.get('recipe_id')
        payload = _recipes.preview(get_database(), get_current_profile_id(), recipe,
                                   recipe_id if isinstance(recipe_id, int) else None, _recipe_seed())
        return jsonify({"success": True, "mix": {k: payload[k] for k in ('tracks', 'counts', 'broadened')}})
    except Exception as e:
        logger.error(f"Error previewing mix recipe: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes/starters', methods=['GET'])
@requires("music.discover")
# a starter's seeds are your most played: a blocked one never seeds a mix
@_hide_blocked({'starters[].recipe.seeds': NAMES})
def mix_recipe_starters():
    """one-tap recipes filled in from this profile's own listening"""
    try:
        from core.personalized import recipes as _recipes
        return jsonify({"success": True, "starters": _recipes.starters(get_database(), get_current_profile_id())})
    except Exception as e:
        logger.error(f"Error building recipe starters: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes', methods=['POST'])
@requires("music.discover")
def create_mix_recipe():
    try:
        from core.personalized import recipes as _recipes
        try:
            recipe = _recipe_from_request()
        except ValueError as ve:
            return jsonify({"success": False, "error": str(ve)}), 400
        database, pid = get_database(), get_current_profile_id()
        rid = _recipes.save_recipe(database, pid, recipe)
        row = _recipes.get_recipe(database, pid, rid)
        payload = _recipes.build_soon(database, pid, rid, seed=_recipe_seed())
        return jsonify({"success": True, "mix": _recipe_card(row, payload, _recipes.is_building(pid, rid))})
    except Exception as e:
        logger.error(f"Error creating mix recipe: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes/<int:recipe_id>', methods=['PUT'])
@requires("music.discover")
def update_mix_recipe(recipe_id):
    try:
        from core.personalized import recipes as _recipes
        try:
            recipe = _recipe_from_request()
        except ValueError as ve:
            return jsonify({"success": False, "error": str(ve)}), 400
        database, pid = get_database(), get_current_profile_id()
        if not _recipes.save_recipe(database, pid, recipe, recipe_id):
            return jsonify({"success": False, "error": "no such recipe"}), 404
        row = _recipes.get_recipe(database, pid, recipe_id)
        payload = _recipes.build_soon(database, pid, recipe_id, seed=_recipe_seed())
        return jsonify({"success": True,
                        "mix": _recipe_card(row, payload, _recipes.is_building(pid, recipe_id),
                                            _playlist_of_recipe(database, pid, recipe_id))})
    except Exception as e:
        logger.error(f"Error updating mix recipe: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes/<int:recipe_id>', methods=['DELETE'])
@requires("music.discover")
def delete_mix_recipe(recipe_id):
    try:
        from core.personalized import recipes as _recipes
        ok = _recipes.delete_recipe(get_database(), get_current_profile_id(), recipe_id)
        return jsonify({"success": ok}), (200 if ok else 404)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes/<int:recipe_id>/refresh', methods=['POST'])
@requires("music.discover")
@_hide_blocked({'mix.tracks': WORKS})
def refresh_mix_recipe(recipe_id):
    """A new generation now, whatever the schedule says."""
    try:
        from core.personalized import recipes as _recipes
        database, pid = get_database(), get_current_profile_id()
        payload = _recipes.get_or_build(database, pid, recipe_id, force=True,
                                        patience=_recipes.recipe_circle.SECONDS)
        if payload is None:
            return jsonify({"success": False, "error": "no such recipe"}), 404
        return jsonify({"success": True,
                        "mix": _recipe_card(_recipes.get_recipe(database, pid, recipe_id), payload,
                                            playlist_id=_playlist_of_recipe(database, pid, recipe_id))})
    except Exception as e:
        logger.error(f"Error refreshing mix recipe: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes/<int:recipe_id>/playlist', methods=['POST', 'DELETE'])
@requires("music.discover")
def follow_mix_recipe(recipe_id):
    """POST keeps the mix as one playlist that renews with it, with
    ``{"kept_apart": true}`` one whose downloads stay out of the library.
    DELETE stops that: the playlist stays, with the songs it has now."""
    try:
        from core.personalized import recipe_playlist
        database, pid = get_database(), get_current_profile_id()
        if request.method == 'DELETE':
            playlist_id = recipe_playlist.let_go(database, pid, recipe_id)
            if not playlist_id:
                return jsonify({"success": False, "error": "this mix has no playlist"}), 404
        else:
            asked = request.get_json(silent=True)
            playlist_id = recipe_playlist.follow(
                database, pid, recipe_id,
                kept_apart=isinstance(asked, dict) and asked.get('kept_apart') is True)
            if not playlist_id:
                return jsonify({"success": False, "error": "nothing to keep yet"}), 400
        return jsonify({"success": True, "playlist_id": playlist_id})
    except Exception as e:
        logger.error(f"Error keeping mix recipe as a playlist: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/recipes/<int:recipe_id>/keep', methods=['POST'])
@requires("music.discover")
def keep_mix_recipe(recipe_id):
    """Keep this one: the current generation becomes a normal playlist."""
    try:
        from core.personalized import recipes as _recipes
        name = str((request.get_json(silent=True) or {}).get('name') or '')
        playlist_id = _recipes.keep(get_database(), get_current_profile_id(), recipe_id, name)
        if not playlist_id:
            return jsonify({"success": False, "error": "nothing to keep yet"}), 400
        return jsonify({"success": True, "playlist_id": playlist_id})
    except Exception as e:
        logger.error(f"Error keeping mix recipe: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/blocklist/search', methods=['GET'])
@requires("music.access")
def search_blocklist_candidates():
    """Search the active metadata source for an artist/album/track to block.
    Thin wrapper over the manual-match service search so the modal doesn't need
    to know which source is active."""
    try:
        entity_type = (request.args.get('type') or 'artist').strip().lower()
        if entity_type not in ('artist', 'album', 'track'):
            return jsonify({"success": False, "error": "invalid type"}), 400
        query = (request.args.get('q') or '').strip()
        if not query:
            return jsonify({"success": True, "results": []})
        from core.metadata.registry import get_primary_source
        source = get_primary_source() or 'spotify'
        results = _search_service(source, entity_type, query)
        return jsonify({"success": True, "source": source, "results": results})
    except Exception as e:
        logger.error(f"Error searching blocklist candidates: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/blocklist/<int:entry_id>', methods=['DELETE'])
@requires("music.access")
def remove_blocklist(entry_id):
    try:
        ok = get_database().remove_blocklist_entry(get_current_profile_id(), entry_id)
        return jsonify({"success": ok})
    except Exception as e:
        logger.error(f"Error removing blocklist entry: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# The discover page's Blocked Artists modal. It used to keep its own global
# list (discovery_artist_blacklist); it now reads and writes this profile's
# artist blocklist, so both screens edit the one list discovery obeys.

@bp.route('/api/discover/artist-blacklist', methods=['GET'])
@requires("music.discover")
def get_discovery_artist_blacklist():
    """This profile's blocked artists, in the modal's shape."""
    try:
        rows = get_database().get_blocklist(get_current_profile_id(), entity_type='artist')
        entries = [{
            'id': r.get('id'),
            'artist_name': r.get('name'),
            'spotify_artist_id': r.get('spotify_id'),
            'itunes_artist_id': r.get('itunes_id'),
            'deezer_artist_id': r.get('deezer_id'),
            'created_at': r.get('created_at'),
        } for r in rows or []]
        return jsonify({"success": True, "entries": entries})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/artist-blacklist', methods=['POST'])
@requires("music.discover")
def add_discovery_artist_blacklist():
    """Block an artist (this profile's blocklist)."""
    try:
        data = request.get_json() or {}
        artist_name = (data.get('artist_name') or '').strip()
        if not artist_name:
            return jsonify({"success": False, "error": "artist_name is required"}), 400

        new_id = _add_to_blocklist('artist', artist_name, {
            'spotify_id': data.get('spotify_artist_id'),
            'itunes_id': data.get('itunes_artist_id'),
            'deezer_id': data.get('deezer_artist_id'),
        })
        if new_id:
            logger.info(f"Blocked artist from discovery: {artist_name}")
        return jsonify({"success": bool(new_id)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/artist-blacklist/<int:blacklist_id>', methods=['DELETE'])
@requires("music.discover")
def remove_discovery_artist_blacklist(blacklist_id):
    """Unblock an artist (this profile's blocklist)."""
    try:
        ok = get_database().remove_blocklist_entry(get_current_profile_id(), blacklist_id)
        return jsonify({"success": ok})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

# ── Your Artists (Liked Artists Pool) ──

@bp.route('/api/discover/your-artists', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS})
def get_your_artists():
    """Get liked artists for the Discover carousel (20 random matched on active source)."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()

        # Determine active source column — only show artists with THIS source's ID
        active_source = 'spotify'
        if _spotify_client() and _spotify_client().is_spotify_authenticated():
            active_source = 'spotify'
        else:
            fb = _get_metadata_fallback_source()
            if fb:
                active_source = fb
        active_col = {'spotify': 'spotify_artist_id', 'itunes': 'itunes_artist_id',
                      'deezer': 'deezer_artist_id', 'discogs': 'discogs_artist_id'}.get(active_source, 'spotify_artist_id')

        # Check if refresh needed (>24h stale or empty)
        last_fetch = database.get_liked_artists_last_fetch(profile_id)
        stale = True
        if last_fetch:
            from datetime import datetime, timedelta
            try:
                if isinstance(last_fetch, str):
                    last_dt = datetime.fromisoformat(last_fetch.replace('Z', '+00:00'))
                else:
                    last_dt = last_fetch
                stale = (datetime.now() - last_dt.replace(tzinfo=None)) > timedelta(hours=24)
            except Exception:
                stale = True

        if stale:
            _trigger_your_artists_refresh(profile_id)

        database.sync_liked_artists_watchlist_flags(profile_id)

        # Only return artists matched to the active source
        result = database.get_liked_artists(
            profile_id=profile_id, limit=20, random=True, matched_only=True,
            require_source_id=active_col
        )
        result['stale'] = stale
        result['success'] = True
        result['active_source'] = active_source
        return jsonify(result)
    except Exception as e:
        logger.error(f"Error getting your artists: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/your-artists/all', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS})
def get_your_artists_all():
    """Get all liked artists for the View All modal (paginated)."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 50))
        search = request.args.get('search', '').strip()
        source_filter = request.args.get('source', '').strip()
        sort = request.args.get('sort', 'name')

        # Same active source filtering as carousel
        active_source = 'spotify'
        if _spotify_client() and _spotify_client().is_spotify_authenticated():
            active_source = 'spotify'
        else:
            fb = _get_metadata_fallback_source()
            if fb:
                active_source = fb
        active_col = {'spotify': 'spotify_artist_id', 'itunes': 'itunes_artist_id',
                      'deezer': 'deezer_artist_id', 'discogs': 'discogs_artist_id'}.get(active_source, 'spotify_artist_id')

        database.sync_liked_artists_watchlist_flags(profile_id)
        result = database.get_liked_artists(
            profile_id=profile_id, matched_only=True,
            page=page, per_page=per_page,
            search=search, source_filter=source_filter or None,
            sort=sort, require_source_id=active_col
        )
        result['success'] = True
        result['active_source'] = active_source
        return jsonify(result)
    except Exception as e:
        logger.error(f"Error getting all your artists: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/your-artists/refresh', methods=['POST'])
@requires("music.discover")
def refresh_your_artists():
    """Force-trigger a fetch + match cycle for liked artists. ?clear=true wipes pool first."""
    try:
        profile_id = get_current_profile_id()
        if request.args.get('clear', '').lower() == 'true':
            database = get_database()
            cleared = database.clear_liked_artists(profile_id)
            logger.info(f"[Your Artists] Cleared {cleared} entries before refresh")
        _trigger_your_artists_refresh(profile_id)
        return jsonify({"success": True, "message": "Refresh started"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/your-artists/sources', methods=['GET'])
@requires("music.discover")
def get_your_artists_sources():
    """Return current source config + which services are connected."""
    try:
        enabled_raw = config_manager.get('discover.your_artists_sources', 'spotify,tidal,lastfm,deezer')
        enabled = [s.strip() for s in enabled_raw.split(',') if s.strip()]

        connected = []
        # Spotify
        if _spotify_client() and _spotify_client().is_spotify_authenticated():
            connected.append('spotify')
        # Tidal
        try:
            if _tidal_client() and hasattr(_tidal_client(), '_ensure_valid_token') and _tidal_client()._ensure_valid_token():
                connected.append('tidal')
        except Exception as e:
            logger.debug("tidal auth check failed: %s", e)
        # Last.fm
        if config_manager.get('lastfm.api_key', '') and config_manager.get('lastfm.session_key', ''):
            connected.append('lastfm')
        # Deezer — OAuth token OR ARL token both count as connected
        try:
            deezer_cl = _get_deezer_client()
            deezer_oauth = deezer_cl and hasattr(deezer_cl, 'is_user_authenticated') and deezer_cl.is_user_authenticated()
            deezer_arl = (hasattr(download_orchestrator, 'client') and download_orchestrator.client("deezer_dl")
                          and download_orchestrator.client("deezer_dl").is_authenticated())
            if deezer_oauth or deezer_arl:
                connected.append('deezer')
        except Exception as e:
            logger.debug("deezer auth check failed: %s", e)

        return jsonify({"success": True, "enabled": enabled, "connected": connected})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


_your_artists_refresh_lock = threading.Lock()
_your_artists_refreshing = False

def _trigger_your_artists_refresh(profile_id: int):
    """Start background fetch + match if not already running."""
    global _your_artists_refreshing
    if _your_artists_refreshing:
        return
    with _your_artists_refresh_lock:
        if _your_artists_refreshing:
            return
        _your_artists_refreshing = True

    def _run():
        global _your_artists_refreshing
        try:
            _fetch_and_match_liked_artists(profile_id)
        except Exception as e:
            logger.error(f"Your artists refresh failed: {e}")
            import traceback
            traceback.print_exc()
        finally:
            _your_artists_refreshing = False

    threading.Thread(target=_run, daemon=True, name="YourArtistsRefresh").start()


# an artist needs this many plays here before "your listening" counts it
YOUR_LISTENING_MIN_PLAYS = 3


def _your_top_artists_fallback(database, profile_id: int):
    """(artists, source_service) standing in for Last.fm's top artists: the
    profile's ListenBrainz stats (official server only, public, no token
    needed), else SoulSync's own listening history."""
    username = ''
    try:
        lb = database.get_profile_listenbrainz(profile_id) or {}
        token, base_url, username = lb.get('token'), lb.get('base_url') or '', lb.get('username') or ''
        if not token and profile_id == 1:
            token = config_manager.get('listenbrainz.token', '')
            base_url = config_manager.get('listenbrainz.base_url', '') or ''
            username = config_manager.get('listenbrainz.username', '') or ''
        if not token or base_url.strip():
            # no account, or a self-hosted / maloja server with no stats api
            username = ''
        elif not username.strip():
            from core.listenbrainz_client import ListenBrainzClient
            username = ListenBrainzClient(token=token, base_url='').get_authenticated_username() or ''
        username = username.strip()
    except Exception as e:
        logger.debug(f"[Your Artists] ListenBrainz account lookup failed: {e}")
        username = ''
    if username:
        from core import listenbrainz_public
        rows = listenbrainz_public.user_top_artists(username, limit=200)
        if rows:
            return [{'name': r['name']} for r in rows], 'listenbrainz'
    try:
        rows = database.get_top_artists(time_range='all', limit=200, profile_id=profile_id, taste=True) or []
    except Exception as e:
        logger.debug(f"[Your Artists] listening history read failed: {e}")
        rows = []
    return ([{'name': r['name']} for r in rows
             if r.get('name') and int(r.get('play_count') or 0) >= YOUR_LISTENING_MIN_PLAYS],
            'listening_history')


def _fetch_and_match_liked_artists(profile_id: int):
    """Background worker: fetch from services, deduplicate, match to active source."""
    database = get_database()
    fetched = 0

    enabled_raw = config_manager.get('discover.your_artists_sources', 'spotify,tidal,lastfm,deezer')
    enabled_sources = {s.strip() for s in enabled_raw.split(',') if s.strip()}

    # 1. Fetch from Spotify (followed artists)
    try:
        if 'spotify' not in enabled_sources:
            logger.warning("[Your Artists] Spotify skipped (disabled in sources config)")
        elif _spotify_client() and _spotify_client().is_spotify_authenticated():
            logger.info("[Your Artists] Fetching followed artists from Spotify...")
            artists = _spotify_client().get_followed_artists()
            for a in artists:
                database.upsert_liked_artist(
                    artist_name=a['name'], source_service='spotify',
                    source_id=a['spotify_id'], source_id_type='spotify',
                    image_url=a.get('image_url'), genres=a.get('genres'),
                    profile_id=profile_id
                )
            fetched += len(artists)
            logger.info(f"[Your Artists] Fetched {len(artists)} from Spotify")
    except Exception as e:
        logger.error(f"[Your Artists] Spotify fetch error: {e}")

    # 2. Fetch from Tidal (favorite artists)
    try:
        if 'tidal' not in enabled_sources:
            logger.warning("[Your Artists] Tidal skipped (disabled in sources config)")
        elif _tidal_client() and hasattr(_tidal_client(), 'get_favorite_artists'):
            tidal_auth = _tidal_client()._ensure_valid_token() if hasattr(_tidal_client(), '_ensure_valid_token') else False
            if tidal_auth:
                logger.info("[Your Artists] Fetching favorite artists from Tidal...")
                artists = _tidal_client().get_favorite_artists(limit=200)
                for a in artists:
                    database.upsert_liked_artist(
                        artist_name=a['name'], source_service='tidal',
                        image_url=a.get('image_url'), profile_id=profile_id
                    )
                fetched += len(artists)
                logger.info(f"[Your Artists] Fetched {len(artists)} from Tidal")
    except Exception as e:
        logger.error(f"[Your Artists] Tidal fetch error: {e}")

    # 3. Fetch from Last.fm (top artists)
    try:
        if 'lastfm' not in enabled_sources:
            logger.warning("[Your Artists] Last.fm skipped (disabled in sources config)")
        else:
            lastfm_key = config_manager.get('lastfm.api_key', '')
            lastfm_secret = config_manager.get('lastfm.api_secret', '')
            lastfm_session = config_manager.get('lastfm.session_key', '')
            logger.info(f"[Your Artists] Last.fm credentials: key={'yes' if lastfm_key else 'NO'}, secret={'yes' if lastfm_secret else 'NO'}, session={'yes' if lastfm_session else 'NO'}")
            lastfm_artists = []
            from core.lastfm_client import LastFMClient, lastfm_usable
            if lastfm_key and lastfm_secret and lastfm_session and lastfm_usable(lastfm_key):
                lfm = LastFMClient(api_key=lastfm_key, api_secret=lastfm_secret, session_key=lastfm_session)
                username = lfm.get_authenticated_username()
                logger.info(f"[Your Artists] Last.fm username resolved: {username or 'NONE'}")
                if username:
                    logger.info(f"[Your Artists] Fetching top artists from Last.fm ({username})...")
                    lastfm_artists = lfm.get_user_top_artists(username, period='overall', limit=200)
                    for a in lastfm_artists:
                        database.upsert_liked_artist(
                            artist_name=a['name'], source_service='lastfm',
                            image_url=a.get('image_url'), profile_id=profile_id
                        )
                    fetched += len(lastfm_artists)
                    logger.info(f"[Your Artists] Fetched {len(lastfm_artists)} from Last.fm")
            if not lastfm_artists:
                # last.fm not set up, its key refused (pro only from 1 december
                # 2026) or it had nothing: listenbrainz, else what you played here
                fallback, fallback_source = _your_top_artists_fallback(database, profile_id)
                for a in fallback:
                    database.upsert_liked_artist(
                        artist_name=a['name'], source_service=fallback_source, profile_id=profile_id
                    )
                fetched += len(fallback)
                if fallback:
                    logger.info(f"[Your Artists] Fetched {len(fallback)} top artists from {fallback_source}")
    except Exception as e:
        logger.error(f"[Your Artists] Last.fm fetch error: {e}")

    # 4. Fetch from Deezer (favorite artists — OAuth or ARL)
    try:
        if 'deezer' not in enabled_sources:
            logger.warning("[Your Artists] Deezer skipped (disabled in sources config)")
        else:
            deezer_cl = _get_deezer_client()
            artists = []
            if deezer_cl and hasattr(deezer_cl, 'is_user_authenticated') and deezer_cl.is_user_authenticated():
                logger.info("[Your Artists] Fetching favorite artists from Deezer (OAuth)...")
                artists = deezer_cl.get_user_favorite_artists(limit=200)
            elif (hasattr(download_orchestrator, 'client') and download_orchestrator.client("deezer_dl")
                  and download_orchestrator.client("deezer_dl").is_authenticated()):
                logger.info("[Your Artists] Fetching favorite artists from Deezer (ARL)...")
                artists = download_orchestrator.client("deezer_dl").get_user_favorite_artists(limit=200)
            for a in artists:
                database.upsert_liked_artist(
                    artist_name=a['name'], source_service='deezer',
                    source_id=a.get('deezer_id'), source_id_type='deezer',
                    image_url=a.get('image_url'), profile_id=profile_id
                )
            fetched += len(artists)
            if artists:
                logger.info(f"[Your Artists] Fetched {len(artists)} from Deezer")
    except Exception as e:
        logger.error(f"[Your Artists] Deezer fetch error: {e}")

    logger.info(f"[Your Artists] Total fetched: {fetched}")

    # 5. Match pending artists to active source
    _match_liked_artists_to_all_sources(database, profile_id)


from core.artists.liked_match import (
    _backfill_liked_artist_images,
    _match_liked_artists_to_all_sources,
)


# ── Your Albums (Liked Albums Pool) ──

@bp.route('/api/discover/your-albums', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'albums': WORKS})
def get_your_albums():
    """Get liked albums with library ownership status, paginated."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()

        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 48, type=int)
        search = request.args.get('search', '', type=str).strip()
        status_filter = request.args.get('status', 'all', type=str)
        source_filter = request.args.get('source', '', type=str).strip()
        sort = request.args.get('sort', 'artist_name', type=str)

        # Auto-trigger refresh if stale (>24h or empty)
        last_fetch = database.get_liked_albums_last_fetch(profile_id)
        stale = True
        if last_fetch:
            from datetime import datetime, timedelta
            try:
                if isinstance(last_fetch, str):
                    last_dt = datetime.fromisoformat(last_fetch.replace('Z', '+00:00'))
                else:
                    last_dt = last_fetch
                stale = (datetime.now() - last_dt.replace(tzinfo=None)) > timedelta(hours=24)
            except Exception:
                stale = True
        if stale:
            _trigger_your_albums_refresh(profile_id)

        # Fetch all (ownership check requires full set)
        all_result = database.get_liked_albums(
            profile_id=profile_id, page=1, per_page=100000,
            search=search, source_filter=source_filter or None, sort=sort
        )
        all_albums = all_result['albums']

        if not all_albums:
            return jsonify({
                "success": True, "albums": [], "total": 0,
                "page": page, "per_page": per_page, "stale": stale,
                "stats": {"total": 0, "owned": 0, "missing": 0}
            })

        # Ownership check — same strategy as Spotify library endpoint
        library_spotify_ids = database.get_library_spotify_album_ids(profile_id)
        library_album_names = database.get_library_album_names()

        owned_count = 0
        for album in all_albums:
            if album.get('spotify_album_id') and album['spotify_album_id'] in library_spotify_ids:
                album['in_library'] = True
            elif (album['artist_name'].lower(), album['album_name'].lower()) in library_album_names:
                album['in_library'] = True
            else:
                album['in_library'] = False
            if album['in_library']:
                owned_count += 1

        # Apply status filter
        if status_filter == 'missing':
            filtered = [a for a in all_albums if not a['in_library']]
        elif status_filter == 'owned':
            filtered = [a for a in all_albums if a['in_library']]
        else:
            filtered = all_albums

        filtered_total = len(filtered)
        offset = (page - 1) * per_page
        albums = filtered[offset:offset + per_page]

        stats = {
            'total': all_result['total'],
            'owned': owned_count,
            'missing': all_result['total'] - owned_count,
        }

        return jsonify({
            "success": True, "albums": albums,
            "total": filtered_total, "page": page, "per_page": per_page,
            "stale": stale, "stats": stats,
        })
    except Exception as e:
        logger.error(f"Error getting your albums: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/your-albums/refresh', methods=['POST'])
@requires("music.discover")
def refresh_your_albums():
    """Force-trigger a fetch cycle for liked albums. ?clear=true wipes pool first."""
    try:
        profile_id = get_current_profile_id()
        if request.args.get('clear', '').lower() == 'true':
            database = get_database()
            cleared = database.clear_liked_albums(profile_id)
            logger.info(f"[Your Albums] Cleared {cleared} entries before refresh")
        _trigger_your_albums_refresh(profile_id)
        return jsonify({"success": True, "message": "Refresh started"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/your-albums/sources', methods=['GET'])
@requires("music.access")
def get_your_albums_sources():
    """Return current source config + which services are connected (albums)."""
    try:
        enabled_raw = config_manager.get('discover.your_albums_sources', 'spotify,tidal,deezer')
        enabled = [s.strip() for s in enabled_raw.split(',') if s.strip()]

        connected = []
        if _spotify_client() and _spotify_client().is_spotify_authenticated():
            connected.append('spotify')
        try:
            if _tidal_client() and hasattr(_tidal_client(), '_ensure_valid_token') and _tidal_client()._ensure_valid_token():
                connected.append('tidal')
        except Exception as e:
            logger.debug("tidal auth check failed: %s", e)
        try:
            deezer_cl = _get_deezer_client()
            deezer_oauth = deezer_cl and hasattr(deezer_cl, 'is_user_authenticated') and deezer_cl.is_user_authenticated()
            deezer_arl = (hasattr(download_orchestrator, 'client') and download_orchestrator.client("deezer_dl")
                          and download_orchestrator.client("deezer_dl").is_authenticated())
            if deezer_oauth or deezer_arl:
                connected.append('deezer')
        except Exception as e:
            logger.debug("deezer auth check failed: %s", e)

        # Discogs: counts as "connected" when a personal access token is
        # configured. Username comes from /oauth/identity at fetch time;
        # not required up front.
        try:
            if config_manager.get('discogs.token', ''):
                connected.append('discogs')
        except Exception as e:
            logger.debug("discogs token check failed: %s", e)

        return jsonify({"success": True, "enabled": enabled, "connected": connected})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


_your_albums_refresh_lock = threading.Lock()
_your_albums_refreshing = False

def _trigger_your_albums_refresh(profile_id: int):
    """Start background album fetch if not already running."""
    global _your_albums_refreshing
    if _your_albums_refreshing:
        return
    with _your_albums_refresh_lock:
        if _your_albums_refreshing:
            return
        _your_albums_refreshing = True

    def _run():
        global _your_albums_refreshing
        try:
            _fetch_liked_albums(profile_id)
        except Exception as e:
            logger.error(f"Your albums refresh failed: {e}")
            import traceback
            traceback.print_exc()
        finally:
            _your_albums_refreshing = False

    threading.Thread(target=_run, daemon=True, name="YourAlbumsRefresh").start()


def _fetch_liked_albums(profile_id: int):
    """Background worker: fetch liked/saved albums from all connected services."""
    database = get_database()
    fetched = 0

    enabled_raw = config_manager.get('discover.your_albums_sources', 'spotify,tidal,deezer')
    enabled_sources = {s.strip() for s in enabled_raw.split(',') if s.strip()}

    # 1. Fetch from Spotify (saved albums)
    try:
        if 'spotify' not in enabled_sources:
            logger.warning("[Your Albums] Spotify skipped (disabled in sources config)")
        elif _spotify_client() and _spotify_client().is_spotify_authenticated():
            logger.info("[Your Albums] Fetching saved albums from Spotify...")
            albums = _spotify_client().get_saved_albums()
            for a in albums:
                database.upsert_liked_album(
                    album_name=a['album_name'], artist_name=a['artist_name'],
                    source_service='spotify',
                    source_id=a['spotify_album_id'], source_id_type='spotify',
                    image_url=a.get('image_url'), release_date=a.get('release_date'),
                    total_tracks=a.get('total_tracks', 0), profile_id=profile_id
                )
            fetched += len(albums)
            logger.info(f"[Your Albums] Fetched {len(albums)} from Spotify")
    except Exception as e:
        logger.error(f"[Your Albums] Spotify fetch error: {e}")

    # 2. Fetch from Tidal (favorite albums)
    try:
        if 'tidal' not in enabled_sources:
            logger.warning("[Your Albums] Tidal skipped (disabled in sources config)")
        elif _tidal_client() and hasattr(_tidal_client(), 'get_favorite_albums'):
            tidal_auth = _tidal_client()._ensure_valid_token() if hasattr(_tidal_client(), '_ensure_valid_token') else False
            if tidal_auth:
                logger.info("[Your Albums] Fetching favorite albums from Tidal...")
                albums = _tidal_client().get_favorite_albums(limit=500)
                for a in albums:
                    database.upsert_liked_album(
                        album_name=a['album_name'], artist_name=a['artist_name'],
                        source_service='tidal',
                        source_id=a.get('tidal_id'), source_id_type='tidal',
                        image_url=a.get('image_url'), release_date=a.get('release_date'),
                        total_tracks=a.get('total_tracks', 0), profile_id=profile_id
                    )
                fetched += len(albums)
                logger.info(f"[Your Albums] Fetched {len(albums)} from Tidal")
    except Exception as e:
        logger.error(f"[Your Albums] Tidal fetch error: {e}")

    # 3. Fetch from Deezer (favorite albums — OAuth or ARL)
    try:
        if 'deezer' not in enabled_sources:
            logger.warning("[Your Albums] Deezer skipped (disabled in sources config)")
        else:
            deezer_cl = _get_deezer_client()
            albums = []
            if deezer_cl and hasattr(deezer_cl, 'is_user_authenticated') and deezer_cl.is_user_authenticated():
                logger.info("[Your Albums] Fetching favorite albums from Deezer (OAuth)...")
                albums = deezer_cl.get_user_favorite_albums(limit=500)
            elif (hasattr(download_orchestrator, 'client') and download_orchestrator.client("deezer_dl")
                  and download_orchestrator.client("deezer_dl").is_authenticated()):
                logger.info("[Your Albums] Fetching favorite albums from Deezer (ARL)...")
                albums = download_orchestrator.client("deezer_dl").get_user_favorite_albums(limit=500)
            for a in albums:
                database.upsert_liked_album(
                    album_name=a['album_name'], artist_name=a['artist_name'],
                    source_service='deezer',
                    source_id=a.get('deezer_id'), source_id_type='deezer',
                    image_url=a.get('image_url'), release_date=a.get('release_date'),
                    total_tracks=a.get('total_tracks', 0), profile_id=profile_id
                )
            fetched += len(albums)
            if albums:
                logger.info(f"[Your Albums] Fetched {len(albums)} from Deezer")
    except Exception as e:
        logger.error(f"[Your Albums] Deezer fetch error: {e}")

    # 4. Fetch from Discogs (user's collection) — uses personal access
    # token from `discogs.token` config. Username resolved via the
    # `/oauth/identity` endpoint at fetch time. Discogs is physical-
    # media-first so many releases won't have streaming equivalents,
    # but the click-context dispatch in the frontend opens the Discogs
    # release detail and the user can manually trigger a download
    # search if a digital match exists.
    try:
        if 'discogs' not in enabled_sources:
            logger.warning("[Your Albums] Discogs skipped (disabled in sources config)")
        elif not config_manager.get('discogs.token', ''):
            logger.info("[Your Albums] Discogs skipped (no token configured)")
        else:
            from core.discogs_client import DiscogsClient
            discogs_cl = DiscogsClient()
            if discogs_cl.is_authenticated():
                logger.info("[Your Albums] Fetching collection from Discogs...")
                releases = discogs_cl.get_user_collection()
                from core.discogs_client import _tag_discogs_album_id
                for r in releases:
                    database.upsert_liked_album(
                        album_name=r['album_name'], artist_name=r['artist_name'],
                        source_service='discogs',
                        # Collection items are always releases — store the ID tagged
                        # ('r<id>') to match search/discography (#848), so every stored
                        # Discogs album ID is uniform and re-fetches route correctly.
                        source_id=_tag_discogs_album_id(r['release_id'], 'release'), source_id_type='discogs',
                        image_url=r.get('image_url'), release_date=r.get('release_date', ''),
                        total_tracks=r.get('total_tracks', 0), profile_id=profile_id
                    )
                fetched += len(releases)
                if releases:
                    logger.info(f"[Your Albums] Fetched {len(releases)} from Discogs")
    except Exception as e:
        logger.error(f"[Your Albums] Discogs fetch error: {e}")

    logger.info(f"[Your Albums] Total fetched: {fetched}")


@bp.route('/api/discover/your-artists/info/<artist_id>', methods=['GET'])
@requires("music.discover")
def get_your_artist_info(artist_id):
    """Get artist info for the Your Artists info modal. Checks library, cache, then API."""
    try:
        artist_name = request.args.get('name', '')
        result = {'name': artist_name, 'success': True}

        # 1. Try library DB (has enrichment data)
        try:
            database = get_database()
            conn = database._get_connection()
            cursor = conn.cursor()
            # by the provider ids the card carries, never the catalogue row
            # id: a Deezer id like 13 is not lib2 artist 13 (a stranger). the
            # canonical row wins, and a name the card sent has to agree
            from core.library2.importer import normalize_name
            from core.library2.provider_ids import indexed_provider_id_sql
            row = None
            for source in ("spotify", "itunes", "deezer", "discogs"):
                expression = indexed_provider_id_sql(source)
                if not expression:
                    continue
                cursor.execute(
                    f"SELECT * FROM lib2_artists WHERE {expression} = ? "
                    "ORDER BY (canonical_artist_id IS NOT NULL), id LIMIT 1", (str(artist_id),))
                found = cursor.fetchone()
                if found and (not artist_name
                              or normalize_name(found["name"] or "") == normalize_name(artist_name)):
                    row = found
                    break
            if row:
                r = dict(row)
                from core.library2.provider_ids import parse_external_ids
                ids = parse_external_ids(r.get('external_ids'))
                try:
                    lastfm = (json.loads(r.get('enrichment') or '{}').get('lastfm') or {})
                except (TypeError, ValueError):
                    lastfm = {}
                result.update({
                    'name': r.get('name', artist_name),
                    'genres': json.loads(r['genres']) if r.get('genres') else [],
                    'summary': r.get('summary', ''),
                    'image_url': r.get('image_url', ''),
                    'spotify_artist_id': r.get('spotify_id'),
                    'musicbrainz_id': r.get('musicbrainz_id'),
                    'deezer_id': ids.get('deezer'),
                    'itunes_artist_id': ids.get('itunes'),
                    'discogs_id': ids.get('discogs'),
                    'lastfm_url': ids.get('lastfm') or lastfm.get('url'),
                    'tidal_id': ids.get('tidal'),
                    'lastfm_listeners': lastfm.get('listeners', 0),
                    'lastfm_playcount': lastfm.get('playcount', 0),
                })
                return jsonify(result)
        except Exception as e:
            logger.debug("library artist lookup failed: %s", e)

        # 2. Try metadata cache
        try:
            conn = database._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT raw_json, image_url FROM metadata_cache_entities
                WHERE entity_type = 'artist' AND entity_id = ? LIMIT 1
            """, (artist_id,))
            row = cursor.fetchone()
            if row and row['raw_json']:
                cached = json.loads(row['raw_json'])
                result.update({
                    'name': cached.get('name', artist_name),
                    'genres': cached.get('genres', []),
                    'image_url': row['image_url'] or cached.get('image_url', ''),
                    'popularity': cached.get('popularity', 0),
                    'followers': cached.get('followers', {}).get('total', 0) if isinstance(cached.get('followers'), dict) else cached.get('followers', 0),
                })
                return jsonify(result)
        except Exception as e:
            logger.debug("metadata cache lookup failed: %s", e)

        # 3. Try Spotify API directly (genres, image, followers)
        try:
            if _spotify_client() and _spotify_client().is_spotify_authenticated() and not artist_id.isdigit():
                from core.api_call_tracker import api_call_tracker
                api_call_tracker.record_call('spotify', endpoint='artist')
                artist_data = _spotify_client().sp.artist(artist_id)
                if artist_data:
                    result.update({
                        'name': artist_data.get('name', artist_name),
                        'genres': artist_data.get('genres', []),
                        'image_url': artist_data['images'][0]['url'] if artist_data.get('images') else '',
                        'spotify_artist_id': artist_data.get('id'),
                        'popularity': artist_data.get('popularity', 0),
                        'followers': artist_data.get('followers', {}).get('total', 0),
                    })
        except Exception as e:
            logger.debug(f"Spotify artist lookup failed for {artist_id}: {e}")

        # 4. Last.fm: bio, listeners, playcount (skip if name is too short/generic)
        try:
            _lfm_name = result.get('name') or artist_name
            if _lfm_name and len(_lfm_name) > 1 and _lastfm_worker() and _lastfm_worker().client:
                lfm_info = _lastfm_worker().client.get_artist_info(_lfm_name)
                if lfm_info:
                    bio = lfm_info.get('bio', {})
                    if isinstance(bio, dict):
                        summary = bio.get('summary', '')
                    else:
                        summary = str(bio) if bio else ''
                    if summary and not result.get('summary'):
                        result['summary'] = summary
                    stats = lfm_info.get('stats', {})
                    if stats:
                        result['lastfm_listeners'] = int(stats.get('listeners', 0))
                        result['lastfm_playcount'] = int(stats.get('playcount', 0))
                    if not result.get('genres'):
                        tags = lfm_info.get('tags', {}).get('tag', [])
                        if tags:
                            result['genres'] = [t.get('name', '') for t in tags[:5] if isinstance(t, dict)]
                    lfm_url = lfm_info.get('url')
                    if lfm_url:
                        result['lastfm_url'] = lfm_url
        except Exception as e:
            logger.debug(f"Last.fm artist info failed for {artist_name}: {e}")

        # 5. Return combined info
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/image-proxy', methods=['GET'])
@signed_in
@device_playback
def image_proxy():
    """Proxy external images to avoid CORS issues for canvas rendering.

    Kept for backwards compatibility; new normalized artwork URLs use
    /api/image-cache/<key>, but older browser sessions may still hold this
    query-string form.

    The requested URL is normalized first (core.metadata.artwork): raw
    media-server artwork URLs — Plex/Jellyfin/Navidrome localhost or relative
    paths as stored in thumb_url — need server-side auth tokens the browser
    must never see before they can be fetched. Normalizing here fixes those
    URLs for every caller (web UI dashboard rails, the Companion extension)
    instead of only the endpoints that normalize at serialization time.
    Ordinary remote URLs pass through unchanged in meaning.
    """
    url = request.args.get('url', '')
    if not url or not url.startswith('http'):
        return '', 400

    try:
        from urllib.parse import parse_qs, urlparse

        from core.image_cache import get_image_cache
        from core.metadata.artwork import is_image_proxy_url

        cache = get_image_cache()
        # Mint media-server auth tokens / canonicalize before fetching.
        target = fix_artist_image_url(url) or url
        if target.startswith('/api/image-cache/'):
            # Normalized to a registered cache entry: serve it directly.
            key = target.split('?', 1)[0].rsplit('/', 1)[-1]
            if request.args.get('v') == 'rail':
                cached = cache.get_variant_of(key, 'rail')
            else:
                cached = cache.get(key)
        else:
            if is_image_proxy_url(target):
                # The normalizer had no token config and bounced an internal
                # host back into the proxy form: unwrap one layer and fetch
                # the inner URL instead of requesting ourselves.
                inner = parse_qs(urlparse(target).query).get('url', [''])[0]
                if inner.startswith('http'):
                    target = inner
            cached = cache.get_url(target)
            if request.args.get('v') == 'rail':
                cached = cache.get_variant_of(cached.key, 'rail')
        response = send_file(cached.path, mimetype=cached.mime_type, conditional=True)
        max_age = int(config_manager.get("image_cache.ttl_seconds", 2592000))
        response.headers['Cache-Control'] = f'private, max-age={max_age}'
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['X-SoulSync-Image-Cache'] = cached.status
        return response
    except Exception as exc:
        logger.debug("image proxy failed: %s", exc)
        return '', 502


@bp.route('/api/image-cache/status', methods=['GET'])
@admin_only
def image_cache_status():
    """What the artwork cache is holding, for Settings -> Advanced."""
    try:
        from core.image_cache import get_image_cache, thumbnails_enabled

        stats = get_image_cache().stats()
        stats['enabled'] = config_manager.get('image_cache.enabled', True) is not False
        stats['thumbnails'] = thumbnails_enabled()
        return jsonify({'success': True, **stats})
    except Exception as e:
        logger.error("image cache status failed: %s", e, exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/image-cache/clear', methods=['POST'])
@admin_only
def image_cache_clear():
    """Empty the artwork cache. Everything in it is re-fetchable, so this is
    only ever a temporary cost — nothing user-created lives here."""
    try:
        from core.image_cache import get_image_cache

        return jsonify({'success': True, **get_image_cache().clear()})
    except Exception as e:
        logger.error("image cache clear failed: %s", e, exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/image-cache/prune', methods=['POST'])
@admin_only
def image_cache_prune():
    """Apply the TTL and size cap now, rather than waiting for the next store."""
    try:
        from core.image_cache import get_image_cache

        return jsonify({'success': True, **get_image_cache().prune()})
    except Exception as e:
        logger.error("image cache prune failed: %s", e, exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/image-cache/<cache_key>', methods=['GET'])
@signed_in
@device_playback
def serve_cached_image(cache_key):
    """Serve a registered image URL from SoulSync's disk cache."""
    if not re.fullmatch(r'[a-f0-9]{64}', cache_key or ''):
        return '', 404

    try:
        from core.image_cache import get_image_cache, thumbnails_enabled

        # ?v=grid|card|hero asks for a resized copy. The BROWSER picks the size,
        # so a page adopts thumbnails by adding one query param — no need to
        # rewrite every URL-producing call site, and a page that asks for
        # nothing keeps getting the original.
        variant = (request.args.get('v') or '').strip()
        cache = get_image_cache()
        # Compact dashboard artwork is always bounded; other variants retain
        # the existing opt-in setting for library/detail pages.
        if variant == 'rail' or (variant and thumbnails_enabled()):
            cached = cache.get_variant_of(cache_key, variant)
        else:
            cached = cache.get(cache_key)
        response = send_file(cached.path, mimetype=cached.mime_type, conditional=True)
        max_age = int(config_manager.get("image_cache.ttl_seconds", 2592000))
        response.headers['Cache-Control'] = f'private, max-age={max_age}'
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['X-SoulSync-Image-Cache'] = cached.status
        return response
    except Exception as exc:
        # An empty 404 made every distinct failure look identical from the
        # browser — "key not found", "upstream refused", "host unreachable" and
        # "not an image" were indistinguishable, so a production report could
        # only say "218 images 404" without saying why. The reason travels in a
        # header (secrets redacted) rather than a body so nothing about the
        # response contract changes for the <img> that requested it.
        from core.metadata.artwork import _redact_url_secrets
        reason = ' '.join(_redact_url_secrets(str(exc)).split())[:200] \
            or exc.__class__.__name__
        logger.debug("cached image serve failed for %s: %s", cache_key, reason)
        try:
            # send the browser to the original instead of a 404 (#1763), but
            # never hand it a URL that carries a server token
            from core.image_cache import get_image_cache
            orig_url = get_image_cache().get_original_url(cache_key)
            if orig_url and _redact_url_secrets(orig_url) == orig_url:
                return redirect(orig_url, code=302)
        except Exception as redirect_exc:
            logger.debug("original URL redirect lookup failed for %s: %s", cache_key, redirect_exc)
        response = Response('', status=404)
        response.headers['X-SoulSync-Image-Error'] = reason
        response.headers['Cache-Control'] = 'no-store'
        return response


from core.artists.map import (
    _artmap_cache_invalidate,
    _artmap_cache_get,
    _artmap_cache_set,
    get_artist_map_data as _artists_map_get_artist_map_data,
    get_artist_map_genre_list as _artists_map_get_artist_map_genre_list,
    get_artist_map_genres as _artists_map_get_artist_map_genres,
    get_artist_map_explore as _artists_map_get_artist_map_explore,
)


@bp.route('/api/discover/artist-map', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'nodes': GRAPH})
def get_artist_map_data():
    return _artists_map_get_artist_map_data()


@bp.route('/api/discover/artist-map/genre-list', methods=['GET'])
@requires("music.discover")
def get_artist_map_genre_list():
    return _artists_map_get_artist_map_genre_list()


@bp.route('/api/discover/artist-map/genres', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'nodes': GRAPH})
def get_artist_map_genres():
    return _artists_map_get_artist_map_genres()


@bp.route('/api/discover/artist-map/explore', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'nodes': GRAPH})
def get_artist_map_explore():
    return _artists_map_get_artist_map_explore()


@bp.route('/api/discover/artist-map/perf', methods=['POST'])
@requires("music.discover")
def log_artist_map_perf():
    """Debug sink: the artist-map frontend POSTs its render timings here (toggled
    with 'd' on the map) so they land in app.log — the on-canvas overlay text
    can't be copied. Used to find the real drag/zoom bottleneck."""
    try:
        data = request.get_json(silent=True) or {}
        logger.info("[ARTMAP-PERF] %s", json.dumps(data, ensure_ascii=False))
    except Exception as e:
        logger.debug("artist-map perf log failed: %s", e)
    return ('', 204)


@bp.route('/api/discover/build-playlist/search-artists', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS})
def search_artists_for_playlist():
    """Search for artists to use as seeds for custom playlist building"""
    try:
        query = request.args.get('query', '').strip()
        if not query:
            return jsonify({"success": False, "error": "Query required"}), 400

        artists = []
        if _is_hydrabase_active():
            artist_objs = _hydrabase_client().search_artists(query, limit=10)
            for artist in artist_objs:
                artists.append({
                    'id': artist.id,
                    'name': artist.name,
                    'image_url': artist.image_url
                })
        else:
            if _hydrabase_worker() and _dev_mode_enabled():
                _hydrabase_worker().enqueue(query, 'artists')

            # Try Spotify first, fall back to iTunes
            if _spotify_client().sp and not _spotify_rate_limited():
                try:
                    artist_results = _spotify_client().search_artists(query, limit=10)
                    for artist in artist_results:
                        artists.append({
                            'id': artist.id,
                            'name': artist.name,
                            'image_url': artist.image_url
                        })
                except Exception as e:
                    logger.warning(f"Spotify artist search failed, falling back to iTunes: {e}")

            if not artists:
                fallback = _get_metadata_fallback_client()
                artist_objs = fallback.search_artists(query, limit=10)
                for artist in artist_objs:
                    # Fallback artist search may not return images — grab from album art
                    image = artist.image_url
                    if not image:
                        image = fallback._get_artist_image_from_albums(artist.id)
                    artists.append({
                        'id': artist.id,
                        'name': artist.name,
                        'image_url': image
                    })

            if artists:
                # Re-rank: boost exact name matches to the top
                query_lower = query.lower().strip()
                artists.sort(key=lambda a: (0 if a['name'].lower().strip() == query_lower else 1))

        return jsonify({
            "success": True,
            "artists": artists
        })

    except Exception as e:
        logger.error(f"Error searching for artists: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/build-playlist/generate', methods=['POST'])
@requires("music.discover")
@_hide_blocked({'playlist.tracks': WORKS})
def generate_custom_playlist():
    """Generate custom playlist from seed artists"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        data = request.get_json()
        seed_artist_ids = data.get('seed_artist_ids', [])

        if not seed_artist_ids or len(seed_artist_ids) < 1 or len(seed_artist_ids) > 5:
            return jsonify({
                "success": False,
                "error": "Please provide between 1 and 5 seed artists"
            }), 400

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        playlist_size = int(data.get('playlist_size', 50))
        result = service.build_custom_playlist(seed_artist_ids, playlist_size=playlist_size)

        if result.get('error') and not result.get('tracks'):
            return jsonify({"success": False, "error": result['error']}), 400

        return jsonify({
            "success": True,
            "playlist": result
        })

    except Exception as e:
        logger.error(f"Error generating custom playlist: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/decades/available', methods=['GET'])
@requires("music.discover")
@_discover_shelf_cache()
def get_available_decades():
    """Get list of decades that have content in discovery pool"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        service = get_personalized_playlists_service(get_database(), _spotify_client())
        return jsonify({"success": True, "decades": service.decade_cards()})

    except Exception as e:
        logger.error(f"Error getting available decades: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/decade/<int:decade>', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_discover_decade_playlist(decade):
    """Get tracks from a specific decade for discovery page"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        tracks = service.get_decade_playlist(decade, limit=50)

        if not tracks:
            return jsonify({
                "success": True,
                "tracks": [],
                "decade": decade,
                "message": f"No tracks found for the {decade}s"
            }), 200

        # Convert to Spotify format for modal compatibility
        spotify_tracks = []
        for track in tracks:
            spotify_tracks.append({
                'id': track.get('track_id'),
                'name': track.get('track_name', track.get('name')),
                'artists': [track.get('artist_name', 'Unknown')],
                'album': {
                    'name': track.get('album_name', 'Unknown'),
                    'images': [{'url': track.get('album_cover_url')}] if track.get('album_cover_url') else []
                },
                'duration_ms': track.get('duration_ms', 0)
            })

        return jsonify({
            "success": True,
            "tracks": spotify_tracks,
            "decade": decade
        })

    except Exception as e:
        logger.error(f"Error getting decade playlist: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/genres/available', methods=['GET'])
@requires("music.discover")
def get_available_genres():
    """Get list of genres that have content in discovery pool"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        genres = service.get_available_genres()

        return jsonify({
            "success": True,
            "genres": genres
        })

    except Exception as e:
        logger.error(f"Error getting available genres: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/discover/genre/<path:genre_name>', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'tracks': WORKS})
def get_discover_genre_playlist(genre_name):
    """Get tracks from a specific genre for discovery page"""
    try:
        from core.personalized_playlists import get_personalized_playlists_service

        database = get_database()
        service = get_personalized_playlists_service(database, _spotify_client())

        tracks = service.get_genre_playlist(genre_name, limit=50)

        if not tracks:
            return jsonify({
                "success": True,
                "tracks": [],
                "genre": genre_name,
                "message": f"No tracks found for {genre_name}"
            }), 200

        # Convert to Spotify format for modal compatibility
        spotify_tracks = []
        for track in tracks:
            spotify_tracks.append({
                'id': track.get('track_id'),
                'name': track.get('track_name', track.get('name')),
                'artists': [track.get('artist_name', 'Unknown')],
                'album': {
                    'name': track.get('album_name', 'Unknown'),
                    'images': [{'url': track.get('album_cover_url')}] if track.get('album_cover_url') else []
                },
                'duration_ms': track.get('duration_ms', 0)
            })

        return jsonify({
            "success": True,
            "tracks": spotify_tracks,
            "genre": genre_name
        })

    except Exception as e:
        logger.error(f"Error getting genre playlist: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


# ── a filled discover for new profiles (core/discovery/cold_start.py) ────────

# where the spotify history import lives: the stats page opens its dialog on
# ?import=spotify. the banner offers it only while that import's route exists.
SPOTIFY_IMPORT_HREF = '/stats?import=spotify'
SPOTIFY_IMPORT_ROUTE = '/api/listening-import/spotify'


def _spotify_import_offer():
    """{available, href}: is a spotify history import route registered."""
    try:
        from flask import current_app
        for rule in current_app.url_map.iter_rules():
            text = str(rule.rule).lower()
            if text == SPOTIFY_IMPORT_ROUTE:
                return {'available': True, 'href': SPOTIFY_IMPORT_HREF}
    except Exception as e:  # noqa: BLE001
        logger.debug("spotify import route check failed: %s", e)
    return {'available': False, 'href': None}


def _beatport_cached_home():
    """beatport's homepage lists when they are already cached, else None."""
    try:
        from api.beatport import get_cached_beatport_data
        return [get_cached_beatport_data('homepage', key)
                for key in ('top_10_lists', 'hero_tracks')]
    except Exception as e:  # noqa: BLE001
        logger.debug("beatport cache unreadable: %s", e)
        return None


def _starter_cards(database, limit=24):
    from core.discovery import cold_start
    return cold_start.starter_shelf(database, _get_deezer_client(), limit=limit,
                                    beatport_cache=_beatport_cached_home())


def _starter_invalidate(profile_id):
    """the shelves and hero picked artists feed, for this profile."""
    invalidate_discover_shelf_cache()
    try:
        from core.discovery.hero import _HERO_CACHE
        for key in [k for k in list(_HERO_CACHE) if k and k[0] == profile_id]:
            _HERO_CACHE.pop(key, None)
    except Exception as e:  # noqa: BLE001
        logger.debug("hero cache drop failed: %s", e)


def _starter_fetch_similar(pick):
    """similar artists for one picked artist, the way the watchlist scan gets
    them (music-map, matched to every metadata source). deezer's related
    artists stand in when that finds nothing."""
    from core.discovery import cold_start
    rows = []
    try:
        from core.watchlist_scanner import WatchlistScanner
        scanner = WatchlistScanner(_spotify_client(), get_database())
        found = scanner._fetch_similar_artists_from_musicmap(
            pick['name'], limit=cold_start.SIMILAR_PER_PICK) or []
        rows = [dict(similar_artist_name=s['name'],
                     similar_artist_spotify_id=s.get('spotify_id'),
                     similar_artist_itunes_id=s.get('itunes_id'),
                     similar_artist_deezer_id=s.get('deezer_id'),
                     similar_artist_musicbrainz_id=s.get('musicbrainz_id'),
                     similarity_rank=rank, image_url=s.get('image_url'),
                     genres=s.get('genres'), popularity=s.get('popularity', 0))
                for rank, s in enumerate(found, 1) if s.get('name')]
    except Exception as e:  # noqa: BLE001
        logger.debug("music-map similar artists for %s failed: %s", pick.get('name'), e)
    if not rows:
        rows = cold_start.related_artists(_get_deezer_client(), pick.get('deezer_id'))
    return rows


@bp.route('/api/discover/starter', methods=['GET'])
@requires("music.discover")
def get_discover_starter():
    """is this profile new to discover: its seed count, the banner, the
    accounts it could connect and the picked artists' build progress."""
    try:
        from core.discovery import cold_start
        pid = get_current_profile_id()
        data = cold_start.status(get_database(), pid, config_manager.get,
                                 spotify_import=_spotify_import_offer())
        return jsonify({"success": True, **data})
    except Exception as e:
        logger.error(f"Error reading discover starter state: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/discover/starter/dismiss', methods=['POST'])
@requires("music.discover")
def dismiss_discover_starter():
    from core.discovery import cold_start
    cold_start.dismiss(get_database(), get_current_profile_id())
    return jsonify({"success": True})


@bp.route('/api/discover/starter/artists', methods=['GET'])
@requires("music.discover")
@_hide_blocked({'artists': ARTISTS})
def get_discover_starter_artists():
    """popular artists for the picker: one genre's chart, or a search."""
    from core.discovery import cold_start
    client = _get_deezer_client()
    query = (request.args.get('q') or '').strip()
    try:
        genre = int(request.args.get('genre', 0))
    except (TypeError, ValueError):
        genre = 0
    if query:
        artists = cold_start.search_artists(client, query, limit=18)
    else:
        artists = cold_start.picker_artists(client, genre, limit=30)
    genres = [{'id': gid, 'name': name} for gid, name in cold_start.PICKER_GENRES]
    return jsonify({"success": True, "artists": artists, "genres": genres,
                    "genre": genre, "query": query})


@bp.route('/api/discover/starter/picks', methods=['POST'])
@requires("music.discover")
def save_discover_starter_picks():
    """keep the picked artists as this profile's seeds and build its first
    recommendations from them now, in the background."""
    from core.discovery import cold_start
    body = request.get_json(silent=True) or {}
    incoming = [p for p in (cold_start.clean_pick(a) for a in (body.get('artists') or [])) if p]
    if not incoming:
        return jsonify({"success": False, "error": "Pick at least one artist"}), 400
    database = get_database()
    pid = get_current_profile_id()
    picks = cold_start.save_picks(database, pid, incoming)
    new_keys = {p['deezer_id'] or p['name'] for p in incoming}
    to_build = [p for p in picks if (p['deezer_id'] or p['name']) in new_keys]
    _starter_invalidate(pid)
    build = cold_start.start_build(database, pid, to_build, _starter_fetch_similar,
                                   on_progress=lambda: _starter_invalidate(pid))
    return jsonify({"success": True, "picked": picks, "build": build,
                    "seeds": len(cold_start.taste_seed_names(database, pid)),
                    "threshold": cold_start.SEED_THRESHOLD})
