"""Background worker for mirrored playlist track discovery.

`run_playlist_discovery_worker(playlists, automation_id, deps)` is the
function the automation engine schedules to enrich undiscovered mirrored
playlist tracks with Spotify (preferred) or iTunes (fallback) metadata:

1. Pause enrichment workers and pre-compute total track count for the
   automation progress card.
2. For each playlist:
   - Fast pre-scan separates already-discovered tracks (skipped, unless
     incomplete metadata or a Wing It stub) from undiscovered ones.
   - For each undiscovered track:
     - Cancellation gate.
     - Discovery cache lookup (with artist validation).
     - matching_engine search-query generation, then Spotify/iTunes
       search + scoring across queries.
     - Extended search fallback (limit=50) if no high-confidence match.
     - On match → enrich album from metadata cache, build matched_data,
       store in track.extra_data, save discovery cache entry.
     - On miss → Wing It stub stored as 'wing_it_fallback' provider.
3. After all playlists: emit `discovery_completed` event when at least
   one new track was discovered, mark automation progress 'finished'.
4. On error → automation progress 'error', traceback printed.
5. Finally: resume enrichment workers.

Lifted verbatim from web_server.py. Wide dependency surface (Spotify
and iTunes clients, matching engine, discovery helpers, DB access,
automation engine, cancellation set) all injected via
`PlaylistDiscoveryDeps`.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from core.discovery.canonical import canonical_best_score
from core.discovery.manual_match import should_rediscover

from core.discovery.album_pref import (
    ALBUM_BONUS,
    album_query,
    album_rank,
    best_with_album,
    cached_match_fits_album,
)

logger = logging.getLogger(__name__)


def _matched_primary_artist(matched_data) -> str:
    """The match's primary artist name, or ''. matched_data carries artists
    as [{'name': ...}] (built here) or [str] (older cache rows)."""
    try:
        artists = (matched_data or {}).get('artists') or []
        first = artists[0] if artists else None
        if isinstance(first, dict):
            return str(first.get('name') or '').strip()
        return str(first or '').strip()
    except Exception:
        return ''


# Moved to core.discovery.canonical so the YouTube worker can share it rather
# than grow a second copy (#785 introduced it here). Kept under the old private
# name because this module's callers and tests reference it.
_canonical_best_score = canonical_best_score


@dataclass
class PlaylistDiscoveryDeps:
    """Bundle of cross-cutting deps the playlist discovery worker needs."""
    spotify_client: Any
    matching_engine: Any
    automation_engine: Any
    playlist_discovery_cancelled: set
    pause_enrichment_workers: Callable[[str], dict]
    resume_enrichment_workers: Callable[[dict, str], None]
    get_active_discovery_source: Callable[[], str]
    get_metadata_fallback_client: Callable[[], Any]
    get_metadata_fallback_source: Callable[[], str]
    update_automation_progress: Callable
    get_database: Callable[[], Any]
    get_discovery_cache_key: Callable
    validate_discovery_cache_artist: Callable
    discovery_score_candidates: Callable
    get_metadata_cache: Callable[[], Any]
    build_discovery_wing_it_stub: Callable
    # Resolve alternate spellings of an artist name (see
    # MusicBrainzService.lookup_artist_aliases). Optional — discovery works
    # without it, it just can't rescue an aliased artist.
    lookup_artist_aliases: Callable[[str], list] = None


def run_playlist_discovery_worker(playlists, automation_id=None, deps: PlaylistDiscoveryDeps = None):
    """Background worker that discovers Spotify/iTunes metadata for undiscovered
    mirrored playlist tracks. Stores results in extra_data for use by sync."""
    _ew_state = {}
    try:
        _ew_state = deps.pause_enrichment_workers('mirrored playlist discovery')
        discovery_source = deps.get_active_discovery_source()
        use_spotify = (discovery_source == 'spotify') and deps.spotify_client and deps.spotify_client.is_spotify_authenticated()

        itunes_client_instance = None
        if not use_spotify:
            try:
                itunes_client_instance = deps.get_metadata_fallback_client()
            except Exception:
                logger.warning(f"Neither Spotify nor {deps.get_metadata_fallback_source()} available for discovery")
                deps.update_automation_progress(automation_id, status='error', progress=100,
                                            phase='Error', log_line=f'Neither Spotify nor {deps.get_metadata_fallback_source()} available',
                                            log_type='error')
                return

        total_discovered = 0
        total_failed = 0
        total_skipped = 0
        # S6: Wing It stubs are rows written, not metadata matches — counted
        # separately so counters stay honest. total_discovered keeps meaning
        # "rows written" (matched + wing-it) for progress/event compatibility;
        # total_matched is derived as total_discovered - total_wing_it.
        total_wing_it = 0
        total_tracks = 0
        last_playlist_name = ''

        # Pre-compute grand total for progress tracking
        grand_total = 0
        db_init = deps.get_database()
        for pl in playlists:
            t = db_init.get_mirrored_playlist_tracks(pl['id'])
            if t:
                grand_total += len(t)
        deps.update_automation_progress(automation_id, total=grand_total)

        for pl in playlists:
            pl_id = pl['id']
            pl_name = pl.get('name', '')
            last_playlist_name = pl_name
            source = pl.get('source', '')

            db = deps.get_database()
            tracks = db.get_mirrored_playlist_tracks(pl_id)
            if not tracks:
                continue

            logger.info(f"Starting discovery for playlist '{pl_name}' ({len(tracks)} tracks, using {discovery_source.upper()})")
            deps.update_automation_progress(automation_id, phase=f'Discovering: "{pl_name}"',
                                         log_line=f'Playlist "{pl_name}" — {len(tracks)} tracks ({discovery_source.upper()})', log_type='info')

            # Fast pre-scan: separate already-discovered from undiscovered
            undiscovered_tracks = []
            pl_skipped = 0
            for track in tracks:
                existing_extra = {}
                if track.get('extra_data'):
                    try:
                        existing_extra = json.loads(track['extra_data']) if isinstance(track['extra_data'], str) else track['extra_data']
                    except (json.JSONDecodeError, TypeError):
                        pass
                # `should_rediscover` is the single source of truth for this
                # gate (manual match checked FIRST so a stale Wing It flag can't
                # revert a user's deliberate fix — see its docstring).
                if should_rediscover(existing_extra):
                    undiscovered_tracks.append(track)
                else:
                    pl_skipped += 1
                    total_skipped += 1

            if pl_skipped > 0:
                deps.update_automation_progress(automation_id,
                    log_line=f'{pl_skipped} tracks already discovered — skipped', log_type='skip')

            if not undiscovered_tracks:
                deps.update_automation_progress(automation_id,
                    progress=((total_skipped + total_discovered + total_failed) / max(1, grand_total)) * 100,
                    log_line=f'All {len(tracks)} tracks already discovered', log_type='skip')
                continue

            deps.update_automation_progress(automation_id,
                log_line=f'{len(undiscovered_tracks)} tracks to discover', log_type='info')

            # apple's /lookup takes 50 ids a call: fetch the playlist's ids in
            # one go so each track's direct match below is a cache read (#2377)
            from core.discovery.direct_match import prefetch_direct_matches
            prefetch_direct_matches(
                source, discovery_source, use_spotify,
                [t.get('source_track_id') for t in undiscovered_tracks],
                fallback_client=itunes_client_instance)

            for i, track in enumerate(undiscovered_tracks):
                # Check for cancellation
                if automation_id and automation_id in deps.playlist_discovery_cancelled:
                    deps.playlist_discovery_cancelled.discard(automation_id)
                    logger.warning(f"Playlist discovery cancelled (automation {automation_id})")
                    deps.update_automation_progress(automation_id, status='finished', progress=100,
                                                 phase='Discovery cancelled',
                                                 log_line=f'Cancelled: {total_discovered - total_wing_it} matched, {total_wing_it} wing-it, {total_failed} failed',
                                                 log_type='info')
                    return

                total_tracks += 1
                track_id = track['id']
                track_name = track.get('track_name', '')
                artist_name = track.get('artist_name', '')
                duration_ms = track.get('duration_ms', 0)
                # the album the playlist names is part of which copy it is (#2331)
                source_album = track.get('album_name') or ''

                # same service on both ends (#1566): the mirror already has this
                # track's own id, so fetch it. it runs before the cache because a
                # cached name match may be a stale wrong version, and the id is
                # the track. a failed lookup leaves it empty and the old path runs.
                # a user playlist's track has no service of its own, but often
                # an id anyway: the one its page handed over when it was added,
                # or the one the enrichment workers found for the same song in
                # the library. a synced mirror is just its own source + id.
                from core.discovery.direct_match import direct_source_match
                from core.playlists.track_origin import _extra, origin_ids
                from core.discovery.exact_upload import exact_upload
                direct_track = None
                direct_by = source
                for id_source, id_value in origin_ids(db, source, track).items():
                    direct_track = direct_source_match(
                        id_source, discovery_source, use_spotify, id_value,
                        spotify_client=deps.spotify_client, fallback_client=itunes_client_instance,
                        artist=artist_name)
                    if direct_track:
                        direct_by = id_source
                        break
                if direct_track:
                    logger.info(f"DIRECT [{i+1}/{len(undiscovered_tracks)}]: {track_name} → "
                                f"{getattr(direct_track, 'name', '?')} (by {direct_by} id)")

                # Step 1: Check discovery cache
                cache_key = deps.get_discovery_cache_key(track_name, artist_name)
                try:
                    cached_match = None if direct_track else db.get_discovery_cache_match(
                        cache_key[0], cache_key[1], discovery_source)
                    if (cached_match and deps.validate_discovery_cache_artist(artist_name, cached_match)
                            and cached_match_fits_album(source_album, cached_match)):
                        extra_data = {
                            'discovered': True,
                            'provider': discovery_source,
                            'confidence': cached_match.get('confidence', 0.85),
                            'matched_data': cached_match,
                        }
                        db.update_mirrored_track_extra_data(track_id, extra_data)
                        # Best-effort (see the fresh-match path): raising here
                        # would abort the cache hit and fall through to a fresh
                        # search — a double write for an already-matched track.
                        try:
                            db.adopt_discovered_artist(track_id, _matched_primary_artist(cached_match))
                        except Exception as e:
                            logger.debug("artist adoption failed for track %s: %s", track_id, e)
                        total_discovered += 1
                        logger.info(f"CACHE [{i+1}/{len(undiscovered_tracks)}]: {track_name} → {cached_match.get('name', '?')}")
                        deps.update_automation_progress(automation_id,
                            progress=((total_skipped + total_discovered + total_failed) / max(1, grand_total)) * 100,
                            current_item=track_name,
                            log_line=f'{track_name} → {cached_match.get("name", "?")} (cache)', log_type='success')
                        continue
                except Exception as e:
                    logger.debug("discovery cache lookup failed: %s", e)

                # Step 2: Generate search queries
                try:
                    temp_track = type('TempTrack', (), {
                        'name': track_name,
                        'artists': [artist_name],
                        'album': None
                    })()
                    search_queries = deps.matching_engine.generate_download_queries(temp_track)
                except Exception:
                    search_queries = [f"{artist_name} {track_name}", track_name]

                # #785: file/CSV playlists keep raw "Artist - Title" titles, so the
                # queries above search for the artist prefix too. Also search the
                # canonicalized title so the right candidates are actually returned
                # (the scorer best-of then matches them).
                try:
                    from core.text.source_title import canonical_source_track
                    _cq_title, _cq_artist = canonical_source_track(track_name, artist_name)
                    if (_cq_title, _cq_artist) != (track_name, artist_name):
                        for _q in (f"{_cq_artist} {_cq_title}", _cq_title):
                            if _q not in search_queries:
                                search_queries.append(_q)
                except Exception as _cq_err:
                    logger.debug("canonical search-query add failed: %s", _cq_err)

                # a piece on fifty compilations: ask for the playlist's album
                # first, so its copy is in the results (#2331)
                _aq = album_query(track_name, artist_name, source_album)
                if _aq and _aq not in search_queries:
                    search_queries = [_aq] + list(search_queries)

                # Step 3: Search and score
                best_match = direct_track
                best_confidence = 1.0 if direct_track else 0.0
                best_rank = best_confidence + (ALBUM_BONUS if direct_track else 0.0)
                min_confidence = 0.7

                def _score(rs, _t=track_name, _a=artist_name, _d=duration_ms):
                    return _canonical_best_score(deps, _t, _a, _d, rs)

                # deezer's free text can leave the original out entirely
                # (#1565), so its first query also asks search_song
                from core.metadata.song_search import with_song_first_pass
                _source = with_song_first_pass(itunes_client_instance, track_name, artist_name)

                for search_query in search_queries:
                    if best_confidence >= 0.9:
                        break
                    try:
                        if use_spotify:
                            results = deps.spotify_client.search_tracks(search_query, limit=10)
                        else:
                            results = _source.search_tracks(search_query, limit=10)
                        if not results:
                            continue

                        match, confidence, _ = best_with_album(_score, source_album, results, min_confidence)
                        rank = album_rank(confidence, source_album, match, min_confidence) if match else 0.0

                        if match and rank > best_rank:
                            best_confidence = confidence
                            best_rank = rank
                            best_match = match

                        if best_confidence >= 0.9:
                            break
                    except Exception:
                        continue

                # Extended search fallback
                if not best_match or best_confidence < min_confidence:
                    try:
                        query = f"{artist_name} {track_name}"
                        if use_spotify:
                            extended = deps.spotify_client.search_tracks(query, limit=50)
                        else:
                            # the source's own best song search: field-scoped on
                            # deezer (its free-text skipped studio "Numb"), other
                            # stores on itunes (#1398)
                            from core.metadata.song_search import search_song
                            extended = search_song(itunes_client_instance, track_name, artist_name, limit=50)
                        if extended:
                            match, confidence, _ = best_with_album(_score, source_album, extended, min_confidence)
                            rank = album_rank(confidence, source_album, match, min_confidence) if match else 0.0
                            if match and rank > best_rank:
                                best_confidence = confidence
                                best_rank = rank
                                best_match = match
                    except Exception as e:
                        logger.debug("extended discovery search failed: %s", e)

                # Alias fallback: the source's artist name and the provider's
                # can be different names for the same person, not variations of
                # one string — "mgk" vs "Machine Gun Kelly", "Yorushika" vs
                # "ヨルシカ". No amount of cleaning bridges those, and
                # _discovery_score_candidates enforces a 0.5 artist floor
                # BEFORE it looks at the title, so a perfect title match is
                # discarded and the track becomes a Wing It stub.
                #
                # Runs only after everything else missed, so the common path
                # pays nothing. lookup_artist_aliases is itself cached
                # (library row → musicbrainz_cache → live MB) and caches its
                # misses, so a given artist costs one MB call ever.
                if (not best_match or best_confidence < min_confidence) and deps.lookup_artist_aliases:
                    # File/CSV-imported titles can still carry a raw "Artist -
                    # Title" prefix (see the canonical search-query block
                    # above, #785) — canonicalize once, against the ORIGINAL
                    # artist_name, so an alias query for "mgk - sun to me"
                    # becomes "Machine Gun Kelly sun to me", not
                    # "Machine Gun Kelly mgk - sun to me".
                    alias_track_name = track_name
                    try:
                        from core.text.source_title import canonical_source_track
                        alias_track_name, _ = canonical_source_track(track_name, artist_name)
                    except Exception as e:
                        logger.debug("alias-query canonicalization failed for %r: %s", track_name, e)
                    try:
                        aliases = deps.lookup_artist_aliases(artist_name) or []
                    except Exception as e:
                        logger.debug("artist alias lookup failed for %r: %s", artist_name, e)
                        aliases = []
                    seen_alias = {(artist_name or '').casefold()}
                    for alias in aliases:
                        alias = (alias or '').strip()
                        if not alias or alias.casefold() in seen_alias:
                            continue
                        seen_alias.add(alias.casefold())
                        try:
                            alias_query = f"{alias} {alias_track_name}"
                            if use_spotify:
                                alias_results = deps.spotify_client.search_tracks(alias_query, limit=10)
                            else:
                                alias_results = itunes_client_instance.search_tracks(alias_query, limit=10)
                            if not alias_results:
                                continue
                            # Score with the ALIAS as the source artist — scoring
                            # against the original would re-fail the same floor
                            # that sent us here.
                            match, confidence, _ = deps.discovery_score_candidates(
                                alias_track_name, alias, duration_ms, alias_results
                            )
                            if match and confidence > best_confidence:
                                best_confidence = confidence
                                best_match = match
                                logger.info(
                                    "Alias match: %r resolved via %r (confidence %.2f)",
                                    artist_name, alias, confidence,
                                )
                            if best_confidence >= 0.9:
                                break
                        except Exception as e:
                            logger.debug("alias search failed for %r: %s", alias, e)

                # a track that came with a spotify id gets fetched by it and
                # tried again before it becomes a wing it stub (#1721)
                second = None
                if not best_match or best_confidence < min_confidence:
                    from core.discovery.spotify_second_pass import (
                        SPOTIFY_ID_SOURCES, spotify_second_pass)
                    for id_source, id_value in origin_ids(db, source, track).items():
                        if id_source not in SPOTIFY_ID_SOURCES:
                            continue
                        second = spotify_second_pass(
                            id_source=id_source, source_track_id=id_value,
                            discovery_source=discovery_source, use_spotify=use_spotify,
                            title=track_name, artist=artist_name,
                            primary_client=itunes_client_instance,
                            score_candidates=deps.discovery_score_candidates,
                            spotify_client=deps.spotify_client)
                        if second:
                            best_match = second.track
                            best_confidence = second.confidence
                            break
                match_source = second.provider if second else discovery_source

                # Step 4: Store results
                if best_match and best_confidence >= min_confidence:
                    match_artists = best_match.artists if hasattr(best_match, 'artists') else []
                    match_image = getattr(best_match, 'image_url', None)
                    album_name = best_match.album if hasattr(best_match, 'album') else ''
                    album_obj = {'name': album_name, 'release_date': getattr(best_match, 'release_date', '') or ''}
                    if match_image:
                        album_obj['images'] = [{'url': match_image, 'height': 600, 'width': 600}]

                    # Enrich album data from metadata cache — search_tracks() caches the
                    # raw API response which has full album info (id, images, total_tracks)
                    # that the Track dataclass strips to just a name string
                    track_number = None
                    disc_number = None
                    if second and second.album:
                        # a spotify keep brings its whole album along
                        album_obj = dict(second.album)
                        track_number = second.track_number
                        disc_number = second.disc_number
                    elif hasattr(best_match, 'id') and best_match.id:
                        try:
                            cache = deps.get_metadata_cache()
                            _raw = cache.get_entity(discovery_source if not use_spotify else 'spotify', 'track', best_match.id)
                            if _raw and isinstance(_raw.get('album'), dict):
                                _raw_album = _raw['album']
                                if _raw_album.get('id'):
                                    album_obj['id'] = _raw_album['id']
                                if _raw_album.get('images') and not album_obj.get('images'):
                                    album_obj['images'] = _raw_album['images']
                                if _raw_album.get('total_tracks'):
                                    album_obj['total_tracks'] = _raw_album['total_tracks']
                                if _raw_album.get('album_type'):
                                    album_obj['album_type'] = _raw_album['album_type']
                                if _raw_album.get('release_date') and not album_obj.get('release_date'):
                                    album_obj['release_date'] = _raw_album['release_date']
                                if _raw_album.get('artists'):
                                    album_obj['artists'] = _raw_album['artists']
                            if _raw:
                                track_number = _raw.get('track_number')
                                disc_number = _raw.get('disc_number')
                        except Exception as e:
                            logger.debug("metadata cache lookup for album enrichment failed: %s", e)

                    # Always include ``track_number`` / ``disc_number``
                    # in the matched payload — None when unknown rather
                    # than omitting the key. Downstream consumers
                    # (``ensure_wishlist_track_format``, post-process
                    # pipeline) check for None to know "look this up
                    # somewhere else"; an absent key was indistinguishable
                    # from "value is 1" after older payload helpers
                    # silently filled the default. Pre-fix Deezer-sourced
                    # matches always omitted the key (Deezer's track shape
                    # uses ``track_position`` and the cache lookup at
                    # line 304 reads ``track_number`` literally so it
                    # returns None for Deezer rows).
                    matched_data = {
                        'id': best_match.id if hasattr(best_match, 'id') else '',
                        'name': best_match.name if hasattr(best_match, 'name') else '',
                        'artists': [{'name': a} if isinstance(a, str) else a for a in match_artists],
                        'album': album_obj,
                        'duration_ms': best_match.duration_ms if hasattr(best_match, 'duration_ms') else 0,
                        'image_url': match_image,
                        'source': match_source,
                        'track_number': track_number if track_number else (
                            getattr(best_match, 'track_number', None)
                        ),
                        'disc_number': disc_number if disc_number else (
                            getattr(best_match, 'disc_number', None)
                        ),
                    }

                    extra_data = {
                        'discovered': True,
                        'provider': match_source,
                        'confidence': best_confidence,
                        'matched_data': matched_data,
                        # extra_data merges, so a track that was wing it once
                        # kept the flag after a real match and got rediscovered
                        # every run. it's a real match now, say so.
                        'wing_it_fallback': False,
                    }
                    if matched_data.get('track_number') is None:
                        # M12: the provider genuinely doesn't know the track
                        # number — record the enrichment attempt so the
                        # pipeline pre-scan gate (should_rediscover) treats
                        # this match as complete instead of re-discovering
                        # (and rewriting identically) on every run.
                        extra_data['track_number_unknown_enrichment_attempted'] = True
                    db.update_mirrored_track_extra_data(track_id, extra_data)
                    # A match on an "Unknown Artist" row should FIX the row —
                    # matched_data alone leaves the mirror displaying (and
                    # searching as) Unknown Artist forever (#1136 review).
                    # Best-effort: a failure here must not skip the cache save,
                    # counters, or the completion event below.
                    try:
                        db.adopt_discovered_artist(track_id, _matched_primary_artist(matched_data))
                    except Exception as e:
                        logger.debug("artist adoption failed for track %s: %s", track_id, e)
                    total_discovered += 1

                    # Save to discovery cache. not a spotify keep: the cache
                    # is filed under the primary source, and every other
                    # playlist that reads it expects one
                    if match_source == discovery_source:
                        try:
                            db.save_discovery_cache_match(
                                cache_key[0], cache_key[1], discovery_source,
                                best_confidence, matched_data,
                                track_name, artist_name
                            )
                        except Exception as e:
                            logger.debug("save discovery cache match failed: %s", e)

                    logger.info(f"[{i+1}/{len(undiscovered_tracks)}] {track_name} → {matched_data['name']} ({best_confidence:.2f})")
                    deps.update_automation_progress(automation_id,
                        progress=((total_skipped + total_discovered + total_failed) / max(1, grand_total)) * 100,
                        processed=total_discovered + total_failed,
                        current_item=f'{track_name} - {artist_name}',
                        log_line=f'{track_name} → {matched_data["name"]} ({best_confidence:.2f})', log_type='success')
                else:
                    upload = exact_upload(source, track.get('source_track_id'), _extra(track), track_name,
                                          artist_name, duration_ms, track.get('image_url'))
                    if upload:
                        db.update_mirrored_track_extra_data(track_id, upload)
                        total_discovered += 1
                        logger.info(f"[{i+1}/{len(undiscovered_tracks)}] Exact upload: {track_name} by {artist_name}")
                        deps.update_automation_progress(automation_id,
                            progress=((total_skipped + total_discovered + total_failed) / max(1, grand_total)) * 100,
                            processed=total_discovered + total_failed,
                            current_item=f'{track_name} - {artist_name}',
                            log_line=f'{track_name} by {artist_name} → the SoundCloud upload itself', log_type='success')
                        time.sleep(0.15)
                        continue
                    # Auto Wing It fallback — mark as discovered with stub metadata
                    stub = deps.build_discovery_wing_it_stub(track_name, artist_name, duration_ms)
                    extra_data = {
                        'discovered': True,
                        'provider': 'wing_it_fallback',
                        'confidence': 0,
                        'wing_it_fallback': True,
                        'matched_data': stub,
                    }
                    db.update_mirrored_track_extra_data(track_id, extra_data)
                    total_discovered += 1
                    total_wing_it += 1
                    logger.info(f"[{i+1}/{len(undiscovered_tracks)}] Wing It: {track_name} by {artist_name}")
                    deps.update_automation_progress(automation_id,
                        progress=((total_skipped + total_discovered + total_failed) / max(1, grand_total)) * 100,
                        processed=total_discovered + total_failed,
                        current_item=f'{track_name} - {artist_name}',
                        log_line=f'{track_name} by {artist_name} → wing it (no API match)', log_type='info')

                time.sleep(0.15)

        # Emit completion event only if new tracks were actually discovered
        # (no point triggering downstream sync if nothing changed). Wing It
        # rows count: they were written, so downstream still triggers.
        total_matched = total_discovered - total_wing_it
        try:
            if deps.automation_engine and total_discovered > 0:
                _disc_pl_id = str(playlists[0]['id']) if len(playlists) == 1 else ''
                from core.automation.owners import owned
                # the playlists' owners (one event can cover several)
                _disc_owners = {p.get('profile_id') or 1 for p in playlists if isinstance(p, dict)}
                deps.automation_engine.emit('discovery_completed', owned({
                    'playlist_name': last_playlist_name if len(playlists) == 1 else f'{len(playlists)} playlists',
                    'playlist_id': _disc_pl_id,
                    'total_tracks': str(total_tracks),
                    # S6: honest breakdown. discovered_count keeps its
                    # historical meaning (total rows written: matched +
                    # wing-it) so existing consumers keep working.
                    'discovered_count': str(total_discovered),
                    'matched_count': str(total_matched),
                    'wing_it_count': str(total_wing_it),
                    'failed_count': str(total_failed),
                    'skipped_count': str(total_skipped),
                }, _disc_owners))
        except Exception as e:
            logger.debug("discovery_completed emit failed: %s", e)

        logger.error(f"Playlist discovery complete: {total_matched} matched, {total_wing_it} wing-it, {total_failed} failed, {total_skipped} skipped")
        deps.update_automation_progress(automation_id, status='finished', progress=100,
                                     phase='Discovery complete',
                                     log_line=f'Done: {total_matched} matched, {total_wing_it} wing-it, {total_failed} failed, {total_skipped} skipped',
                                     log_type='success')

    except Exception as e:
        logger.error(f"Error in playlist discovery worker: {e}")
        import traceback
        traceback.print_exc()
        deps.update_automation_progress(automation_id, status='error', progress=100,
                                     phase='Error',
                                     log_line=f'Error: {str(e)}', log_type='error')
    finally:
        deps.resume_enrichment_workers(_ew_state, 'mirrored playlist discovery')
