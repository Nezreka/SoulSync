"""Automation handler: ``refresh_mirrored`` action.

Re-pulls track lists from each mirrored playlist's source via the
unified ``PlaylistSourceRegistry`` (Phase 1 of the Discover-to-Sync
unification). The pre-extraction handler had ~190 lines of per-source
if/elif branches; this version delegates to the adapter for each
source, leaving the handler responsible only for:

- filtering mirrors that can't be refreshed (``file``, user playlists, a
  beatport mirror that isn't a live list),
- extracting upstream URLs from the stored ``description`` for URL-
  backed sources (``spotify_public``, ``youtube``, ``itunes_link``),
- the Spotify-public → authenticated-Spotify fallback (uses the
  ``spotify`` adapter when the user is signed in so the mirror keeps
  album art),
- a source that's gone, private or signed out: said once, kept on the
  playlist for the card, and not asked again every run,
- preserving existing per-track ``extra_data`` on tracks that survive
  the refresh, and
- emitting the ``playlist_changed`` automation event when the track
  set actually shifts.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from core.automation.deps import AutomationDeps
from core.profile_context import get_background_profile
from core.playlists.source_refs import URL_BACKED_SOURCES, require_refresh_url
from core.playlists.sources import PlaylistDetail, to_mirror_track_dict
from core.personalized import recipe_playlist
from core.playlists import auto_identify, smart, source_state
from core.playlists.sources.plugin import ref_of
from core.playlists.user_playlists import has_upstream
from core.playlists.sources.base import (
    SOURCE_PLUGIN,
    SOURCE_SPOTIFY,
    SOURCE_SPOTIFY_PUBLIC,
    SOURCE_TIDAL,
)


# Sources that store the upstream URL in ``description`` (because their
# ``source_playlist_id`` is a deterministic hash, not the native ID).
# The refresh path has to recover the URL before calling the adapter.
# itunes_link was missing, so it got the hash and never refreshed (#2147).
_URL_BACKED_SOURCES = URL_BACKED_SOURCES

# the readers with no rate limiter of their own: the public spotify page
# and its anonymous api, youtube and youtube music, an apple music link,
# beatport. the daily refresh of every mirror (#2308) leaves this many
# seconds between two reads of the same one. spotify signed in, deezer and
# tidal limit themselves (429 back-off included) and get no extra wait
_PACE_SECONDS = {
    "spotify_public": 3.0, "youtube": 3.0, "ytmusic": 3.0,
    "itunes_link": 2.0, "beatport": 2.0,
}
_sleep = time.sleep          # a seam for the tests
_clock = time.monotonic


def auto_refresh_mirrored(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    """Refresh mirrored playlist(s) from source.

    Returns ``{'status': 'completed', 'refreshed': '<int>',
    'errors': '<int>'}`` on success (counts stringified to match the
    automation engine's stat-rendering convention).
    """
    db = deps.get_database()
    playlist_id = config.get('playlist_id')
    refresh_all = config.get('all', False)
    auto_id = config.get('_automation_id')
    # Pipeline runs (``run_mirrored_playlist_pipeline``) set this flag
    # because Phase 2 of the pipeline already runs the playlist
    # discovery worker — the same matching engine ``_maybe_discover``
    # would call here. Running both means LB tracks discover twice
    # AND the refresh-side discovery blocks 5+ minutes with no
    # progress emission, leaving the UI stuck on "Refreshing:" until
    # the loop returns. Standalone callers (Sync page, registration
    # action) leave it False so LB tracks still get matched_data on
    # refresh.
    skip_discovery = bool(config.get('skip_discovery', False))

    if refresh_all and config.get('all_profiles'):
        from core.playlists.all_profiles import all_profiles_owner, profile_groups
        owner = all_profiles_owner(db, config)
        if owner is not None:
            return _refresh_every_profile(
                profile_groups(db, owner, auto_id), db, deps, auto_id, skip_discovery)
        deps.update_progress(
            auto_id,
            log_line="Every profile is for an admin's automation: refreshing this owner's playlists only",
            log_type='skip',
        )

    if config.get('playlist_ids'):
        # one profile's share of an all-profiles pipeline run (#2378)
        scope = config.get('profile_id')
        playlists = []
        for pid in config['playlist_ids']:
            p = (db.get_mirrored_playlist(int(pid), profile_id=int(scope)) if scope
                 else db.get_mirrored_playlist(int(pid)))
            if p:
                playlists.append(p)
    elif refresh_all:
        # the playlists-page pipeline passes profile_id; automations don't, so
        # use the profile the engine is running this as (the owner), not admin
        owner = config.get('profile_id') or get_background_profile()
        playlists = db.get_mirrored_playlists(int(owner)) if owner else db.get_mirrored_playlists()
    elif playlist_id:
        p = db.get_mirrored_playlist(int(playlist_id))
        playlists = [p] if p else []
    else:
        return {'status': 'error', 'reason': 'No playlist specified'}

    # a click on Refresh asks now, whatever the last runs found
    refreshed, errors = _refresh_playlists(playlists, db, deps, auto_id, skip_discovery,
                                           look_now=bool(config.get('user_initiated')))
    # the pipeline puts these in its result, so a run that refreshed nothing
    # doesn't read as a clean one (#2147)
    return {'status': 'completed', 'refreshed': str(refreshed), 'errors': str(len(errors)),
            '_error_messages': errors}


def _refresh_every_profile(
    groups: List[Dict[str, Any]],
    db: Any,
    deps: AutomationDeps,
    auto_id: Optional[str],
    skip_discovery: bool,
) -> Dict[str, Any]:
    """Refresh each profile's mirrors as that profile (#2378): a private
    Spotify or Tidal playlist is read with its owner's login, not the
    admin's. Skipped profiles and left-out playlists are logged by name."""
    from core.profile_context import reset_background_profile, set_background_profile

    refreshed = 0
    errors: List[str] = []
    lines: List[str] = []
    for group in groups:
        name = group['name']
        if group.get('skipped'):
            deps.update_progress(auto_id, log_line=f"{name}: skipped, {group['skipped']}",
                                 log_type='skip')
            lines.append(f"{name}: skipped, {group['skipped']}")
            continue
        for pl_name, reason in group.get('left_out') or []:
            deps.update_progress(auto_id, log_line=f'{name}: left out "{pl_name}", {reason}',
                                 log_type='skip')
        left_out = len(group.get('left_out') or [])
        tail = f", {left_out} left out" if left_out else ''
        token = set_background_profile(group['profile_id'])
        try:
            done, failed = _refresh_playlists(group['playlists'], db, deps, auto_id, skip_discovery)
        except Exception as e:  # noqa: BLE001 - one profile never stops the next
            done, failed = 0, [str(e)]
        finally:
            reset_background_profile(token)
        refreshed += done
        errors.extend(f'{name}: {msg}' for msg in failed)
        lines.append(f"{name}: {done} refreshed" + (f", {len(failed)} failed" if failed else '') + tail)
    summary = '; '.join(lines)
    deps.update_progress(
        auto_id,
        log_line=f'Every profile: {summary}',
        log_type='error' if errors else 'success',
    )
    return {'status': 'completed', 'refreshed': str(refreshed), 'errors': str(len(errors)),
            'profiles': summary, '_error_messages': errors}


def _refresh_playlists(
    playlists: List[Dict[str, Any]],
    db: Any,
    deps: AutomationDeps,
    auto_id: Optional[str],
    skip_discovery: bool,
    look_now: bool = False,
) -> tuple:
    """Refresh these mirrors; returns (refreshed count, error messages)."""
    # Filter out mirrors that can't be refreshed (nothing upstream to pull).
    playlists = [pl for pl in playlists if has_upstream(pl)]

    refreshed = 0
    errors: List[str] = []
    last_read: Dict[str, float] = {}
    missing = _MissingSources(playlists, db, deps, auto_id, errors, look_now)
    for idx, pl in enumerate(playlists):
        try:
            source = pl.get('source', '')
            source_id = pl.get('source_playlist_id', '')
            if missing.leaves_out(pl):
                continue
            _pace(source, last_read)
            deps.update_progress(
                auto_id,
                progress=(idx / max(1, len(playlists))) * 100,
                phase=f'Refreshing: "{pl.get("name", "")}"',
                current_item=pl.get('name', ''),
            )

            if smart.is_smart(pl):
                refreshed += _refill(smart.refresh, pl, db, deps, auto_id, errors)
                continue
            if recipe_playlist.recipe_of(pl):
                refreshed += _refill(recipe_playlist.refresh, pl, db, deps, auto_id, errors)
                continue

            with source_state.watch() as heard:
                detail = _fetch_detail(source, source_id, pl, deps, auto_id)
            if detail is None and missing.keeps(pl, heard.get('kind')):
                continue
            if detail is None:
                # _fetch_detail already logged the specific failure;
                # mark the playlist as a generic refresh error so the
                # automation result tally matches the legacy handler.
                errors.append(f"{pl.get('name', '?')}: no tracks returned from source")
                deps.update_progress(
                    auto_id,
                    log_line=f'Refresh failed: "{pl.get("name", "")}" - no tracks returned from source',
                    log_type='error',
                )
                continue

            # the songs that didn't load would leave the mirror, with their
            # matches, and come back as new ones the next time
            if detail.incomplete:
                raise ValueError("only part of it loaded, so your songs were kept. it's read again next time")

            # Sources that return MB-metadata-only tracks (LB, Last.fm)
            # mark them ``needs_discovery=True``. Hand them to the
            # adapter's matcher so the resulting mirror rows carry
            # provider IDs + matched_data, ready for the sync pipeline.
            #
            # Pipeline runs skip this because Phase 2's discovery
            # worker handles it with proper progress emission — see
            # ``skip_discovery`` resolution at the top of this fn.
            detail_tracks = (
                detail.tracks if skip_discovery
                else _maybe_discover(detail.tracks, source, deps)
            )

            tracks = [to_mirror_track_dict(t) for t in detail_tracks]
            # a source that reports skips (tidal) sets the key, the rest leave the stored counts alone
            meta_extra = getattr(detail.meta, 'extra', None) or {}
            mirror_kwargs = (
                {'source_skipped': meta_extra['source_skipped']}
                if 'source_skipped' in meta_extra else {}
            )
            # #2279: the source's current poster. a custom cover on the row
            # stays put (the upsert keeps it), the original behind it updates
            meta_image = getattr(detail.meta, 'image_url', None)
            if meta_image:
                mirror_kwargs['source_image_url'] = meta_image
            refreshed += _commit_refresh(
                pl, source, source_id, tracks, db, deps, auto_id, mirror_kwargs,
                identify=not skip_discovery,
            )
        except _SkipPlaylist:
            # Source-specific soft-skip (e.g. Tidal not authenticated).
            # Logging was already emitted; do not count as error.
            continue
        except Exception as e:
            errors.append(f"{pl.get('name', '?')}: {str(e)}")
            deps.update_progress(
                auto_id,
                log_line=f'Error: {pl.get("name", "?")} — {str(e)}',
                log_type='error',
            )
    return refreshed, errors


class _MissingSources:
    """the playlists of one run whose own service won't hand them over.

    each is told once and kept on its row for the card. a gone one rests for
    days instead of failing every run, and an account that's signed out is one
    line for all its playlists. their songs stay either way."""

    def __init__(self, playlists: List[Dict[str, Any]], db: Any, deps: AutomationDeps,
                 auto_id: Optional[str], errors: List[str], look_now: bool):
        self._playlists, self._db, self._deps = playlists, db, deps
        self._auto_id, self._errors, self._look_now = auto_id, errors, look_now
        self._signed_out: set = set()

    def leaves_out(self, pl: Dict[str, Any]) -> bool:
        """nothing to ask this time"""
        source = pl.get('source')
        if source in self._signed_out:
            return self.keeps(pl, source_state.SIGNED_OUT)
        state = pl.get('source_problem')
        if self._look_now or not source_state.resting(state):
            return False
        self._log(f'"{pl.get("name", "")}": {source_state.words(state["kind"], source)["text"]}, '
                  'looking again another day', 'skip')
        return True

    def keeps(self, pl: Dict[str, Any], kind: Optional[str]) -> bool:
        """False when nobody knows why it brought nothing: a plain failed read"""
        source = pl.get('source')
        if source not in source_state.NAMES:
            return False
        if not kind:
            adapter = self._deps.playlist_source_registry and \
                self._deps.playlist_source_registry.get_source(source)
            if not adapter or not adapter.needs_sign_in():
                return False
            kind = source_state.SIGNED_OUT
        old = pl.get('source_problem') or {}
        new = old.get('kind') != kind
        try:
            self._db.set_mirrored_playlist_source_problem(pl['id'], source_state.looked(old, kind))
        except Exception as exc:  # noqa: BLE001 - the run goes on, only the card won't know
            self._deps.logger.debug(f"source problem of {pl.get('id')} not kept: {exc}")
        name, text = pl.get('name', ''), source_state.words(kind, source)['text']
        if kind == source_state.SIGNED_OUT:
            self._tell_signed_out(source, text)
            if self._look_now:
                self._errors.append(f'{name}: {text}')
        elif new or self._look_now:
            self._errors.append(f'{name}: {text}')
            self._log(f'"{name}": {text}. Its songs stay', 'error')
            if new:
                _tell(text, f'"{name}" keeps its songs')
        else:
            self._log(f'"{name}": still {text[0].lower()}{text[1:]}', 'skip')
        return True

    def _tell_signed_out(self, source: str, text: str) -> None:
        if source in self._signed_out:
            return
        self._signed_out.add(source)
        mine = [p for p in self._playlists if p.get('source') == source]
        which = f'"{mine[0].get("name", "")}"' if len(mine) == 1 else f'{len(mine)} playlists'
        self._log(f"{text}: {which} can't be refreshed until then",
                  'error' if self._look_now else 'skip')
        if not any((p.get('source_problem') or {}).get('kind') == source_state.SIGNED_OUT for p in mine):
            _tell(text, f"{which} can't be refreshed until then")

    def _log(self, line: str, kind: str) -> None:
        self._deps.update_progress(self._auto_id, log_line=line, log_type=kind)


def _tell(title: str, text: str) -> None:
    from core.runtime_state import add_activity_item
    add_activity_item('', title, text)


def _refill(refresh, pl: Dict[str, Any], db: Any, deps: AutomationDeps, auto_id: Optional[str],
            errors: List[str]) -> int:
    """one that fills itself: a smart playlist by its rules, a kept mix by its
    recipe. nothing upstream is read, and no song fitting a smart playlist any
    more is an empty playlist, not a failed read"""
    name = pl.get('name', '')
    got = refresh(db, pl)
    if got.get('waiting') is not None:
        deps.update_progress(auto_id, log_line=f'"{name}": waiting, your library is still being read', log_type='skip')
        return 0
    if got.get('problem'):
        errors.append(f"{name}: {got['problem']}")
        deps.update_progress(auto_id, log_line=f'"{name}": {got["problem"]}', log_type='error')
        return 0
    said = (f"{got['added']} in, {got['removed']} out" if got['changed'] else 'no change') + f" ({got['count']} songs)"
    deps.update_progress(auto_id, log_line=f'"{name}": {said}', log_type='success')
    return 1


def _pace(source: str, last_read: Dict[str, float]) -> None:
    """wait out _PACE_SECONDS since this run last read from ``source``"""
    gap = _PACE_SECONDS.get(str(source or ""))
    if gap:
        since = _clock() - last_read.get(source, float("-inf"))
        if since < gap:
            _sleep(gap - since)
        last_read[source] = _clock()


def _maybe_discover(
    tracks: List[Any],
    source: str,
    deps: AutomationDeps,
) -> List[Any]:
    """Run the adapter's ``discover_tracks`` when any track needs it.

    Most sources are no-ops here (their tracks have provider IDs
    already). LB / Last.fm are the ones that actually do work."""
    if not tracks:
        return tracks
    if not any(getattr(t, "needs_discovery", False) for t in tracks):
        return tracks
    registry = deps.playlist_source_registry
    if registry is None:
        return tracks
    adapter = registry.get_source(source)
    if adapter is None:
        return tracks
    try:
        return adapter.discover_tracks(tracks)
    except Exception as exc:
        deps.logger.warning(f"{source} discover_tracks failed: {exc}")
        return tracks


class _SkipPlaylist(Exception):
    """Internal sentinel: source-specific soft-skip (e.g. not authed).

    The per-playlist loop catches it specifically so the skip isn't
    counted in the error tally — matches the pre-extraction behavior
    where ``continue`` was used inline."""


def _fetch_detail(
    source: str,
    source_id: str,
    pl: Dict[str, Any],
    deps: AutomationDeps,
    auto_id: Optional[str],
) -> Optional[PlaylistDetail]:
    """Resolve the playlist's tracks through the registry.

    Handler-level branches (URL extraction, Spotify-public→authed
    fallback, Tidal not-authed skip) live here; everything else
    delegates to the adapter."""
    registry = deps.playlist_source_registry
    if registry is None:
        return None

    # For request lists, use upstream_playlist_id if available,
    # or strip the _req_ suffix from source_id so the upstream adapter
    # resolves the actual upstream collection/playlist.
    playlist_input = pl.get('upstream_playlist_id') or source_id
    if pl.get('is_request_list') or '_req_' in str(playlist_input):
        import re
        playlist_input = re.sub(r'_req_[a-f0-9]+$', '', str(playlist_input))

    # URL-backed sources: pull the upstream URL out of `description`.
    if source in _URL_BACKED_SOURCES:
        # ``require_refresh_url`` raises ValueError on missing URL.
        # The outer try/except in the loop catches it and reports as
        # an error — matching the pre-extraction behavior.
        playlist_input = require_refresh_url(
            source, pl.get('description', ''), pl.get('name', '')
        )

    if source == SOURCE_PLUGIN:
        playlist_input = ref_of(pl.get('profile_id'), playlist_input)

    # Spotify-public refresh: prefer the authenticated Spotify API
    # when the user is signed in. Better album art, matches the
    # pre-extraction handler. Falls through to the public scraper on
    # auth failure or non-playlist URL types (e.g. album URLs).
    if source == SOURCE_SPOTIFY_PUBLIC:
        detail = _try_spotify_authed_for_public(playlist_input, deps)
        if detail is not None:
            return detail
        source_state.forget()  # the public page may still have it

    # Tidal not-authed: soft-skip with a 'skip' log line, not an error.
    if source == SOURCE_TIDAL:
        tidal_source = registry.get_source(SOURCE_TIDAL)
        if tidal_source is not None and tidal_source.needs_sign_in():
            source_state.note(source_state.SIGNED_OUT)
            return None
        if tidal_source is None or not tidal_source.is_authenticated():
            deps.logger.warning(
                f"Tidal not authenticated — skipping refresh for '{pl.get('name', '')}'"
            )
            deps.update_progress(
                auto_id,
                log_line=f'Skipped "{pl.get("name", "")}" — Tidal not authenticated',
                log_type='skip',
            )
            raise _SkipPlaylist

    adapter = registry.get_source(source)
    if adapter is None:
        return None
    try:
        return adapter.refresh_playlist(playlist_input)
    except Exception as exc:
        deps.logger.warning(
            f"{source} playlist refresh failed for {playlist_input}: {exc}"
        )
        return None


def _try_spotify_authed_for_public(
    spotify_url: str, deps: AutomationDeps
) -> Optional[PlaylistDetail]:
    """Best-effort: use the authenticated Spotify adapter on a public URL.

    Returns ``None`` to signal "fall through to the public-scraper
    adapter" — never raises. Only applies to ``playlist``-type URLs;
    album URLs fall through unconditionally."""
    if not spotify_url:
        return None
    spotify_client = deps.spotify_client
    if spotify_client is None or not spotify_client.is_spotify_authenticated():
        return None
    try:
        from core.spotify_public_scraper import parse_spotify_url
        parsed = parse_spotify_url(spotify_url)
    except Exception:
        return None
    if not parsed or parsed.get('type') != 'playlist':
        return None
    adapter = deps.playlist_source_registry.get_source(SOURCE_SPOTIFY)
    if adapter is None:
        return None
    try:
        return adapter.refresh_playlist(parsed['id'])
    except Exception as exc:
        deps.logger.debug(f"Spotify authed fallback for public mirror failed: {exc}")
        return None


def _keeps_its_match(track: Dict[str, Any], old: Any) -> bool:
    """the song's match from before stays, and what the source says now goes:
    when you picked it by hand, or when the source has only a spotify id to
    start looking from. both used to be lost on every refresh"""
    if 'extra_data' not in track:
        return True

    def read(extra):
        try:
            extra = json.loads(extra) if isinstance(extra, str) else extra
        except ValueError:
            extra = None
        return extra if isinstance(extra, dict) else {}
    new = read(track['extra_data'])
    hint = 'spotify_hint' in new and not new.get('discovered') and set(new) <= {'discovered', 'spotify_hint'}
    return hint or bool(read(old).get('manual_match'))


def _commit_refresh(
    pl: Dict[str, Any],
    source: str,
    source_id: str,
    tracks: List[Dict[str, Any]],
    db: Any,
    deps: AutomationDeps,
    auto_id: Optional[str],
    mirror_kwargs: Optional[Dict[str, Any]] = None,
    identify: bool = True,
) -> int:
    """Persist the refreshed track list + emit playlist_changed when delta.

    New tracks get a quiet background identify, the same one My Playlists
    use (core/playlists/auto_identify), so a mirror is ready to sync after
    every refresh. Pipeline runs pass ``identify=False``: their own
    discovery phase does it next.

    Returns 1 when a refresh successfully landed, 0 otherwise. The
    caller is responsible for incrementing the running tally."""
    old_tracks = db.get_mirrored_playlist_tracks(pl['id']) if pl.get('id') else []
    old_ids = {t.get('source_track_id') for t in old_tracks if t.get('source_track_id')}
    new_ids = {t.get('source_track_id') for t in tracks if t.get('source_track_id')}

    # #1656's rule, for refreshes too: an empty list over a mirror with songs
    # is what a failed read looks like. keep the songs, count it as an error
    if old_tracks and not tracks:
        raise ValueError(
            f"the source came back empty, so your {len(old_tracks)} songs were kept. "
            "if the playlist really is empty, delete the mirror and add it again"
        )

    # Preserve existing extra_data (matched_data + discovery state)
    # for tracks that still exist in the refreshed snapshot, unless
    # the adapter already provided fresh extra_data for that track.
    old_extra_map = (
        db.get_mirrored_tracks_extra_data_map(pl['id']) if pl.get('id') else {}
    )
    for t in tracks:
        sid = t.get('source_track_id', '')
        if sid and sid in old_extra_map and _keeps_its_match(t, old_extra_map[sid]):
            t['extra_data'] = old_extra_map[sid]

    saved_id = db.mirror_playlist(
        source=source,
        source_playlist_id=source_id,
        name=pl['name'],
        tracks=tracks,
        profile_id=pl.get('profile_id', 1),
        description=pl.get('description'),
        owner=pl.get('owner'),
        image_url=(mirror_kwargs or {}).get('source_image_url') or pl.get('image_url'),
        **({'refill_of': pl['id']} if pl.get('id') else {}),
        **(mirror_kwargs or {}),
    )
    if saved_id is None and pl.get('id') and not db.get_mirrored_playlist(pl['id']):
        return 0        # deleted while its source was read: it stays deleted
    if identify and saved_id:
        auto_identify.request_if_unmatched(saved_id, tracks)

    # Membership just changed — if this playlist is organize-by-playlist, rebuild
    # its folder (with prune) so a track that LEFT the playlist has its symlink
    # cleaned up now. Gated to organized playlists, non-fatal — never disturbs
    # the refresh. (Additions are handled by the post-download reconcile.)
    try:
        from core.playlists.materialize_service import rebuild_mirrored_playlist_if_organized
        rebuild_mirrored_playlist_if_organized(
            db, deps.config_manager, pl.get('id'), profile_id=pl.get('profile_id', 1)
        )
    except Exception as _mat_err:
        deps.logger.debug(f"[Playlist Folder] mirror-refresh cleanup skipped: {_mat_err}")

    if old_ids != new_ids:
        added = len(new_ids - old_ids)
        removed = len(old_ids - new_ids)
        deps.logger.info(
            f"[AUTOMATION] Playlist changed: '{pl.get('name', '')}' — "
            f"{added} added, {removed} removed (old={len(old_ids)}, new={len(new_ids)})"
        )
        deps.update_progress(
            auto_id,
            log_line=f'"{pl.get("name", "")}" — {added} added, {removed} removed',
            log_type='success',
        )
        try:
            if deps.engine:
                from core.automation.owners import owned
                # the mirror's owner (a system refresh walks everyone's)
                deps.engine.emit('playlist_changed', owned({
                    'playlist_name': pl.get('name', ''),
                    'playlist_id': str(pl.get('id', '')),
                    'old_count': str(len(old_ids)),
                    'new_count': str(len(new_ids)),
                    'added': str(added),
                    'removed': str(removed),
                }, pl.get('profile_id') or 1))
        except Exception as e:
            deps.logger.debug("playlist_synced automation emit failed: %s", e)
    else:
        deps.logger.warning(
            f"[AUTOMATION] No changes: '{pl.get('name', '')}' (tracks={len(old_ids)})"
        )
        deps.update_progress(
            auto_id,
            log_line=f'No changes: "{pl.get("name", "")}"',
            log_type='skip',
        )

    return 1
