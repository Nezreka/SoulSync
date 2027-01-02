"""Mirrored playlist endpoints - lifted from web_server.py.

the mirrored playlist CRUD, preferences, pipeline run/status, server
link, discovery prepare/clear/retry and discovery-states routes, plus
the three helpers only they (and one wiring site) use: the visibility
check, the ownership lookup, and the sync-fingerprint invalidator.
bodies byte-identical; only the decorator changed and spotify_client /
matching_engine / the automation deps became getters.
"""

import json
import os
import threading
import time

from flask import Blueprint, g, jsonify, request, send_file

from api.source_playlists import (
    _get_discovery_cache_key,
    _run_youtube_discovery_worker,
    youtube_discovery_executor,
    youtube_playlist_states,
)
from core.api_validation import parse_strict_bool, parse_strict_int
from core.connect.device_access import device_playback
from core.playlists import user_playlists as _up
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger
from core.permissions import public, requires

logger = get_logger("web_server")

# the list's per-playlist status counts: ~0.6s on a 10k-track mirror set with
# nothing else running, and the dashboard band, the sync page and the cards
# each ask, often at the same moment. concurrent asks share one computation
# and the answer is reused this long; a count a few seconds old on a card is
# fine, four of them stacked behind a sync's writes was not
# (the test suite sets it to 0: a test writes then reads straight away)
STATUS_COUNTS_TTL = float(os.environ.get('SOULSYNC_STATUS_COUNTS_TTL', '5'))
_status_counts_lock = threading.Lock()
_status_counts_cache: dict = {}   # key -> (computed_at, counts)
_status_counts_inflight: dict = {}  # key -> threading.Event


def _status_counts(database, profile_id):
    key = (str(getattr(database, 'database_path', id(database))), profile_id)
    while True:
        with _status_counts_lock:
            hit = _status_counts_cache.get(key)
            if hit and time.monotonic() - hit[0] < STATUS_COUNTS_TTL:
                return hit[1]
            waiting = _status_counts_inflight.get(key)
            if waiting is None:
                done = threading.Event()
                _status_counts_inflight[key] = done
                break
        # someone else is computing it; their answer is ours
        if not waiting.wait(60):
            break
        with _status_counts_lock:
            hit = _status_counts_cache.get(key)
            if hit:
                return hit[1]
    try:
        counts = database.get_all_mirrored_playlist_status_counts(profile_id=profile_id)
        with _status_counts_lock:
            _status_counts_cache[key] = (time.monotonic(), counts)
        return counts
    finally:
        with _status_counts_lock:
            event = _status_counts_inflight.pop(key, None)
        if event is not None:
            event.set()

# injected by configure()
get_database = None
config_manager = None
playlist_pipeline_progress_lock = None
playlist_pipeline_progress_states = None
_get_active_discovery_source = None
_load_sync_status_file = None
_save_sync_status_file = None
_spotify_client = None
_matching_engine = None
_get_automation_deps = None
_repair_worker = None
_media_server_engine = None


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"mirrored_playlists.configure: unknown dep {name!r}")
        g[name] = value


def _cover_base_dir():
    # uploaded user-playlist covers; deleted with the playlist so orphaned
    # webp files don't accumulate in storage.
    base = getattr(config_manager, "base_dir", None) if config_manager else None
    return str(base) if base else None


bp = Blueprint('mirrored_playlists', __name__)


def create_blueprint():
    return bp

def mirrored_playlist_visible(playlist) -> bool:
    """Owner-or-admin gate for by-id mirrored-playlist routes (IDOR fix).

    Every /api/mirrored-playlists/<id>/* route used to act on any playlist id
    regardless of who owned it — profile 2 could read, rename, re-point,
    pipeline-run, or DELETE profile 3's playlists by iterating ids. The list
    endpoint was always profile-scoped; the by-id ones now match it. Callers
    answer 404 (not 403) on failure so foreign ids aren't probeable.

    Background/system callers (no request context) resolve to profile 1 via
    get_current_profile_id() and pass the admin check — automation pipelines
    keep working exactly as before."""
    if not playlist:
        return False
    try:
        if bool(getattr(g, "is_admin", True)):
            return True
    except RuntimeError:
        return True   # no request context = system caller
    try:
        return int(playlist.get('profile_id') or 1) == int(get_current_profile_id())
    except (TypeError, ValueError):
        return False


def _invalidate_mirror_sync_fingerprint(playlist_id):
    """Drop the smart-skip fingerprint for a mirror so the next sync really runs.

    Auto-Sync short-circuits when the track list is byte-identical to the last
    run. That is right for a provider refresh but wrong for an authoritative
    Quality Profile change, which must re-stamp the existing Wishlist rows even
    though not a single track id moved (P1-03). Clearing the stored hashes is
    the smallest change that makes the very next scheduled run authoritative,
    and it degrades safely: a lost preference write only costs one extra sync.
    """
    from core.sync.sync_fingerprint import clear_fingerprint
    key = f"auto_mirror_{int(playlist_id)}"
    try:
        sync_statuses = _load_sync_status_file()
        if clear_fingerprint(sync_statuses, key):
            _save_sync_status_file(sync_statuses)
    except Exception as e:
        logger.debug("Could not invalidate sync fingerprint for %s: %s", key, e)


@bp.route('/api/mirrored-playlists/overview', methods=['GET'])
@requires("music.access")
def mirrored_playlists_overview_endpoint():
    """Centralized playlist synchronization overview (#2273) with schedule status,
    pause state (#2272), destination, and latest execution summary (#2271)."""
    try:
        database = get_database()
        profile_id = _mirror_scope_profile_id()
        playlists = database.get_mirrored_playlists(profile_id=profile_id) or []

        # Index scheduled playlist automations by mirrored_playlist_id
        auto_by_pl: dict = {}
        try:
            conn = database._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, name, enabled, trigger_type, trigger_config, action_config,
                       last_run_at, next_run_at
                FROM automations
                WHERE action_type IN ('sync_playlist', 'playlist_pipeline')
                """
            )
            for row in cur.fetchall():
                try:
                    ac = json.loads(row['action_config']) if isinstance(row['action_config'], str) else (row['action_config'] or {})
                except Exception:
                    ac = {}
                pid = ac.get('mirrored_playlist_id') or ac.get('playlist_id')
                if pid is not None:
                    try:
                        auto_by_pl[int(pid)] = dict(row)
                    except (TypeError, ValueError):
                        pass
        except Exception as e:
            logger.debug("couldn't read the playlist automations: %s", e)

        items = []
        active_server = config_manager.get('active_media_server', 'plex') or 'plex'
        default_mode = config_manager.get('playlist_sync.mode', 'append') or 'append'
        for p in playlists:
            pid = int(p['id'])
            auto = auto_by_pl.get(pid)
            if auto is None:
                status = 'unscheduled'
            elif auto.get('enabled'):
                status = 'enabled'
            else:
                status = 'paused'

            # Latest sync history execution for this playlist
            latest = None
            try:
                for key in (f"auto_mirror_{pid}", str(p.get('source_playlist_id') or ''), str(pid)):
                    if not key:
                        continue
                    h = database.get_latest_sync_history_by_playlist(key, profile_id=profile_id)
                    if h:
                        latest = {
                            'id': h.get('id'),
                            'started_at': h.get('started_at'),
                            'completed_at': h.get('completed_at'),
                            'total_tracks': h.get('total_tracks') or 0,
                            'tracks_found': h.get('tracks_found') or 0,
                            'tracks_downloaded': h.get('tracks_downloaded') or 0,
                            'tracks_failed': h.get('tracks_failed') or 0,
                            'trigger': h.get('source_page') or 'manual',
                        }
                        break
            except Exception:
                latest = None

            items.append({
                'id': pid,
                'name': p.get('custom_name') or p.get('name') or 'Untitled Playlist',
                'source': p.get('source') or 'unknown',
                'destination': p.get('server_playlist_name') or active_server,
                'destination_server': active_server,
                'sync_mode': p.get('sync_mode') or default_mode,
                'track_count': p.get('track_count') or 0,
                'status': status,
                'automation_id': auto.get('id') if auto else None,
                'trigger_type': auto.get('trigger_type') if auto else None,
                'trigger_config': auto.get('trigger_config') if auto else None,
                'last_run_at': (auto.get('last_run_at') if auto else None) or (latest.get('started_at') if latest else None),
                'next_run_at': auto.get('next_run_at') if (auto and status == 'enabled') else None,
                'last_result': latest,
            })

        return jsonify({'success': True, 'items': items, 'total': len(items)})
    except Exception as e:
        logger.error(f"Error building playlist sync overview: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/auto-sync/toggle', methods=['POST'])
@requires("music.access")
def toggle_mirrored_playlist_autosync_endpoint(playlist_id):
    """Pause or resume automatic sync for a mirrored playlist (#2272) without
    deleting its schedule, settings, or history. Manual sync remains available."""
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            # (the same words as every other gated route here: a playlist that
            # isn't yours answers exactly as one that doesn't exist)
            return jsonify({'success': False, "error": "Playlist not found"}), 404

        data = request.get_json(silent=True) or {}
        conn = database._get_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, enabled, action_config
            FROM automations
            WHERE action_type IN ('sync_playlist', 'playlist_pipeline')
            """
        )
        target = None
        for row in cur.fetchall():
            try:
                ac = json.loads(row['action_config']) if isinstance(row['action_config'], str) else (row['action_config'] or {})
            except Exception:
                ac = {}
            pid = ac.get('mirrored_playlist_id') or ac.get('playlist_id')
            if pid is not None and int(pid) == int(playlist_id):
                target = row
                break

        if not target:
            return jsonify({'success': False, 'error': 'No automatic sync schedule configured for this playlist'}), 404

        if 'enabled' in data:
            new_enabled = bool(data['enabled'])
        else:
            new_enabled = not bool(target['enabled'])

        cur.execute(
            "UPDATE automations SET enabled = ? WHERE id = ?",
            (1 if new_enabled else 0, target['id']),
        )
        conn.commit()
        return jsonify({
            'success': True,
            'playlist_id': int(playlist_id),
            'automation_id': target['id'],
            'enabled': new_enabled,
            'status': 'enabled' if new_enabled else 'paused',
        })
    except Exception as e:
        logger.error(f"Error toggling auto-sync for playlist {playlist_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/mirrored-playlists/list', methods=['GET'])
@requires("music.access")
def get_mirrored_playlists_list():
    """Return simple list of mirrored playlists for automation config dropdowns."""
    # an admin may read someone else's (?profile_id / X-Profile-Id, #2379)
    from api.helpers import target_profile_or_error
    profile_id, profile_err = target_profile_or_error(request, request.args.get('profile_id'))
    if profile_err:
        return profile_err
    try:
        database = get_database()
        playlists = database.get_mirrored_playlists(profile_id=profile_id)
        spotify_authed = bool(_spotify_client() and _spotify_client().is_spotify_authenticated())
        return jsonify({
            "playlists": [{"id": p['id'], "name": p['name'], "source": p.get('source', '')} for p in playlists],
            "spotify_authenticated": spotify_authed
        })
    except Exception as e:
        return jsonify({"playlists": [], "spotify_authenticated": False}), 200


@bp.route('/api/mirrored-playlists', methods=['GET'])
@requires("music.access")
def get_mirrored_playlists_endpoint():
    """List all mirrored playlists for the active profile.

    an admin session or admin key may name another profile with ?profile_id
    or X-Profile-Id (#2379); a member always reads their own.
    """
    from api.helpers import target_profile_or_error
    profile_id, profile_err = target_profile_or_error(request, request.args.get('profile_id'))
    if profile_err:
        return profile_err
    try:
        from core.playlists import source_state
        from core.playlists.source_refs import describe_mirrored_source_ref, spotify_twin_ref
        from core.playlists.naming import effective_mirrored_name
        database = get_database()
        is_req_param = request.args.get('is_request_list')
        is_req_filter = None
        if is_req_param is not None:
            is_req_filter = is_req_param.lower() in ('1', 'true', 'yes')
        from core.playlists.smart import refresh_soon
        refresh_soon(database, profile_id)
        playlists = database.get_mirrored_playlists(profile_id=profile_id, is_request_list=is_req_filter)
        # My Playlists asks for the ones other profiles shared with this one too
        shared = _shared_rows(database, profile_id) if _wants_shared(is_req_filter) else []
        _stamp_member_counts(database, playlists)
        # Single batched query instead of N per-playlist round-trips. Used to
        # take ~50ms per playlist (new connection + 4 sub-queries) — at 30
        # playlists that's 1.5s of modal load time just for status counts.
        batch_counts = _status_counts(database, profile_id)
        # the name each one lands on the server under, when two mirrors share a name
        try:
            from core.playlists.sync_names import all_sync_names
            _active = config_manager.get_active_media_server() if config_manager else None
            sync_names = all_sync_names(database, _active)
        except Exception as e:
            logger.debug(f"mirrored list: sync names unavailable: {e}")
            sync_names = {}
        for pl in playlists:
            counts = batch_counts.get(pl['id'], {
                'total': 0, 'discovered': 0, 'wishlisted': 0,
                'in_library': 0, 'library_checked': 0, 'needs_match': 0,
            })
            pl['discovered_count'] = counts['discovered']
            pl['total_count'] = counts['total']
            pl['wishlisted_count'] = counts['wishlisted']
            pl['in_library_count'] = counts['in_library']
            # How many of this playlist's tracks the sync matcher has ever
            # checked. 0 means nobody has looked, which is NOT the same as
            # owning none of it, and the card must not report the second when it
            # only knows the first.
            pl['library_checked_count'] = counts.get('library_checked', 0)
            # wing it guesses still waiting on a pick, the card links to them (#1721)
            pl['needs_match_count'] = counts.get('needs_match', 0)
            source_ref = describe_mirrored_source_ref(pl)
            pl['source_ref'] = source_ref.source_ref
            pl['source_ref_kind'] = source_ref.source_ref_kind
            pl['source_ref_status'] = source_ref.source_ref_status
            pl['source_ref_error'] = source_ref.source_ref_error
            # the key this playlist would come in under the other way (account
            # or pasted link), so the import tabs know it's already here
            twin = spotify_twin_ref(pl.get('source'), pl.get('source_playlist_id'), pl.get('description'))
            if twin:
                pl['twin_source'], pl['twin_source_playlist_id'] = twin
            # The name the UI should show / sync uses: custom alias if set, else
            # the upstream name. Single source of truth so card + sync agree.
            pl['display_name'] = effective_mirrored_name(pl)
            pl['sync_name'] = sync_names.get(pl['id']) or pl['display_name']
            pl['pipeline_state'] = _snapshot_playlist_pipeline_state(pl['id'])
            # deleted, private or signed out at its service, in words for the card
            pl['source_problem'] = source_state.shown(pl, ask=profile_id == get_current_profile_id())
        # what this person pinned and the order they put them in
        from core.playlists.shelf_order import stamp
        return jsonify(stamp(database, profile_id, playlists + shared))
    except Exception as e:
        logger.error(f"Error getting mirrored playlists: {e}")
        return jsonify({"error": str(e)}), 500

def _wants_shared(is_req_filter):
    return (request.args.get('include_shared') or '').lower() in ('1', 'true', 'yes') \
        and is_req_filter is not True


def _stamp_member_counts(database, playlists):
    """how many people each of your user playlists is shared with (0 = just you)."""
    try:
        from core.playlists import collab
        counts = collab.shared_flags(database, [p['id'] for p in playlists if _up.is_user_playlist(p)])
    except Exception as e:  # noqa: BLE001 - the cards just don't say "shared"
        logger.debug(f"mirrored list: member counts unavailable: {e}")
        counts = {}
    for pl in playlists:
        if _up.is_user_playlist(pl):
            pl['member_count'] = counts.get(int(pl['id']), 0)


def _shared_rows(database, profile_id):
    """the user playlists other profiles shared with this one, as list rows:
    whose it is (owner_profile), this profile's role, and enough of the counts
    for the card. the owner's sync state isn't theirs, so none of it comes."""
    from core.playlists import collab
    from core.playlists.naming import effective_mirrored_name
    pid = profile_id if profile_id is not None else get_current_profile_id()
    out = []
    try:
        pairs = collab.shared_with(database, pid)
        with database._get_connection() as conn:
            faces = collab._profiles(conn, [p.get('profile_id') for p, _role in pairs])
    except Exception as e:  # noqa: BLE001
        logger.debug(f"mirrored list: shared playlists unavailable: {e}")
        return out
    for pl, role in pairs:
        try:
            discovered, total = database.get_mirrored_playlist_discovery_counts(pl['id'])
        except Exception:  # noqa: BLE001
            discovered, total = 0, int(pl.get('track_count') or 0)
        pl.update({
            'my_role': role,
            'my_profile_id': pid,
            'owner_profile': faces.get(int(pl.get('profile_id') or 1)),
            'member_count': None,
            'discovered_count': discovered, 'total_count': total, 'wishlisted_count': 0,
            'in_library_count': 0, 'library_checked_count': 0, 'needs_match_count': 0,
            'display_name': effective_mirrored_name(pl),
            'sync_name': effective_mirrored_name(pl),
            'pipeline_state': None,
            'source_ref': None, 'source_ref_kind': None, 'source_ref_status': None,
            'source_ref_error': None,
        })
        out.append(pl)
    return out


def _mirror_scope_profile_id():
    """None for admin, else the active profile.

    Merged from upstream/dev's ``mirrored_playlist_visible`` admin bypass: an
    admin can read/manage any profile's mirror, matching the parallel
    isolation-audit work upstream did on the same by-id mirror routes. ``None``
    is the existing "trusted caller who already resolved the mirror" scope
    (see ``_mirror_owner_clause``), so admin gets the unscoped read/write on a
    playlist_id that a non-admin would only get after passing the ownership
    check below.
    """
    try:
        is_admin = bool(getattr(g, "is_admin", True))
    except RuntimeError:
        is_admin = True  # no request context = system caller
    return None if is_admin else get_current_profile_id()


def _owned_mirrored_playlist(database, playlist_id):
    """The mirror ``playlist_id`` IF it belongs to the active SoulSync profile,
    or any mirror when the caller is admin.

    Request handlers must never look a mirror up by primary key alone: the ids
    are small integers and the synthetic ``auto_mirror_<pk>`` form is guessable,
    so an unscoped lookup let any profile read, rename, re-point, run, clear or
    delete another profile's mirror — and read its Quality Profile (P0-01).
    A foreign mirror is reported exactly like a missing one.
    """
    return database.get_mirrored_playlist(playlist_id, profile_id=_mirror_scope_profile_id())


def _stamp_track_statuses(database, playlist, viewer=None):
    """where each track stands, on the track, plus the totals (#1721).
    best effort: the tracks still show without it. viewer: a member reading
    someone else's playlist sees their own wishlist, not the owner's."""
    try:
        from core.playlists.track_status import (
            parse_extra, placement_counts, server_placement, status_counts, track_status,
            wishlist_ids)
        tracks = playlist.get('tracks') or []
        ids = {i for t in tracks for i in wishlist_ids(t)}
        wishlisted = database.get_wishlisted_ids(
            ids, profile_id=viewer if viewer is not None else playlist.get('profile_id'))
        # downloaded, and kept out of the library (#3121). only the owner plays them
        from core.playlists import apart
        kept = (apart.among_rows(database, int(playlist.get('profile_id') or 1), tracks)
                if viewer is None else [False] * len(tracks))
        for t, is_kept in zip(tracks, kept, strict=True):
            t['status'] = track_status(t, wishlisted, is_kept)
            # in the library is not on the server playlist (#2235)
            t['server_placement'] = server_placement(t, t['status'])
            _with = parse_extra(t.get('extra_data')).get('server_placement_with')
            if t['server_placement'] == 'duplicate' and _with:
                t['server_placement_with'] = _with
        playlist['status_counts'] = status_counts(t['status'] for t in tracks)
        playlist['placement_counts'] = placement_counts(t['server_placement'] for t in tracks)
        try:
            playlist['server_type'] = config_manager.get_active_media_server() if config_manager else None
        except Exception:  # noqa: BLE001 - the label falls back to "your server"
            playlist['server_type'] = None
        # how many the detail's library check should look at (#1910): the
        # unchecked ones, and the misses a download may have answered (#3155)
        from core.playlists.library_check import unchecked_rows
        playlist['library_check_due'] = len(unchecked_rows(tracks, db=database))
    except Exception as e:
        logger.debug(f"track statuses unavailable for mirror {playlist.get('id')}: {e}")


@bp.route('/api/mirrored-playlists/<int:playlist_id>/check-library', methods=['POST'])
@requires("music.access")
def check_mirrored_playlist_library_endpoint(playlist_id):
    """check the tracks nobody has checked against the library yet (#1910).

    stamps the same in_library fields a sync does, so the track statuses stop
    reading "not checked yet" for a playlist that was never synced through the
    pipeline. a slice per call (remaining says how many are left), read-only
    toward the wishlist, downloads and the server playlist."""
    try:
        from core.playlists.library_check import check_mirror_tracks
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        tracks = database.get_mirrored_playlist_tracks(playlist_id)
        result = check_mirror_tracks(
            database, tracks,
            profile_id=int(playlist.get('profile_id') or get_current_profile_id() or 1),
            source=playlist.get('source'),
        )
        return jsonify({"success": True, **result})
    except Exception as e:
        logger.error(f"Error checking mirrored playlist {playlist_id} against the library: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>', methods=['GET'])
@requires("music.access")
def get_mirrored_playlist_endpoint(playlist_id):
    """Get a mirrored playlist with its tracks."""
    try:
        from core.playlists.source_refs import describe_mirrored_source_ref
        from core.playlists.naming import effective_mirrored_name
        from core.playlists import collab, source_state
        database = get_database()
        me = get_current_profile_id()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if playlist:
            # the owner, or an admin looking after it. an admin on it as a
            # member gets that role, like anyone else
            role = collab.role_of(database, playlist, me) or collab.OWNER
        else:
            # a user playlist shared with this profile reads too, nothing else
            playlist = database.get_mirrored_playlist(playlist_id)
            role = collab.role_of(database, playlist, me) if playlist else None
            if role is None:
                return jsonify({"error": "Playlist not found"}), 404
        member = role in collab.MEMBER_ROLES
        source_ref = describe_mirrored_source_ref(playlist)
        playlist['source_ref'] = source_ref.source_ref
        playlist['source_ref_kind'] = source_ref.source_ref_kind
        playlist['source_ref_status'] = source_ref.source_ref_status
        playlist['source_ref_error'] = source_ref.source_ref_error
        playlist['display_name'] = effective_mirrored_name(playlist)
        playlist['pipeline_state'] = _snapshot_playlist_pipeline_state(playlist_id)
        playlist['source_problem'] = source_state.shown(
            playlist, ask=int(playlist.get('profile_id') or 1) == int(me or 1))
        playlist['tracks'] = database.get_mirrored_playlist_tracks(playlist_id)
        playlist['my_role'] = role
        if member:
            # a kids profile on someone else's playlist: the owner's explicit
            # songs keep their place, not their names (the player hides them too)
            from core.player.sources.music import hides_explicit
            if hides_explicit():
                playlist['hidden_count'] = collab.mask_explicit(database, playlist['tracks'])
            # the owner's sync state and pipeline are theirs
            playlist['pipeline_state'] = None
        _stamp_track_statuses(database, playlist, viewer=me if member else None)
        if member:
            playlist.pop('placement_counts', None)
            # the library check stamps the owner's rows; that's the owner's to run
            playlist['library_check_due'] = 0
        if collab.shareable(playlist):
            # who's on it and what changed lately, for the faces on each song
            # and the activity line. the share sheet reads the rest
            try:
                playlist['sharing'] = {
                    'me': me,
                    **collab.members(database, playlist),
                    'activity': collab.recent_activity(database, playlist, limit=3, viewer=me),
                }
            except Exception as e:  # noqa: BLE001 - the playlist still opens
                logger.debug(f"sharing unavailable for playlist {playlist_id}: {e}")
        return jsonify(playlist)
    except Exception as e:
        logger.error(f"Error getting mirrored playlist: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/<int:playlist_id>/source-ref', methods=['PATCH'])
@requires("music.access")
def update_mirrored_playlist_source_ref_endpoint(playlist_id):
    """Update the upstream source link/id for a mirrored playlist."""
    try:
        data = request.get_json() or {}
        source_ref = data.get('source_ref') or data.get('source_playlist_id') or data.get('url')

        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404

        try:
            from core.playlists.source_refs import normalize_mirrored_source_ref
            normalized = normalize_mirrored_source_ref(
                playlist.get('source'),
                source_ref,
                playlist.get('description') or '',
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        existing = [
            pl for pl in database.get_mirrored_playlists(profile_id=playlist.get('profile_id', 1))
            if (
                pl.get('source') == playlist.get('source')
                and str(pl.get('source_playlist_id')) == str(normalized.source_playlist_id)
                and int(pl.get('id')) != int(playlist_id)
            )
        ]
        if existing:
            return jsonify({
                "error": f"That source is already mirrored as '{existing[0].get('name', 'another playlist')}'"
            }), 409

        ok = database.update_mirrored_playlist_source_ref(
            playlist_id,
            normalized.source_playlist_id,
            normalized.description,
            profile_id=_mirror_scope_profile_id(),
        )
        if not ok:
            return jsonify({"error": "Failed to update source reference"}), 500

        updated = _owned_mirrored_playlist(database, playlist_id) or {}
        return jsonify({"success": True, "playlist": updated})
    except Exception as e:
        logger.error(f"Error updating mirrored playlist source reference: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/custom-name', methods=['PATCH'])
@requires("music.access")
def update_mirrored_playlist_custom_name_endpoint(playlist_id):
    """Set or clear a user alias (custom display + sync name) for a mirrored
    playlist. A blank/missing custom_name CLEARS the alias (falls back to the
    upstream name). The upstream name keeps tracking on refresh either way."""
    try:
        from core.playlists.naming import effective_mirrored_name
        data = request.get_json() or {}
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404

        # `custom_name` may be '' / null to CLEAR the alias.
        ok = database.set_mirrored_playlist_custom_name(
            playlist_id, data.get('custom_name'), profile_id=_mirror_scope_profile_id()
        )
        if not ok:
            return jsonify({"error": "Failed to update name"}), 500

        updated = _owned_mirrored_playlist(database, playlist_id) or {}
        updated['display_name'] = effective_mirrored_name(updated)
        return jsonify({"success": True, "playlist": updated})
    except Exception as e:
        logger.error(f"Error updating mirrored playlist custom name: {e}")
        return jsonify({"error": str(e)}), 500


# ── generated cover art (pollinations) ──────────────────────────────────────

def _cover_art_error(err):
    body = {"error": str(err)}
    if err.retry_after:
        body["retry_after"] = err.retry_after
    return jsonify(body), err.status


@bp.route('/api/mirrored-playlists/<int:playlist_id>/cover-art', methods=['POST'])
@requires("music.access")
def generate_mirrored_cover_art(playlist_id):
    """make one cover from what the playlist sounds like. it's a preview,
    the playlist keeps its cover until /apply."""
    from core.playlists import cover_art
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        data = request.get_json(silent=True) or {}
        attempt = parse_strict_int(data.get('attempt')) or 0
        api_key = config_manager.get('pollinations.api_key', '') if config_manager else ''
        result = cover_art.make_preview(
            database, playlist, api_key=api_key, attempt=max(0, attempt),
            show_name=data.get('show_name') is not False, base_dir=_cover_base_dir(),
            style='ai' if data.get('style') == 'ai' else 'local', design=data.get('design'),
        )
        return jsonify({"success": True, **result})
    except cover_art.CoverArtError as e:
        return _cover_art_error(e)
    except Exception as e:
        logger.error(f"Error generating cover art for playlist {playlist_id}: {e}")
        return jsonify({"error": "Couldn't make a cover"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/cover-art/preview', methods=['GET'])
@requires("music.access")
def get_mirrored_cover_art_preview(playlist_id):
    from core.playlists import cover_art
    try:
        database = get_database()
        if not _owned_mirrored_playlist(database, playlist_id):
            return jsonify({"error": "Playlist not found"}), 404
        path = cover_art.preview_path(playlist_id, _cover_base_dir(), mkdir=False)
        if not os.path.isfile(path):
            return jsonify({"error": "No preview"}), 404
        resp = send_file(path, mimetype="image/webp", max_age=0)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp
    except Exception as e:
        logger.error(f"Error serving cover art preview for playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to load preview"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/cover-art/name', methods=['POST'])
@requires("music.access")
def set_mirrored_cover_art_name(playlist_id):
    """the playlist's name on the preview, or off it. redraws the same image,
    so it never spends the free tier's one image every 45s."""
    from core.playlists import cover_art
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        data = request.get_json(silent=True) or {}
        result = cover_art.set_preview_name(
            playlist, data.get('show_name') is not False, base_dir=_cover_base_dir(), design=data.get('design'))
        return jsonify({"success": True, **result})
    except cover_art.CoverArtError as e:
        return _cover_art_error(e)
    except Exception as e:
        logger.error(f"Error changing the cover art name for playlist {playlist_id}: {e}")
        return jsonify({"error": "Couldn't change the cover"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/cover-art/apply', methods=['POST'])
@requires("music.access")
def apply_mirrored_cover_art(playlist_id):
    from core.playlists import cover_art
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        image_url = cover_art.apply_preview(database, playlist, base_dir=_cover_base_dir())
        return jsonify({"success": True, "image_url": image_url})
    except cover_art.CoverArtError as e:
        return _cover_art_error(e)
    except Exception as e:
        logger.error(f"Error applying cover art for playlist {playlist_id}: {e}")
        return jsonify({"error": "Couldn't save the cover"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/cover-art', methods=['DELETE'])
@requires("music.access")
def restore_mirrored_cover_art(playlist_id):
    """back to the source's own cover. a preview that was never used goes too."""
    from core.playlists import cover_art
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        cover_art.discard_preview(playlist_id, _cover_base_dir())
        if request.args.get('preview_only') == '1':
            return jsonify({"success": True})
        if not playlist.get('custom_cover'):
            return jsonify({"error": "This playlist already has its original cover"}), 400
        cover_art.restore_original(database, playlist, base_dir=_cover_base_dir())
        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"Error restoring cover for playlist {playlist_id}: {e}")
        return jsonify({"error": "Couldn't restore the cover"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/preferences', methods=['PATCH'])
@requires("music.access")
def update_mirrored_playlist_preferences_endpoint(playlist_id):
    """Update per-playlist download preferences (e.g. organize by playlist folder)."""
    try:
        data = request.get_json() or {}
        if not ({'organize_by_playlist', 'quality_profile_id', 'sync_mode', 'rotating',
                 'allow_uncatalogued', 'private_plays', 'curated', 'keep_removed',
                 'keep_server_edits', 'auto_sync', 'kept_apart'} & set(data)):
            return jsonify({"error": "No supported preference supplied"}), 400

        database = get_database()
        profile_id = _mirror_scope_profile_id()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404

        organize_by_playlist = None
        if 'organize_by_playlist' in data:
            organize_by_playlist = parse_strict_bool(data.get('organize_by_playlist'))
            if organize_by_playlist is None:
                return jsonify({"error": "Invalid organize_by_playlist"}), 400

        quality_profile_id = None
        if 'quality_profile_id' in data:
            quality_profile_id = parse_strict_int(data.get('quality_profile_id'))
            if quality_profile_id is None:
                return jsonify({"error": "Invalid quality_profile_id"}), 400

        # #1704: null or '' clears back to the global mode, else a real mode.
        # no fingerprint reset needed, the sync status remembers the mode
        sync_mode = None
        if 'sync_mode' in data:
            from core.sync.playlist_edit import VALID_SYNC_MODES
            raw_mode = data.get('sync_mode')
            if raw_mode is None or raw_mode == '':
                sync_mode = ''
            elif raw_mode in VALID_SYNC_MODES:
                sync_mode = raw_mode
            else:
                return jsonify({"error": "Invalid sync_mode"}), 400

        # #2039: a rotating playlist's downloads go once the track leaves it
        rotating = None
        if 'rotating' in data:
            rotating = parse_strict_bool(data.get('rotating'))
            if rotating is None:
                return jsonify({"error": "Invalid rotating"}), 400
            if rotating:
                refusal = _rotation_refusal(playlist)
                if refusal:
                    return jsonify({"error": refusal}), 400

        # #3121: what it downloads stays out of the library until it's saved
        from core.playlists import apart
        kept_apart = None
        if 'kept_apart' in data:
            kept_apart = parse_strict_bool(data.get('kept_apart'))
            if kept_apart is None:
                return jsonify({"error": "Invalid kept_apart"}), 400
            refusal = apart.refusal(playlist) if kept_apart else None
            if refusal:
                return jsonify({"error": refusal}), 400
        if organize_by_playlist and (playlist.get('kept_apart') if kept_apart is None else kept_apart):
            return jsonify({"error": "This playlist is kept out of the library, so its songs can't be linked from there"}), 400

        # #2097: search for the tracks no catalogue has by their own text
        allow_uncatalogued = None
        if 'allow_uncatalogued' in data:
            allow_uncatalogued = parse_strict_bool(data.get('allow_uncatalogued'))
            if allow_uncatalogued is None:
                return jsonify({"error": "Invalid allow_uncatalogued"}), 400

        # "don't count plays from this playlist": a play started from it stays
        # out of history, stats, taste and scrobbles (core/playback/record_play)
        private_plays = None
        if 'private_plays' in data:
            private_plays = parse_strict_bool(data.get('private_plays'))
            if private_plays is None:
                return jsonify({"error": "Invalid private_plays"}), 400

        # #2506: a curated mirror keeps your arrangement through a refresh
        curated = keep_removed = None
        for key in ('curated', 'keep_removed'):
            if key in data:
                value = parse_strict_bool(data.get(key))
                if value is None:
                    return jsonify({"error": f"Invalid {key}"}), 400
                if key == 'curated':
                    curated = value
                else:
                    keep_removed = value
        if curated is not None or keep_removed is not None:
            from core.playlists import user_playlists as _up
            if _up.is_user_playlist(playlist):
                return jsonify({"error": "Your own playlists are always yours to arrange"}), 400

        # #2561: a My Playlist takes back the edits a music app made on its
        # server copy. only your own playlists: a mirror follows its source
        keep_server_edits = None
        if 'keep_server_edits' in data:
            keep_server_edits = parse_strict_bool(data.get('keep_server_edits'))
            if keep_server_edits is None:
                return jsonify({"error": "Invalid keep_server_edits"}), 400
            from core.playlists import user_playlists as _up
            if not _up.is_user_playlist(playlist):
                return jsonify({"error": "Only your own playlists take edits back from the server"}), 400

        # in "sync all playlists" or not (a mirror identify made starts out)
        auto_sync = None
        if 'auto_sync' in data:
            auto_sync = parse_strict_bool(data.get('auto_sync'))
            if auto_sync is None:
                return jsonify({"error": "Invalid auto_sync"}), 400

        # Both fields are validated and written in ONE transaction: a rejected
        # Quality Profile used to leave the already-committed organize toggle
        # behind while the response said 400 (P2-02).
        outcome = database.update_mirrored_playlist_preferences(
            playlist_id,
            profile_id=profile_id,
            organize_by_playlist=organize_by_playlist,
            quality_profile_id=quality_profile_id,
            sync_mode=sync_mode,
            rotating=rotating,
            allow_uncatalogued=allow_uncatalogued,
            private_plays=private_plays,
            curated=curated,
            keep_removed=keep_removed,
            keep_server_edits=keep_server_edits,
            auto_sync=auto_sync,
            kept_apart=kept_apart,
        )
        if allow_uncatalogued is not None and outcome == 'ok':
            from core.playlists import uncatalogued
            uncatalogued.forget()
            if allow_uncatalogued != bool(playlist.get('allow_uncatalogued')):
                # the next sync has to look at this playlist's unmatched
                # tracks again, not skip it as unchanged
                _invalidate_mirror_sync_fingerprint(playlist_id)
        if outcome == 'not_found':
            return jsonify({"error": "Playlist not found"}), 404
        if outcome == 'unknown_quality_profile':
            return jsonify({"error": "Unknown quality_profile_id"}), 400
        if outcome != 'ok':
            return jsonify({"error": "Failed to update preferences"}), 500

        if (
            quality_profile_id is not None
            and quality_profile_id != playlist.get('quality_profile_id')
        ):
            # A profile-only change must not be swallowed by the auto-sync
            # "tracks unchanged" fast path (P1-03).
            _invalidate_mirror_sync_fingerprint(playlist_id)

        updated = _owned_mirrored_playlist(database, playlist_id) or {}
        body = {"success": True, "playlist": updated}
        if rotating:
            # the toggle does nothing while the cleaner is off, so it comes on
            # with it. its own dry run setting is left alone
            body["cleaner_turned_on"] = _ensure_cleaner_enabled()
        if kept_apart is not None and kept_apart != bool(playlist.get('kept_apart')):
            # off again: its songs come into the library, in the background
            body["coming_in"] = apart.turned(database, playlist, kept_apart)
            _invalidate_mirror_sync_fingerprint(playlist_id)
        return jsonify(body)
    except Exception as e:
        logger.error(f"Error updating mirrored playlist preferences: {e}")
        return jsonify({"error": str(e)}), 500


def _rotation_refusal(playlist):
    """why this playlist can't rotate, or None. a request list drops a track
    the moment it downloads, and Liked Songs is not a rotation."""
    if playlist.get('is_request_list'):
        return "Request lists can't be rotating"
    if _up.is_liked_playlist(playlist):
        return "Liked Songs can't be rotating"
    return None


def _ensure_cleaner_enabled():
    """turn the Expired Download Cleaner on if it's off. True when this call
    is what turned it on."""
    from core.repair_jobs.expired_download_cleaner import JOB_ID, cleaner_state
    if cleaner_state(config_manager)['cleaner_enabled']:
        return False
    worker = _repair_worker() if callable(_repair_worker) else None
    if worker is not None:
        worker.set_job_enabled(JOB_ID, True)
    elif config_manager is not None:
        config_manager.set(f'repair.jobs.{JOB_ID}.enabled', True)
    else:
        return False
    return True


@bp.route('/api/mirrored-playlists/<int:playlist_id>/rotation', methods=['GET'])
@requires("music.access")
def mirrored_playlist_rotation_endpoint(playlist_id):
    """what rotating does for this playlist right now (#2039): how many of
    its downloads have left it, how many would be removed and why the rest
    are kept. read-only."""
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        from core.repair_jobs.expired_download_cleaner import rotation_preview
        preview = rotation_preview(database, config_manager, playlist)
        preview['rotating'] = bool(playlist.get('rotating'))
        preview['allowed'] = _rotation_refusal(playlist) is None
        return jsonify({"success": True, **preview})
    except Exception as e:
        logger.error(f"Error reading rotation for playlist {playlist_id}: {e}")
        return jsonify({"error": "Couldn't read rotation"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/apart', methods=['GET'])
@requires("music.access")
def mirrored_playlist_apart_endpoint(playlist_id):
    """a playlist kept out of the library (#3121): how many songs it keeps and
    how big they are, and why it can't be one"""
    playlist = _owned_mirrored_playlist(get_database(), playlist_id)
    if not playlist:
        return jsonify({"error": "Playlist not found"}), 404
    from core.playlists import apart
    return jsonify({"success": True, **apart.about(get_database(), playlist)})


@bp.route('/api/mirrored-playlists/<int:playlist_id>/copy-to-request-list', methods=['POST'])
@requires("music.access")
def copy_to_request_list_endpoint(playlist_id):
    """Clone an existing mirrored playlist as a new Request List."""
    try:
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404

        data = request.get_json(silent=True) or {}
        custom_name = data.get('custom_name') or data.get('name')

        new_id = database.copy_to_request_list(
            playlist_id, new_name=custom_name, profile_id=_mirror_scope_profile_id()
        )
        if not new_id:
            return jsonify({"error": "Failed to copy playlist to request list"}), 500

        created = _owned_mirrored_playlist(database, new_id) or {}
        if created:
            try:
                _up.carry_cover_file(database, playlist_id, created, base_dir=_cover_base_dir())
                created = _owned_mirrored_playlist(database, new_id) or created
            except Exception as e:
                logger.warning(f"Couldn't copy the cover to request list {new_id}: {e}")
        return jsonify({"success": True, "new_playlist_id": new_id, "playlist": created})
    except Exception as e:
        logger.error(f"Error copying playlist {playlist_id} to request list: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/request-list-settings', methods=['PATCH'])
@requires("music.access")
def update_request_list_settings_endpoint(playlist_id):
    """Update settings for a request list (e.g. auto_remove_fulfilled)."""
    try:
        data = request.get_json() or {}
        if 'auto_remove_fulfilled' not in data:
            return jsonify({"error": "auto_remove_fulfilled is required"}), 400

        auto_remove = parse_strict_bool(data.get('auto_remove_fulfilled'))
        if auto_remove is None:
            return jsonify({"error": "Invalid auto_remove_fulfilled value"}), 400

        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404

        ok = database.set_mirrored_playlist_auto_remove(
            playlist_id, auto_remove, profile_id=_mirror_scope_profile_id()
        )
        if not ok:
            return jsonify({"error": "Failed to update request list settings"}), 500

        updated = _owned_mirrored_playlist(database, playlist_id) or {}
        return jsonify({"success": True, "playlist": updated})
    except Exception as e:
        logger.error(f"Error updating request list settings for playlist {playlist_id}: {e}")
        return jsonify({"error": str(e)}), 500


def _resolve_spotify_public_alias(database, playlist_ref, profile_id):
    """Find a link-pasted Spotify mirror by raw Spotify ID.

    The ``spotify_public`` source (SoulSync's link-paste path) stores
    ``source_playlist_id`` as the md5 of the canonical playlist URL, not the
    raw Spotify ID — so a ``source=spotify`` resolve with the raw ID misses
    it. Both public fetch paths (full public API and embed scraper) hash the
    same canonical URL, so recomputing it here matches either one.
    Returns the playlist row or None. Never raises.
    """
    import hashlib
    import re
    from core.playlists.sources.base import SOURCE_SPOTIFY_PUBLIC
    try:
        ref = str(playlist_ref or '').strip()
        # Spotify IDs are 22-char base62; anything else isn't worth a lookup.
        if not re.fullmatch(r'[A-Za-z0-9]{22}', ref):
            return None
        canonical = f'https://open.spotify.com/playlist/{ref}'
        url_hash = hashlib.md5(canonical.encode()).hexdigest()[:12]
        return database.get_mirrored_playlist_by_source(
            SOURCE_SPOTIFY_PUBLIC, url_hash, profile_id)
    except Exception:
        return None


@bp.route('/api/mirrored-playlists/resolve', methods=['GET'])
@requires("music.access")
def resolve_mirrored_playlist_endpoint():
    """Resolve mirrored playlist by numeric id or upstream source id (e.g. Spotify playlist id)."""
    try:
        playlist_ref = request.args.get('ref') or request.args.get('playlist_id')
        source = request.args.get('source', 'spotify')
        profile_id = get_current_profile_id()
        if not playlist_ref:
            return jsonify({"error": "ref or playlist_id query param required"}), 400

        database = get_database()
        playlist = database.resolve_mirrored_playlist(
            playlist_ref,
            profile_id=profile_id,
            default_source=source,
        )
        if not playlist and source == 'spotify':
            # Cross-source alias: playlists saved via SoulSync's link-paste
            # use the no-auth "spotify_public" source, which keys on the md5
            # of the canonical playlist URL instead of the raw Spotify ID.
            # The Companion extension checks with the raw ID, so translate it
            # here — otherwise link-pasted playlists look unsaved to it.
            playlist = _resolve_spotify_public_alias(
                database, playlist_ref, profile_id)
        if not playlist:
            return jsonify({"found": False, "playlist": None})
        # Belt and braces: the resolver is owner-scoped, but this endpoint is the
        # one that hands a persisted quality_profile_id to the browser (P0-01).
        if int(playlist.get('profile_id') or 1) != int(profile_id):
            return jsonify({"found": False, "playlist": None})
        return jsonify({"found": True, "playlist": playlist})
    except Exception as e:
        logger.error(f"Error resolving mirrored playlist: {e}")
        return jsonify({"error": str(e)}), 500


def _playlist_pipeline_state_key(playlist_id, profile_id=None):
    """Progress-state key for a manual pipeline run.

    Keyed by ``(profile, mirror)``: two profiles running a pipeline against
    mirrors that happen to share a primary key must not read or overwrite each
    other's progress, log lines or result (P0-01).
    """
    if profile_id is None:
        profile_id = get_current_profile_id()
    return f"p{int(profile_id)}:mirrored_{int(playlist_id)}"


def _snapshot_playlist_pipeline_state(playlist_id, profile_id=None):
    if playlist_pipeline_progress_lock is None:
        return None
    key = _playlist_pipeline_state_key(playlist_id, profile_id)
    with playlist_pipeline_progress_lock:
        state = (playlist_pipeline_progress_states or {}).get(key)
        return dict(state) if state else None


def _replace_playlist_pipeline_state(playlist_id, state, profile_id=None):
    key = _playlist_pipeline_state_key(playlist_id, profile_id)
    with playlist_pipeline_progress_lock:
        playlist_pipeline_progress_states[key] = dict(state)
        return dict(playlist_pipeline_progress_states[key])


def _update_playlist_pipeline_progress(playlist_id, profile_id=None, **kwargs):
    key = _playlist_pipeline_state_key(playlist_id, profile_id)
    with playlist_pipeline_progress_lock:
        state = playlist_pipeline_progress_states.setdefault(key, {
            'run_id': key,
            'playlist_id': int(playlist_id),
            'status': 'running',
            'progress': 0,
            'phase': 'Starting pipeline...',
            'log': [],
            'started_at': time.time(),
            'finished_at': None,
            'result': None,
            'error': None,
        })
        for field in ('status', 'progress', 'phase', 'result', 'error'):
            if field in kwargs:
                state[field] = kwargs[field]
        if 'log_line' in kwargs and kwargs.get('log_line'):
            state.setdefault('log', []).append({
                'message': kwargs.get('log_line'),
                'type': kwargs.get('log_type') or 'info',
                'timestamp': time.time(),
            })
            state['log'] = state['log'][-80:]
        if state.get('status') in ('finished', 'error', 'skipped') and not state.get('finished_at'):
            state['finished_at'] = time.time()
        return dict(state)


class _PlaylistPipelineDepsProxy:
    """Forward automation deps while routing progress into playlist UI state."""

    def __init__(self, base_deps, playlist_id, profile_id):
        self._base_deps = base_deps
        self._playlist_id = playlist_id
        self._profile_id = profile_id

    def __getattr__(self, name):
        return getattr(self._base_deps, name)

    def update_progress(self, _automation_id, **kwargs):
        _update_playlist_pipeline_progress(
            self._playlist_id, profile_id=self._profile_id, **kwargs
        )


def _run_mirrored_playlist_pipeline_for_ui(playlist_id, skip_wishlist=False, profile_id=1,
                                           refresh_only=False):
    # The caller is a bare thread, so neither Flask's `g` nor the request-scoped
    # profile survives. Without this the whole pipeline — sync, organize batch,
    # failed-track Wishlist writes — silently ran as admin (profile 1) for every
    # non-default user (P0-01). Declare the owner for the whole unit of work.
    from core.profile_context import set_background_profile, reset_background_profile
    profile_token = set_background_profile(int(profile_id))
    try:
        if _get_automation_deps() is None:
            raise RuntimeError("Automation dependencies are not available")

        from core.automation.handlers.refresh_mirrored import auto_refresh_mirrored
        from core.automation.handlers.sync_playlist import auto_sync_playlist
        from core.automation.handlers._pipeline_shared import run_sync_and_wishlist
        from core.playlists.pipeline import run_mirrored_playlist_pipeline

        deps = _PlaylistPipelineDepsProxy(_get_automation_deps(), playlist_id, profile_id)
        result = run_mirrored_playlist_pipeline(
            {
                'playlist_id': str(playlist_id),
                'all': False,
                'skip_wishlist': bool(skip_wishlist),
                'refresh_only': bool(refresh_only),
                'profile_id': int(profile_id),
                '_automation_id': _playlist_pipeline_state_key(playlist_id, profile_id),
                # the user clicked Sync & download, so tracks they once removed
                # from the wishlist come back; schedules keep the ignore-list (#1603)
                'user_initiated': True,
            },
            deps,
            refresh_fn=auto_refresh_mirrored,
            sync_one_fn=auto_sync_playlist,
            sync_and_wishlist_fn=run_sync_and_wishlist,
        )

        status = result.get('status')
        if status == 'completed':
            _update_playlist_pipeline_progress(
                playlist_id,
                profile_id=profile_id,
                status='finished',
                progress=100,
                phase='Refreshed from source' if refresh_only else 'Pipeline complete',
                result=result,
            )
        elif status == 'skipped':
            _update_playlist_pipeline_progress(
                playlist_id,
                profile_id=profile_id,
                status='skipped',
                progress=100,
                phase='Pipeline already running',
                error=result.get('reason') or 'Pipeline already running',
                result=result,
                log_line=result.get('reason') or 'Pipeline already running',
                log_type='warning',
            )
        else:
            _update_playlist_pipeline_progress(
                playlist_id,
                profile_id=profile_id,
                status='error',
                progress=100,
                phase='Pipeline error',
                error=result.get('error') or 'Pipeline failed',
                result=result,
            )
    except Exception as e:
        logger.error(f"Manual mirrored playlist pipeline failed for {playlist_id}: {e}")
        _update_playlist_pipeline_progress(
            playlist_id,
            profile_id=profile_id,
            status='error',
            progress=100,
            phase='Pipeline error',
            error=str(e),
            log_line=f'Pipeline failed: {e}',
            log_type='error',
        )
    finally:
        reset_background_profile(profile_token)


@bp.route('/api/mirrored-playlists/<int:playlist_id>/pipeline/run', methods=['POST'])
@requires("music.access")
def run_mirrored_playlist_pipeline_endpoint(playlist_id):
    """Run the all-in-one mirrored playlist pipeline from the playlist UI."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404
        from core.playlists.user_playlists import pipeline_runs
        if not pipeline_runs(playlist):
            return jsonify({"error": "This playlist source cannot be refreshed by the pipeline"}), 400
        if _get_automation_deps() is None:
            return jsonify({"error": "Playlist pipeline is not available"}), 503
        if _get_automation_deps().state.is_pipeline_running():
            return jsonify({"error": "A playlist pipeline is already running"}), 409

        data = request.get_json(silent=True) or {}
        # refresh from source (#1413): pull + discover the new tracks only
        refresh_only = bool(data.get('refresh_only', False))
        # #1455: per-click skip_wishlist wins; otherwise the global toggle.
        from core.playlists.pipeline import resolve_pipeline_skip_wishlist
        skip_wishlist = resolve_pipeline_skip_wishlist(data, config_manager)
        state = _replace_playlist_pipeline_state(playlist_id, {
            'run_id': _playlist_pipeline_state_key(playlist_id, profile_id),
            'playlist_id': int(playlist_id),
            'playlist_name': playlist.get('name') or '',
            'status': 'running',
            'progress': 0,
            'phase': 'Refreshing from source...' if refresh_only else 'Starting pipeline...',
            'log': [{
                'message': (f"Refreshing {playlist.get('name') or playlist_id} from source" if refresh_only
                            else f"Starting pipeline for {playlist.get('name') or playlist_id}"),
                'type': 'info',
                'timestamp': time.time(),
            }],
            'started_at': time.time(),
            'finished_at': None,
            'result': None,
            'error': None,
        }, profile_id=profile_id)

        threading.Thread(
            target=_run_mirrored_playlist_pipeline_for_ui,
            args=(playlist_id, skip_wishlist, int(profile_id), refresh_only),
            daemon=True,
            name=f"playlist-pipeline-{playlist_id}",
        ).start()

        return jsonify({"success": True, "state": state})
    except Exception as e:
        logger.error(f"Error starting mirrored playlist pipeline: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>/pipeline/status', methods=['GET'])
@requires("music.access")
def get_mirrored_playlist_pipeline_status_endpoint(playlist_id):
    """Return the latest manual pipeline progress for a mirrored playlist."""
    try:
        if not mirrored_playlist_visible(get_database().get_mirrored_playlist(playlist_id)):
            return jsonify({"error": "Playlist not found"}), 404
        state = _snapshot_playlist_pipeline_state(playlist_id)
        if not state:
            return jsonify({
                "run_id": _playlist_pipeline_state_key(playlist_id),
                # The key is profile-scoped, so a foreign run reads as idle here
                # rather than leaking another profile's phase/log/result.
                "playlist_id": int(playlist_id),
                "status": "idle",
                "progress": 0,
                "phase": "Idle",
                "log": [],
                "result": None,
                "error": None,
            })
        return jsonify(state)
    except Exception as e:
        logger.error(f"Error getting mirrored playlist pipeline status: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/playlist-pipeline/history', methods=['GET'])
@requires("music.access")
def get_playlist_pipeline_history_endpoint():
    """Return persisted run history for mirrored playlist pipeline executions."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        limit = min(max(int(request.args.get('limit', 50)), 1), 100)
        offset = max(int(request.args.get('offset', 0)), 0)
        playlist_id_raw = request.args.get('playlist_id')
        playlist_id = int(playlist_id_raw) if playlist_id_raw else None
        data = database.get_playlist_pipeline_run_history(
            profile_id=profile_id,
            playlist_id=playlist_id,
            limit=limit,
            offset=offset,
        )
        for entry in data.get('history', []):
            for key in ('before_json', 'after_json', 'result_json', 'log_lines'):
                if entry.get(key):
                    try:
                        entry[key] = json.loads(entry[key])
                    except (json.JSONDecodeError, TypeError):
                        entry[key] = [] if key == 'log_lines' else {}
                else:
                    entry[key] = [] if key == 'log_lines' else {}
        return jsonify(data)
    except Exception as e:
        logger.error(f"Error getting playlist pipeline history: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/<int:playlist_id>/flow-order', methods=['GET'])
@device_playback
@requires("music.access")
def mirrored_playlist_flow_order(playlist_id):
    """the order this playlist's songs follow each other best in (sound, key,
    tempo), its first song staying first. nothing is saved: the page shows and
    plays it that way, and saves it through the order route when asked"""
    try:
        from core.playlists import collab
        from core.playlists.flow_order import flow_order
        database = get_database()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            playlist = database.get_mirrored_playlist(playlist_id)
            if not playlist or collab.role_of(database, playlist, get_current_profile_id()) is None:
                return jsonify({"error": "Playlist not found"}), 404
        return jsonify({"success": True, **flow_order(database, playlist)})
    except Exception as e:
        logger.error(f"Error working out a flow for playlist {playlist_id}: {e}")
        return jsonify({"error": "Could not work out an order"}), 500


# ── a playlist lidarr can follow (core/playlists/lidarr_feed.py) ────────────

def _feed_answer(database, playlist):
    """what the playlist's owner sees about its link. secret included: only
    ever for someone who may change the playlist"""
    from core.musicbrainz_service import get_musicbrainz_service
    from core.playlists import lidarr_feed as feeds
    feed = feeds.get(database, playlist["id"])
    if not feed:
        return {"success": True, "on": False}
    found = feeds.artists_for(database, get_musicbrainz_service(), feed, playlist.get("profile_id"))
    return {"success": True, "on": True, "path": feeds.feed_path(feed["token"]), "songs": feed["songs"],
            "read_at": feed["read_at"], "artists": len(found["artists"]), "waiting": len(found["waiting"]),
            "unknown": found["unknown"]}


@bp.route('/api/mirrored-playlists/<int:playlist_id>/lidarr-feed', methods=['GET', 'POST', 'DELETE'])
@requires("music.access")
def mirrored_playlist_lidarr_feed(playlist_id):
    """the playlist as a list lidarr's Custom List can follow. POST {songs?:
    missing|all, new_link?} makes the link or changes it, DELETE takes it away"""
    from core.playlists import lidarr_feed as feeds
    database = get_database()
    playlist = _owned_mirrored_playlist(database, playlist_id)
    if not playlist:
        return jsonify({"success": False, "error": "Playlist not found"}), 404
    try:
        if request.method == 'DELETE':
            feeds.remove(database, playlist_id)
        elif request.method == 'POST':
            body = request.get_json(silent=True) or {}
            try:
                feeds.save(database, playlist_id, songs=body.get("songs"), new_link=body.get("new_link") is True)
            except ValueError as e:
                return jsonify({"success": False, "error": str(e)}), 400
        return jsonify(_feed_answer(database, playlist))
    except Exception:
        logger.exception("lidarr list of playlist %s failed", playlist_id)
        return jsonify({"success": False, "error": "Could not work out this list"}), 500


@bp.route('/api/playlist-feed/<token>.json', methods=['GET'])
@public
def playlist_lidarr_feed(token):
    """what lidarr reads: [{MusicBrainzId, ArtistName}]. no session here, the
    secret in the link says which playlist. never an empty list for an error:
    lidarr may drop artists that left its lists"""
    from core.musicbrainz_service import get_musicbrainz_service
    from core.playlists import lidarr_feed as feeds
    try:
        database = get_database()
        feed = feeds.by_token(database, token)
        playlist = database.get_mirrored_playlist(feed["playlist_id"]) if feed else None
        if not playlist:
            return jsonify({"error": "unknown list"}), 404
        found = feeds.artists_for(database, get_musicbrainz_service(), feed, playlist.get("profile_id"))
        feeds.note_read(database, feed["playlist_id"])
        res = jsonify(feeds.import_list(found["artists"]))
        res.headers["Cache-Control"] = "no-store"
        return res
    except Exception:
        logger.exception("a playlist's lidarr list failed")
        return jsonify({"error": "could not work out this list"}), 500


# ── a playlist's own downloads can go with it ───────────────────────────────

def _may_delete_files():
    """files of the library are the admin's to delete, like everywhere else"""
    return bool(getattr(g, "is_admin", False))


def _playlist_ids(raw_ids):
    """(ids, None) or (None, the 400 to answer)"""
    if not isinstance(raw_ids, list) or not raw_ids:
        return None, (jsonify({"error": "ids must be a non-empty list"}), 400)
    ids = [parse_strict_int(raw) for raw in raw_ids]
    if any(pid is None for pid in ids):
        return None, (jsonify({"error": "ids must be integers"}), 400)
    if len(ids) > 500:
        return None, (jsonify({"error": "at most 500 ids per call"}), 400)
    return list(dict.fromkeys(ids)), None


def _delete_with_files(database, ids, token):
    """delete the playlists, then the files the dialog showed. the token is
    checked first: a stale one deletes nothing at all."""
    from core.imports.paths import docker_resolve_path
    from core.playlists import delete_files
    playlists = [p for p in (_owned_mirrored_playlist(database, pid) for pid in ids) if p]
    names = delete_files.names_of(database, config_manager, playlists)
    chosen = delete_files.claim(token, ids, profile_id=get_current_profile_id())
    deleted, not_deleted = _delete_playlists(database, ids)
    gone = [p for p in playlists if p['id'] in deleted]
    if len(gone) != len(playlists):
        names = {}  # one stayed, and with it any name the downloads are filed under
    files = delete_files.start(
        database, config_manager, gone, names, chosen,
        transfer_folder=docker_resolve_path(config_manager.get('soulseek.transfer_path', './Transfer')))
    return deleted, not_deleted, files


def _delete_playlists(database, ids):
    scope = _mirror_scope_profile_id()
    deleted, not_deleted = [], []
    for pid in ids:
        playlist = _owned_mirrored_playlist(database, pid)
        if database.delete_mirrored_playlist(pid, profile_id=scope):
            _up.remove_cover_file(pid, _cover_base_dir())
            _up.tell_removed(playlist)
            deleted.append(pid)
        else:
            not_deleted.append(pid)
    return deleted, not_deleted


@bp.route('/api/mirrored-playlists/delete-preview', methods=['POST'])
@requires("music.access")
def preview_mirrored_playlists_delete():
    """what could go with these playlists: the files they downloaded that
    nothing else wants. {ids} -> {allowed, songs, bytes, kept, reasons,
    checking, token}. token goes to the delete as ``files``."""
    try:
        ids, refused = _playlist_ids((request.get_json(silent=True) or {}).get('ids'))
        if refused:
            return refused
        if not _may_delete_files():
            return jsonify({"success": True, "allowed": False})
        from core.playlists import delete_files
        database = get_database()
        playlists = [p for p in (_owned_mirrored_playlist(database, pid) for pid in ids) if p]
        if len(playlists) != len(ids):
            return jsonify({"error": "Playlist not found"}), 404
        engine = _media_server_engine() if callable(_media_server_engine) else None
        return jsonify({"success": True, "allowed": True, **delete_files.preview(
            database, config_manager, playlists, profile_id=get_current_profile_id(),
            client_of=engine.client if engine else None)})
    except Exception as e:
        logger.error(f"Error looking at the files of playlists: {e}")
        return jsonify({"error": "Couldn't look at the files"}), 500


@bp.route('/api/mirrored-playlists/<int:playlist_id>', methods=['DELETE'])
@requires("music.access")
def delete_mirrored_playlist_endpoint(playlist_id):
    """Delete a mirrored playlist. ``?files=<token>`` takes the files the
    delete preview showed with it."""
    from core.playlists.delete_files import DeleteFilesError
    try:
        database = get_database()
        token = request.args.get('files')
        if token and not _may_delete_files():
            return jsonify({"error": "Only an admin can delete files"}), 403
        if token:
            deleted, _missed, files = _delete_with_files(database, [playlist_id], token)
            if deleted:
                return jsonify({"success": True, "files": files})
        elif _delete_playlists(database, [playlist_id])[0]:
            return jsonify({"success": True})
        return jsonify({"error": "Playlist not found"}), 404
    except DeleteFilesError as e:
        return jsonify({"error": str(e)}), 409
    except Exception as e:
        logger.error(f"Error deleting mirrored playlist: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/batch-delete', methods=['POST'])
@requires("music.access")
def batch_delete_mirrored_playlists_endpoint():
    """delete many mirrors in one call (#1219). the reporter had four tidal
    playlists sharing a name, deleted three upstream, and was left clicking
    through the card menu one at a time. same ownership scope as the single
    delete: a foreign id is reported as not deleted, never as an error that
    would confirm it exists. ``files`` is a delete preview's token."""
    from core.playlists.delete_files import DeleteFilesError
    try:
        data = request.get_json(silent=True) or {}
        ids, refused = _playlist_ids(data.get('ids'))
        if refused:
            return refused
        database = get_database()
        token = data.get('files')
        if token and not _may_delete_files():
            return jsonify({"error": "Only an admin can delete files"}), 403
        if token:
            deleted, not_deleted, files = _delete_with_files(database, ids, token)
            return jsonify({"success": True, "deleted": deleted, "not_deleted": not_deleted,
                            "files": files})
        deleted, not_deleted = _delete_playlists(database, ids)
        return jsonify({"success": True, "deleted": deleted, "not_deleted": not_deleted})
    except DeleteFilesError as e:
        return jsonify({"error": str(e)}), 409
    except Exception as e:
        logger.error(f"Error batch-deleting mirrored playlists: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/<int:playlist_id>/server-link', methods=['POST'])
@requires("music.access")
def link_mirrored_playlist_server_endpoint(playlist_id):
    """Record which server playlist this mirror corresponds to.

    The relationship is matched BY NAME today, fresh on every visit to the
    server tab, which is why a disambiguation modal exists at all. This stores
    the answer once the server tab has actually resolved it.

    WRITE ONLY, for now. Nothing reads these columns: the write is landing on
    its own so it can be checked against real installs before any behaviour
    depends on it. Best-effort by design — a failure here must never disturb the
    tab that called it.
    """
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        if not _owned_mirrored_playlist(database, playlist_id):
            return jsonify({"error": "Playlist not found"}), 404

        data = request.get_json(silent=True) or {}
        server_playlist_id = str(data.get('server_playlist_id') or '')
        server_type = str(data.get('server_type') or '')
        if not server_playlist_id or not server_type:
            return jsonify({"error": "server_playlist_id and server_type are required"}), 400

        linked = database.link_mirrored_playlist_to_server(
            playlist_id,
            server_playlist_id,
            server_type,
            profile_id=profile_id,
        )
        return jsonify({"success": bool(linked)})
    except Exception as e:
        logger.error(f"Error linking mirrored playlist {playlist_id} to server: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/<int:playlist_id>/clear-discovery', methods=['POST'])
@requires("music.access")
def clear_mirrored_discovery_endpoint(playlist_id):
    """Clear discovery data for all tracks in a mirrored playlist, including discovery cache."""
    try:
        database = get_database()
        profile_id = _mirror_scope_profile_id()
        if not _owned_mirrored_playlist(database, playlist_id):
            return jsonify({"error": "Playlist not found"}), 404

        # Clear discovery cache entries for these tracks so re-discovery does fresh lookups
        try:
            tracks = database.get_mirrored_playlist_tracks(playlist_id, profile_id=profile_id)
            if tracks:
                conn = database._get_connection()
                cursor = conn.cursor()
                for t in tracks:
                    cache_key = _get_discovery_cache_key(t.get('track_name', ''), t.get('artist_name', ''))
                    cursor.execute(
                        "DELETE FROM discovery_match_cache WHERE normalized_title = ? AND normalized_artist = ?",
                        (cache_key[0], cache_key[1])
                    )
                conn.commit()
                logger.info(f"Cleared discovery cache for {len(tracks)} tracks in playlist {playlist_id}")
        except Exception as cache_err:
            logger.warning(f"Error clearing discovery cache: {cache_err}")

        cleared = database.clear_mirrored_playlist_discovery(playlist_id, profile_id=profile_id)

        url_hash = f"mirrored_{playlist_id}"
        if url_hash in youtube_playlist_states:
            st = youtube_playlist_states[url_hash]
            st['phase'] = 'fresh'
            st['status'] = 'parsed'
            st['discovery_results'] = []
            st['discovery_progress'] = 0
            st['spotify_matches'] = 0
            st['discovery_future'] = None
            if 'playlist' in st and isinstance(st['playlist'], dict) and 'tracks' in st['playlist']:
                for tr in st['playlist']['tracks']:
                    ex = tr.get('extra_data')
                    if not (isinstance(ex, dict) and ex.get('manual_match')):
                        tr.pop('extra_data', None)
                    tr.pop('skip_discovery', None)

        return jsonify({"success": True, "cleared": cleared})
    except Exception as e:
        logger.error(f"Error clearing mirrored discovery: {e}")
        return jsonify({"error": str(e)}), 500

# ==================== Discovery Pool ====================

@bp.route('/api/discovery-pool', methods=['GET'])
@requires("music.access")
def get_discovery_pool():
    """List matched and failed discovery tracks, optionally filtered by playlist."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        playlist_id = request.args.get('playlist_id', type=int)

        matched = database.get_discovery_pool_matched(profile_id=profile_id, playlist_id=playlist_id)
        failed = database.get_discovery_pool_failed(profile_id=profile_id, playlist_id=playlist_id)
        stats = database.get_discovery_pool_stats(profile_id=profile_id, playlist_id=playlist_id)

        # Playlist list for the filter dropdown
        playlists = database.get_mirrored_playlists(profile_id=profile_id)
        playlist_options = [{'id': p['id'], 'name': p['name']} for p in playlists]

        return jsonify({
            'matched': matched,
            'failed': failed,
            'stats': stats,
            'playlists': playlist_options,
        })
    except Exception as e:
        logger.error(f"Error getting discovery pool: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/wing-it-pool', methods=['GET'])
@requires("music.access")
def get_wing_it_pool():
    """List Wing It auto-matched tracks (unverified best-effort guesses), optionally per-playlist.

    These are tracks that couldn't match a metadata source and got a raw-name Wing It stub. They
    count as 'discovered' so the Discovery Pool hides them — this surfaces them so the user can
    verify and re-match. Re-matching reuses the Discovery Pool's /api/discovery-pool/fix endpoint
    (both key off the mirrored_playlist_tracks.id), and a manual match drops the track from here.
    """
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        playlist_id = request.args.get('playlist_id', type=int)

        tracks = database.get_wing_it_pool(profile_id=profile_id, playlist_id=playlist_id)
        matched = database.get_wing_it_pool(profile_id=profile_id, playlist_id=playlist_id, resolved=True)
        stats = database.get_wing_it_pool_stats(profile_id=profile_id, playlist_id=playlist_id)

        playlists = database.get_mirrored_playlists(profile_id=profile_id)
        playlist_options = [{'id': p['id'], 'name': p['name']} for p in playlists]

        return jsonify({
            'tracks': tracks,
            'matched': matched,
            'stats': stats,
            'playlists': playlist_options,
        })
    except Exception as e:
        logger.error(f"Error getting wing it pool: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/discovery-pool/fix', methods=['POST'])
@requires("music.access")
def fix_discovery_pool_track():
    """Manually fix a failed discovery by linking a mirrored track to a Spotify/iTunes result."""
    try:
        data = request.get_json()
        track_id = data.get('track_id')
        spotify_track = data.get('spotify_track')
        if not track_id or not spotify_track:
            return jsonify({"error": "track_id and spotify_track required"}), 400

        database = get_database()

        # Build matched_data in the same format as the discovery flow
        artists = spotify_track.get('artists', [])
        album_raw = spotify_track.get('album', '')
        image_url = spotify_track.get('image_url', '')
        if not image_url and isinstance(album_raw, dict):
            images = album_raw.get('images', [])
            image_url = images[0].get('url', '') if images else ''
        # Ensure album carries the artwork too — download pipeline checks
        # album.images / album.image_url when extracting cover art.
        if isinstance(album_raw, dict):
            album_obj = dict(album_raw)
            if image_url and not album_obj.get('image_url'):
                album_obj['image_url'] = image_url
            if image_url and not album_obj.get('images'):
                album_obj['images'] = [{'url': image_url}]
        else:
            album_obj = {'name': album_raw or ''}
            if image_url:
                album_obj['image_url'] = image_url
                album_obj['images'] = [{'url': image_url}]

        # the search endpoint says where the result came from (spotify falls
        # back to deezer/itunes); old clients that don't send it were spotify
        source = _picked_source(spotify_track)
        matched_data = {
            'id': spotify_track.get('id', ''),
            'name': spotify_track.get('name', ''),
            'artists': [{'name': a} if isinstance(a, str) else a for a in artists],
            'album': album_obj,
            'duration_ms': spotify_track.get('duration_ms', 0),
            'image_url': image_url,
            'source': source,
        }

        # Update the mirrored track's extra_data (merges, so a wing-it track keeps its
        # wing_it_fallback flag — that + manual_match is how the Wing It Pool lists resolved guesses).
        extra_data = {
            'discovered': True,
            'provider': source,
            'confidence': 1.0,
            'matched_data': matched_data,
            'manual_match': True,
        }
        database.update_mirrored_track_extra_data(track_id, extra_data)

        # Also save to discovery cache so future discoveries hit the cache
        # Need to get the track's original name/artist for the cache key
        try:
            conn = database._get_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT track_name, artist_name FROM mirrored_playlist_tracks WHERE id = ?", (track_id,))
            row = cursor.fetchone()
            if row:
                cache_key = _get_discovery_cache_key(row['track_name'], row['artist_name'])
                database.save_discovery_cache_match(
                    cache_key[0], cache_key[1], _get_active_discovery_source(), 1.0, matched_data,
                    row['track_name'], row['artist_name']
                )
        except Exception as e:
            logger.debug("discovery cache match save failed: %s", e)

        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"Error fixing discovery pool track: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/discovery-pool/cache', methods=['DELETE'])
@requires("music.access")
def clear_discovery_pool_cache():
    """Clear cached discovery matches, optionally scoped to one playlist (?playlist_id=)."""
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        # Validate explicitly: a malformed ?playlist_id= must 400, never
        # silently escalate to a global wipe (request.args.get(type=int)
        # swallows parse failures into None).
        raw_playlist_id = request.args.get('playlist_id')
        playlist_id = None
        if raw_playlist_id is not None and raw_playlist_id != '':
            playlist_id = parse_strict_int(raw_playlist_id)
            if playlist_id is None or playlist_id <= 0:
                return jsonify({"error": "Invalid playlist_id"}), 400
        cleared = database.clear_discovery_cache(playlist_id=playlist_id, profile_id=profile_id)
        return jsonify({"success": True, "cleared": cleared})
    except Exception as e:
        logger.error(f"Error clearing discovery cache: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/discovery-pool/cache/<int:entry_id>', methods=['DELETE'])
@requires("music.access")
def delete_discovery_pool_cache_entry(entry_id):
    """Remove a single entry from the discovery match cache."""
    try:
        database = get_database()
        if database.delete_discovery_cache_entry(entry_id):
            return jsonify({"success": True})
        return jsonify({"error": "Entry not found"}), 404
    except Exception as e:
        logger.error(f"Error deleting discovery cache entry: {e}")
        return jsonify({"error": str(e)}), 500

def _picked_source(track) -> str:
    source = str((track or {}).get('source') or '').strip().lower()
    return source or 'spotify'


@bp.route('/api/discovery-pool/rematch', methods=['POST'])
@requires("music.access")
def rematch_discovery_pool_track():
    """Replace a discovery cache entry with a new match chosen by the user."""
    try:
        data = request.get_json()
        cache_id = data.get('cache_id')
        original_title = (data.get('original_title') or '').strip()
        original_artist = (data.get('original_artist') or '').strip()
        spotify_track = data.get('spotify_track')

        if not cache_id:
            return jsonify({"error": "cache_id required"}), 400

        database = get_database()

        # If no spotify_track provided, just delete the cache entry (phase 1 of rematch)
        if not spotify_track:
            database.delete_discovery_cache_entry(cache_id)
            return jsonify({"success": True, "action": "cache_cleared"})

        # spotify_track provided — delete old cache and save new match (phase 2)
        database.delete_discovery_cache_entry(cache_id)

        # Build cache entry in same format as discovery flow
        artists = spotify_track.get('artists', [])
        album_raw = spotify_track.get('album', '')
        album_obj = album_raw if isinstance(album_raw, dict) else {'name': album_raw or ''}
        image_url = spotify_track.get('image_url', '')
        if not image_url and isinstance(album_raw, dict):
            images = album_raw.get('images', [])
            image_url = images[0].get('url', '') if images else ''

        matched_data = {
            'id': spotify_track.get('id', ''),
            'name': spotify_track.get('name', ''),
            'artists': [{'name': a} if isinstance(a, str) else a for a in artists],
            'album': album_obj,
            'duration_ms': spotify_track.get('duration_ms', 0),
            'image_url': image_url,
            'source': _picked_source(spotify_track),
        }

        # Save to discovery cache. keyed by the ACTIVE discovery source like
        # the fix endpoint and the lookup, or a deezer user's rematch was
        # saved under 'spotify' and never read back (#1565).
        normalized_title = _matching_engine().normalize_string(original_title) if original_title else ''
        normalized_artist = _matching_engine().normalize_string(original_artist) if original_artist else ''
        database.save_discovery_cache_match(
            normalized_title=normalized_title,
            normalized_artist=normalized_artist,
            provider=_get_active_discovery_source(),
            confidence=1.0,
            matched_data=matched_data,
            original_title=original_title,
            original_artist=original_artist,
        )

        return jsonify({"success": True, "action": "rematched", "name": spotify_track.get('name', '')})
    except Exception as e:
        logger.error(f"Error in discovery pool rematch: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/<int:playlist_id>/prepare-discovery', methods=['POST'])
@requires("music.access")
def prepare_mirrored_discovery(playlist_id):
    """Register a mirrored playlist into youtube_playlist_states so the YouTube discovery pipeline can run."""
    try:
        database = get_database()
        profile_id = _mirror_scope_profile_id()
        playlist = _owned_mirrored_playlist(database, playlist_id)
        if not playlist:
            return jsonify({"error": "Playlist not found"}), 404

        tracks_data = database.get_mirrored_playlist_tracks(playlist_id, profile_id=profile_id)
        url_hash = f"mirrored_{playlist_id}"

        # Build track list in the format the YouTube discovery worker expects
        tracks = []
        for t in tracks_data:
            # Parse extra_data if present
            extra = None
            if t.get('extra_data'):
                try:
                    extra = json.loads(t['extra_data']) if isinstance(t['extra_data'], str) else t['extra_data']
                except (json.JSONDecodeError, TypeError):
                    pass
            tracks.append({
                'id': t.get('source_track_id') or f"mirrored_{t['id']}",
                'db_track_id': t['id'],
                'name': t['track_name'],
                'artists': [t['artist_name']],
                'album': t.get('album_name', ''),
                'duration_ms': t.get('duration_ms', 0),
                'extra_data': extra,
            })

        # Determine current active metadata source for provider-mismatch detection
        _current_provider = _get_active_discovery_source()
        _use_spotify = (_current_provider == 'spotify') and _spotify_client() and _spotify_client().is_spotify_authenticated()

        # Check for cached discovery results in extra_data
        pre_discovered_results = []
        pre_discovered_count = 0
        has_pending = False

        from core.discovery.manual_match import is_drifted_for_redo

        for idx, track in enumerate(tracks):
            extra = track.get('extra_data')
            if extra and extra.get('discovered'):
                cached_provider = extra.get('provider', 'spotify')

                # See core.discovery.manual_match.is_drifted_for_redo —
                # provider-drift triggers re-discovery so the active source's
                # IDs / artwork take effect, but manual matches are exempt:
                # re-running would overwrite the user's deliberate pick with
                # whatever auto-search ranks first. Pre-fix, every Playlist
                # Pipeline run clobbered manual fixes for exactly this reason.
                if is_drifted_for_redo(extra, _current_provider):
                    has_pending = True
                    dur = track.get('duration_ms', 0)
                    pre_discovered_results.append({
                        'index': idx,
                        'yt_track': track['name'],
                        'yt_artist': track['artists'][0] if track['artists'] else 'Unknown',
                        'status': 'Provider changed',
                        'status_class': 'not-found',
                        'spotify_track': '',
                        'spotify_artist': '',
                        'spotify_album': '',
                        'duration': f"{int(dur) // 60000}:{(int(dur) % 60000) // 1000:02d}" if dur else '0:00',
                        'confidence': 0,
                    })
                    continue

                # Previously found match — provider matches current source
                matched = extra.get('matched_data', {})
                artists_raw = matched.get('artists', [])
                if artists_raw and isinstance(artists_raw[0], dict):
                    artist_str = ', '.join(a.get('name', '') for a in artists_raw)
                else:
                    artist_str = ', '.join(str(a) for a in artists_raw) if artists_raw else ''
                album_raw = matched.get('album', '')
                album_str = album_raw.get('name', '') if isinstance(album_raw, dict) else (str(album_raw) if album_raw else '')
                dur = track.get('duration_ms', 0)
                result = {
                    'index': idx,
                    'yt_track': track['name'],
                    'yt_artist': track['artists'][0] if track['artists'] else 'Unknown',
                    'status': 'Found',
                    'status_class': 'found',
                    'spotify_track': matched.get('name', ''),
                    'spotify_artist': artist_str,
                    'spotify_album': album_str,
                    'duration': f"{int(dur) // 60000}:{(int(dur) % 60000) // 1000:02d}" if dur else '0:00',
                    'discovery_source': extra.get('provider', 'spotify'),
                    'confidence': extra.get('confidence', 0),
                    'matched_data': matched,
                    'spotify_data': matched,
                }
                for why in ('manual_match', 'exact_upload'):    # neither is looked up again
                    if extra.get(why):
                        result[why] = True
                pre_discovered_results.append(result)
                pre_discovered_count += 1
            elif extra and extra.get('discovery_attempted'):
                # Previously attempted but not found — also retry if provider changed
                cached_provider = extra.get('provider', 'spotify')
                if cached_provider != _current_provider:
                    has_pending = True
                dur = track.get('duration_ms', 0)
                pre_discovered_results.append({
                    'index': idx,
                    'yt_track': track['name'],
                    'yt_artist': track['artists'][0] if track['artists'] else 'Unknown',
                    'status': 'Provider changed' if cached_provider != _current_provider else 'Not Found',
                    'status_class': 'not-found',
                    'spotify_track': '',
                    'spotify_artist': '',
                    'spotify_album': '',
                    'duration': f"{int(dur) // 60000}:{(int(dur) % 60000) // 1000:02d}" if dur else '0:00',
                    'discovery_source': cached_provider,
                    'confidence': 0,
                })
            elif not extra or (not extra.get('discovered') and not extra.get('discovery_attempted')):
                # New track — no discovery data yet
                has_pending = True
                dur = track.get('duration_ms', 0)
                pre_discovered_results.append({
                    'index': idx,
                    'yt_track': track['name'],
                    'yt_artist': track['artists'][0] if track['artists'] else 'Unknown',
                    'status': '🆕 Pending',
                    'status_class': 'not-found',
                    'spotify_track': '',
                    'spotify_artist': '',
                    'spotify_album': '',
                    'duration': f"{int(dur) // 60000}:{(int(dur) % 60000) // 1000:02d}" if dur else '0:00',
                    'confidence': 0,
                })

        # Treat as cached when at least one track has a non-drifted cached
        # discovery — same predicate the per-track loop above uses (inverse
        # polarity), so a future field change only has to land in
        # core.discovery.manual_match.is_drifted_for_redo.
        has_cached = any(
            t.get('extra_data') and
            (t['extra_data'].get('discovered') or t['extra_data'].get('discovery_attempted')) and
            not is_drifted_for_redo(t['extra_data'], _current_provider)
            for t in tracks
        )

        playlist_data = {
            'id': url_hash,
            'name': playlist['name'],
            'tracks': tracks,
            'track_count': len(tracks),
            'url': f"mirrored://{playlist['source']}/{playlist['source_playlist_id']}",
            'source': playlist['source']
        }
        # what the source skipped when it was mirrored, for the identify window (#1613)
        skipped = playlist.get('source_skipped') or {}
        playlist_data['skipped_videos'] = skipped.get('videos', 0)
        playlist_data['unavailable_tracks'] = skipped.get('unavailable', 0)

        youtube_playlist_states[url_hash] = {
            'playlist': playlist_data,
            'phase': 'discovered' if has_cached else 'fresh',
            'discovery_results': pre_discovered_results if has_cached else [],
            'discovery_progress': 100 if has_cached else 0,
            # Start at 0 — the worker counts every track exactly once (cache
            # hits and fresh matches both increment), so pre-seeding with the
            # cached count would double-count (e.g. "365 out of 364").
            'spotify_matches': 0,
            'spotify_total': len(tracks),
            'status': 'complete' if has_cached else 'parsed',
            'url': playlist_data['url'],
            'sync_playlist_id': None,
            'converted_spotify_playlist_id': None,
            'download_process_id': None,
            'created_at': time.time(),
            'last_accessed': time.time(),
            'discovery_future': None,
            'sync_progress': {}
        }

        logger.info(f"Prepared mirrored playlist for discovery: {playlist['name']} ({len(tracks)} tracks, cached={has_cached}, matches={pre_discovered_count})")
        return jsonify({
            "success": True,
            "url_hash": url_hash,
            "from_cache": has_cached,
            "cached_matches": pre_discovered_count,
            "total_tracks": len(tracks),
            "has_pending": has_pending,
        })
    except Exception as e:
        logger.error(f"Error preparing mirrored discovery: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/<int:playlist_id>/retry-failed-discovery', methods=['POST'])
@requires("music.access")
def retry_failed_mirrored_discovery(playlist_id):
    """Re-run discovery only for tracks that failed or are pending in a mirrored playlist."""
    try:
        if not mirrored_playlist_visible(get_database().get_mirrored_playlist(playlist_id)):
            return jsonify({"error": "Playlist not found"}), 404
        url_hash = f"mirrored_{playlist_id}"
        state = youtube_playlist_states.get(url_hash)
        if not state:
            return jsonify({"error": "Discovery state not found. Run discovery first."}), 404

        if state.get('phase') == 'discovering':
            return jsonify({"error": "Discovery already in progress"}), 400

        tracks = state['playlist']['tracks']
        results = state.get('discovery_results', [])

        # Build set of found track indices
        found_indices = set()
        kept_results = []
        for r in results:
            if r.get('status_class') == 'found':
                found_indices.add(r.get('index', -1))
                kept_results.append(r)

        already_found = len(found_indices)
        retry_count = len(tracks) - already_found

        if retry_count == 0:
            return jsonify({"success": True, "retry_count": 0, "already_found": already_found, "message": "All tracks already found"})

        # Flag found tracks to skip, clear flag on others
        for i, track in enumerate(tracks):
            track['skip_discovery'] = (i in found_indices)

        # Keep only found results, remove failed/pending
        state['discovery_results'] = kept_results
        state['phase'] = 'discovering'
        state['status'] = 'discovering'
        state['discovery_progress'] = 0
        # spotify_matches stays at found count (already_found)
        state['spotify_matches'] = already_found

        # Clear discovery_attempted in DB for failed tracks so they're retryable
        try:
            db = get_database()
            for i, track in enumerate(tracks):
                if i not in found_indices:
                    db_track_id = track.get('db_track_id')
                    if db_track_id:
                        db.update_mirrored_track_extra_data(db_track_id, {
                            'discovered': False,
                            'discovery_attempted': False,
                        })
        except Exception as db_err:
            logger.error(f"Error clearing discovery_attempted in DB: {db_err}")

        # Submit worker
        future = youtube_discovery_executor.submit(_run_youtube_discovery_worker, url_hash)
        state['discovery_future'] = future

        logger.error(f"Retrying failed discovery for {url_hash}: {retry_count} tracks to retry, {already_found} already found")
        return jsonify({
            "success": True,
            "retry_count": retry_count,
            "already_found": already_found,
        })
    except Exception as e:
        logger.error(f"Error retrying failed discovery: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/mirrored-playlists/discovery-states', methods=['GET'])
@requires("music.access")
def get_mirrored_discovery_states():
    """Return discovery states for any mirrored playlists that have active/completed discoveries."""
    try:
        states = []
        for url_hash, state in youtube_playlist_states.items():
            if not url_hash.startswith('mirrored_'):
                continue
            states.append({
                'url_hash': url_hash,
                'playlist_id': int(url_hash.replace('mirrored_', '')),
                'playlist': state['playlist'],
                'phase': state['phase'],
                'status': state.get('status', ''),
                'discovery_progress': state.get('discovery_progress', 0),
                'spotify_matches': state.get('spotify_matches', 0),
                'spotify_total': state.get('spotify_total', 0),
                'discovery_results': state.get('discovery_results', []),
                'converted_spotify_playlist_id': state.get('converted_spotify_playlist_id'),
                'download_process_id': state.get('download_process_id'),
            })
        return jsonify({"states": states})
    except Exception as e:
        logger.error(f"Error getting mirrored discovery states: {e}")
        return jsonify({"error": str(e)}), 500
