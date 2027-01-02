"""Background worker for YouTube playlist discovery.

`run_youtube_discovery_worker(url_hash, deps)` is the function
`youtube_discovery_executor.submit(...)` invokes to match each YouTube
playlist track against Spotify (preferred) or iTunes (fallback):

1. Pause enrichment workers (release shared resources).
2. For each YouTube track:
   - Check discovery cache; cache hit short-circuits the search.
   - Strategy 1: matching_engine search queries with confidence scoring.
   - Strategy 2: swapped artist/title query.
   - Strategy 3: raw (untokenized) query.
   - Strategy 4: extended search with limit=50.
   - On match → save to discovery cache.
   - On miss → build a Wing It stub from raw source data.
3. After all tracks: mark phase 'discovered', sort results by index, and
   for mirrored playlists write extra_data back to the DB.
4. Activity feed entry with match summary.
5. On error → state['status'] = 'error', phase reset to 'fresh'.
6. Finally: resume enrichment workers.

Lifted verbatim from web_server.py. Wide dependency surface (Spotify and
iTunes clients, matching engine, multiple metadata helpers, state dicts,
database access) all injected via `YoutubeDiscoveryDeps`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

from core.discovery.canonical import canonical_best_score
from core.discovery.exact_upload import exact_upload

logger = logging.getLogger(__name__)

_UNKNOWN_ARTIST = 'Unknown Artist'


def resolve_display_artist(yt_artist: str, matched_artist: str) -> str:
    """The artist to show in the 'YT Artist' column (#909).

    YouTube's flat playlist data carries no artist, so a track starts as
    "Unknown Artist" and only gains a real name if per-video recovery succeeds.
    When recovery comes up empty but the track still matched confidently, show
    the matched artist instead of a misleading "Unknown Artist". Returns the
    original ``yt_artist`` whenever it's already a real name (recovery worked) or
    when there's no matched artist to fall back to — purely a display choice, the
    match itself is unaffected.
    """
    current = (yt_artist or '').strip()
    if current and current != _UNKNOWN_ARTIST:
        return current                      # recovery already gave a real name — keep it
    fallback = (matched_artist or '').strip()
    return fallback or _UNKNOWN_ARTIST      # backfill from the match, else honest Unknown


@dataclass
class YoutubeDiscoveryDeps:
    """Bundle of cross-cutting deps the YouTube discovery worker needs."""
    youtube_playlist_states: dict
    spotify_client: Any
    matching_engine: Any
    pause_enrichment_workers: Callable[[str], dict]
    resume_enrichment_workers: Callable[[dict, str], None]
    get_active_discovery_source: Callable[[], str]
    get_metadata_fallback_client: Callable[[], Any]
    get_discovery_cache_key: Callable
    validate_discovery_cache_artist: Callable
    extract_artist_name: Callable
    spotify_rate_limited: Callable[[], bool]
    discovery_score_candidates: Callable
    get_metadata_cache: Callable[[], Any]
    build_discovery_wing_it_stub: Callable
    get_database: Callable[[], Any]
    add_activity_item: Callable
    # Recover a YouTube track's artist from its own video page when flat playlist
    # extraction left it "Unknown Artist" (#863). Takes a video id, returns a raw
    # artist string or ''. Optional — discovery still works without it.
    recover_youtube_artist: Callable[[str], str] = None


def run_youtube_discovery_worker(url_hash, deps: YoutubeDiscoveryDeps):
    """Background worker for YouTube music discovery process (Spotify preferred, iTunes fallback)"""
    _ew_state = {}
    try:
        _ew_state = deps.pause_enrichment_workers('YouTube discovery')
        state = deps.youtube_playlist_states[url_hash]
        playlist = state['playlist']
        tracks = playlist['tracks']

        # Determine which provider to use (Spotify preferred, iTunes fallback)
        discovery_source = deps.get_active_discovery_source()
        use_spotify = (discovery_source == 'spotify') and deps.spotify_client and deps.spotify_client.is_spotify_authenticated()

        # Get fallback client
        itunes_client = deps.get_metadata_fallback_client()

        logger.info(f"Starting {discovery_source} discovery for {len(tracks)} YouTube tracks...")

        # Store the discovery source in state
        state['discovery_source'] = discovery_source

        # a mirror's ids, fetched in batches where the service allows (#2377)
        if url_hash.startswith('mirrored_'):
            from core.discovery.direct_match import prefetch_direct_matches
            prefetch_direct_matches(
                playlist.get('source', ''), discovery_source, use_spotify,
                [t.get('id') for t in tracks if not t.get('skip_discovery')],
                fallback_client=itunes_client)
        
        # Process each track for discovery
        for i, track in enumerate(tracks):
            try:
                # Check for cancellation (phase changed by reset/delete/close)
                if state.get('phase') != 'discovering':
                    logger.warning(f"Discovery cancelled for {url_hash} (phase changed to '{state.get('phase')}')")
                    return

                # Update progress
                state['discovery_progress'] = int((i / len(tracks)) * 100)

                # Skip tracks flagged by retry (already found)
                if track.get('skip_discovery'):
                    continue

                # Search for track using active provider
                cleaned_title = track['name']
                cleaned_artist = track['artists'][0] if track['artists'] else 'Unknown Artist'

                # Recover the artist from the track's own video page if flat
                # playlist extraction left it Unknown (#863). Done here, in the
                # background worker, rather than in the parse request (which would
                # block for minutes on a big playlist). Per-track cost is hidden
                # behind the discovery progress bar; the recovered artist makes the
                # match below actually find the song.
                if cleaned_artist == 'Unknown Artist' and track.get('id'):
                    if not deps.recover_youtube_artist:
                        logger.warning("[YT Discovery] artist recovery unavailable (dep not wired) "
                                       "— '%s' stays Unknown", cleaned_title)
                    else:
                        try:
                            _rec = deps.recover_youtube_artist(track['id'])
                        except Exception as _rec_err:
                            logger.warning(f"[YT Discovery] artist recovery raised for {track.get('id')}: {_rec_err}")
                            _rec = ''
                        if _rec and _rec != 'Unknown Artist':
                            logger.info(f"[YT Discovery] recovered artist '{_rec}' for '{cleaned_title}' ({track['id']})")
                            cleaned_artist = _rec
                            track['artists'] = [_rec]  # persist so retries/UI see it
                        else:
                            logger.info(f"[YT Discovery] artist recovery returned nothing for "
                                        f"'{cleaned_title}' ({track['id']}) — leaving Unknown")

                logger.info(f"Searching {discovery_source} for: '{cleaned_artist}' - '{cleaned_title}'")

                # a mirror of the same service as the metadata source already
                # has this track's own id (#1566): fetch it and skip both the
                # cache and every search. on a mirror only, where the track id
                # really is the source id.
                direct_track = None
                if url_hash.startswith('mirrored_'):
                    from core.discovery.direct_match import direct_source_match
                    from core.playlists.track_origin import file_ref, upload_isrc
                    id_source, id_value = playlist.get('source', ''), track.get('id')
                    if id_source == 'file':
                        id_source, id_value = file_ref(id_value) or (id_source, None)
                    elif id_source == 'soundcloud':
                        id_source, id_value = 'isrc', upload_isrc(track.get('extra_data'))
                    direct_track = direct_source_match(
                        id_source, discovery_source, use_spotify, id_value,
                        spotify_client=deps.spotify_client, fallback_client=itunes_client,
                        artist=cleaned_artist)
                    if direct_track:
                        logger.info(f"DIRECT [{i+1}/{len(tracks)}]: {cleaned_title} → "
                                    f"{direct_track.name} (by {playlist.get('source')} id)")

                # Check discovery cache first
                cache_key = deps.get_discovery_cache_key(cleaned_title, cleaned_artist)
                try:
                    cache_db = deps.get_database()
                    # the id beats a cached name match, which may be a stale
                    # wrong version from before
                    cached_match = None if direct_track else cache_db.get_discovery_cache_match(
                        cache_key[0], cache_key[1], discovery_source)
                    if cached_match and deps.validate_discovery_cache_artist(cleaned_artist, cached_match):
                        logger.debug(f"CACHE HIT [{i+1}/{len(tracks)}]: {cleaned_artist} - {cleaned_title}")
                        _match_artist = deps.extract_artist_name(cached_match.get('artists', [''])[0]) if cached_match.get('artists') else ''
                        result = {
                            'index': i,
                            'yt_track': cleaned_title,
                            'yt_artist': resolve_display_artist(cleaned_artist, _match_artist),
                            'status': 'Found',
                            'status_class': 'found',
                            'spotify_track': cached_match.get('name', ''),
                            'spotify_artist': _match_artist,
                            'spotify_album': cached_match.get('album', {}).get('name', '') if isinstance(cached_match.get('album'), dict) else cached_match.get('album', ''),
                            'duration': f"{int(track['duration_ms']) // 60000}:{(int(track['duration_ms']) % 60000) // 1000:02d}" if track['duration_ms'] else '0:00',
                            'discovery_source': discovery_source,
                            'matched_data': cached_match,
                            'spotify_data': cached_match
                        }
                        state['spotify_matches'] += 1
                        state['discovery_results'].append(result)
                        continue
                except Exception as cache_err:
                    logger.error(f"Cache lookup error: {cache_err}")

                # Try multiple search strategies using matching engine
                matched_track = direct_track
                best_confidence = 1.0 if direct_track else 0.0
                best_raw_track = None
                if direct_track and use_spotify:
                    best_raw_track = deps.get_metadata_cache().get_entity('spotify', 'track', direct_track.id)
                min_confidence = 0.9
                source_duration = track.get('duration_ms', 0) or 0

                # YouTube Music restates a localized title in Latin next to the
                # original ("晴る - Sunny"), and plain YouTube prepends the channel
                # ("Nicholas Shaw - Castaway"). Providers index only the plain
                # form. The canonical pair is needed here (not just inside
                # canonical_best_score) because Strategy 5 SEARCHES with it.
                try:
                    from core.text.source_title import canonical_source_track
                    canon_title, canon_artist = canonical_source_track(cleaned_title, cleaned_artist)
                except Exception as e:
                    logger.debug(f"Canonicalization failed for '{cleaned_title}': {e}")
                    canon_title, canon_artist = cleaned_title, cleaned_artist
                has_canon = (canon_title, canon_artist) != (cleaned_title, cleaned_artist)

                def _score_best(
                    results,
                    title=cleaned_title,
                    artist=cleaned_artist,
                    duration_ms=source_duration,
                ):
                    """Score `results` both ways, keeping the better confidence.

                    title/artist/duration_ms are bound as defaults, not read from
                    the enclosing scope — this closure is (re)defined on every
                    loop iteration and a late-binding read would see whichever
                    track happened to be current when it was finally called."""
                    return canonical_best_score(deps, title, artist, duration_ms, results)

                # Strategy 1: Use matching_engine search queries
                try:
                    temp_track = type('TempTrack', (), {
                        'name': cleaned_title,
                        'artists': [cleaned_artist],
                        'album': None
                    })()
                    search_queries = deps.matching_engine.generate_download_queries(temp_track)
                    logger.info(f"Generated {len(search_queries)} search queries for YouTube track")
                except Exception as e:
                    logger.error(f"Matching engine failed for YouTube, falling back to basic query: {e}")
                    search_queries = [f"{cleaned_artist} {cleaned_title}", cleaned_title]

                # deezer's free text can leave the original out entirely (#1565)
                from core.metadata.song_search import with_song_first_pass
                _source = with_song_first_pass(itunes_client, cleaned_title, cleaned_artist)

                for query_idx, search_query in enumerate(search_queries):
                    if best_confidence >= 0.9:
                        break
                    try:
                        logger.debug(f"YouTube query {query_idx + 1}/{len(search_queries)}: {search_query}")

                        search_results = None

                        if use_spotify and not deps.spotify_rate_limited():
                            search_results = deps.spotify_client.search_tracks(search_query, limit=10)
                        else:
                            search_results = _source.search_tracks(search_query, limit=10)

                        if not search_results:
                            continue

                        # Score all results using the matching engine
                        match, confidence = _score_best(search_results)

                        if match and confidence > best_confidence and confidence >= min_confidence:
                            best_confidence = confidence
                            matched_track = match
                            if use_spotify and match.id:
                                _cache = deps.get_metadata_cache()
                                best_raw_track = _cache.get_entity('spotify', 'track', match.id)
                            else:
                                best_raw_track = None
                            logger.info(f"New best YouTube match: {match.artists[0]} - {match.name} (confidence: {confidence:.3f})")

                        if best_confidence >= 0.9:
                            logger.info(f"High confidence YouTube match found ({best_confidence:.3f}), stopping search")
                            break

                    except Exception as e:
                        logger.debug(f"Error in YouTube search for query '{search_query}': {e}")
                        continue

                if matched_track:
                    logger.info(f"Strategy 1 YouTube match: {matched_track.artists[0]} - {matched_track.name} (confidence: {best_confidence:.3f})")

                # Strategy 2: Swapped search (if first failed) - score results properly
                if not matched_track:
                    logger.info("YouTube Strategy 2: Trying swapped search (artist/title reversed)")
                    if use_spotify:
                        query = f"artist:{cleaned_title} track:{cleaned_artist}"
                        fallback_results = deps.spotify_client.search_tracks(query, limit=5)
                    else:
                        query = f"{cleaned_title} {cleaned_artist}"
                        fallback_results = itunes_client.search_tracks(query, limit=5)
                    if fallback_results:
                        match, confidence = _score_best(fallback_results)
                        if match and confidence >= min_confidence:
                            matched_track = match
                            best_confidence = confidence
                            logger.info(f"Strategy 2 YouTube match (swapped): {match.artists[0]} - {match.name} (confidence: {confidence:.3f})")

                # Strategy 3: Raw data search (if still failed) - score results properly
                if not matched_track:
                    raw_title = track.get('raw_title', cleaned_title)
                    raw_artist = track.get('raw_artist', cleaned_artist)
                    logger.info(f"YouTube Strategy 3: Trying raw data search: '{raw_artist} {raw_title}'")
                    query = f"{raw_artist} {raw_title}"
                    if use_spotify:
                        fallback_results = deps.spotify_client.search_tracks(query, limit=5)
                    else:
                        fallback_results = itunes_client.search_tracks(query, limit=5)
                    if fallback_results:
                        match, confidence = _score_best(fallback_results)
                        if match and confidence >= min_confidence:
                            matched_track = match
                            best_confidence = confidence
                            logger.info(f"Strategy 3 YouTube match (raw): {match.artists[0]} - {match.name} (confidence: {confidence:.3f})")

                # Strategy 4: Extended search with higher limit (last resort)
                if not matched_track:
                    logger.info("YouTube Strategy 4: Extended search with limit=50")
                    query = f"{cleaned_artist} {cleaned_title}"
                    if use_spotify:
                        extended_results = deps.spotify_client.search_tracks(query, limit=50)
                    else:
                        extended_results = itunes_client.search_tracks(query, limit=50)
                    if extended_results:
                        match, confidence = _score_best(extended_results)
                        if match and confidence >= min_confidence:
                            matched_track = match
                            best_confidence = confidence
                            logger.info(f"Strategy 4 YouTube match (extended): {match.artists[0]} - {match.name} (confidence: {confidence:.3f})")

                # Strategy 5: query with the canonical title/artist. Strategies 1-4
                # all *search* with the raw pair — scoring the canonical form only
                # helps when the provider already returned the right release, and
                # "晴る - Sunny" as a query returns nothing to score. Asking for
                # "Sunny" is what actually surfaces the track.
                if not matched_track and has_canon:
                    logger.info(f"YouTube Strategy 5: Canonical retry: '{canon_artist}' - '{canon_title}'")
                    query = f"{canon_artist} {canon_title}"
                    if use_spotify:
                        canon_results = deps.spotify_client.search_tracks(query, limit=10)
                    else:
                        canon_results = itunes_client.search_tracks(query, limit=10)
                    if canon_results:
                        match, confidence = _score_best(canon_results)
                        if match and confidence >= min_confidence:
                            matched_track = match
                            best_confidence = confidence
                            if use_spotify and match.id:
                                best_raw_track = deps.get_metadata_cache().get_entity('spotify', 'track', match.id)
                            logger.info(f"Strategy 5 YouTube match (canonical): {match.artists[0]} - {match.name} (confidence: {confidence:.3f})")

                # a spotify mirror's track has its own spotify id. before giving
                # up to wing it, fetch that track and try again with it (#1721)
                second = None
                if not matched_track and url_hash.startswith('mirrored_'):
                    from core.discovery.spotify_second_pass import spotify_second_pass
                    second = spotify_second_pass(
                        id_source=playlist.get('source', ''), source_track_id=track.get('id'),
                        discovery_source=discovery_source, use_spotify=use_spotify,
                        title=cleaned_title, artist=cleaned_artist, primary_client=itunes_client,
                        score_candidates=deps.discovery_score_candidates,
                        spotify_client=deps.spotify_client)
                    if second:
                        matched_track = second.track
                        best_confidence = second.confidence
                match_source = second.provider if second else discovery_source

                # Create result entry. yt_artist falls back to the matched artist when
                # YouTube/recovery left it "Unknown Artist" but we matched confidently (#909).
                _match_artist = deps.extract_artist_name(matched_track.artists[0]) if matched_track else ''
                result = {
                    'index': i,
                    'yt_track': cleaned_title,
                    'yt_artist': resolve_display_artist(cleaned_artist, _match_artist),
                    'status': 'Found' if matched_track else 'Not Found',
                    'status_class': 'found' if matched_track else 'not-found',
                    'spotify_track': matched_track.name if matched_track else '',
                    'spotify_artist': _match_artist,
                    'spotify_album': matched_track.album if matched_track else '',
                    'duration': f"{int(track['duration_ms']) // 60000}:{(int(track['duration_ms']) % 60000) // 1000:02d}" if track['duration_ms'] else '0:00',
                    'discovery_source': match_source,
                    'confidence': best_confidence
                }

                if matched_track:
                    state['spotify_matches'] += 1

                    # Build album data based on provider
                    if second and second.album:
                        album_data = second.album
                    elif use_spotify and best_raw_track:
                        album_data = best_raw_track.get('album', {})
                    else:
                        album_data = {
                            'name': matched_track.album,
                            'album_type': 'album',
                            'release_date': getattr(matched_track, 'release_date', '') or '',
                            'images': [{'url': matched_track.image_url}] if hasattr(matched_track, 'image_url') and matched_track.image_url else []
                        }

                    # Extract image URL for discovery pool display
                    _yt_album_images = album_data.get('images', [])
                    _yt_image_url = _yt_album_images[0].get('url', '') if _yt_album_images else (getattr(matched_track, 'image_url', '') or '')

                    result['matched_data'] = {
                        'id': matched_track.id,
                        'name': matched_track.name,
                        'artists': matched_track.artists,
                        'album': album_data,
                        'duration_ms': matched_track.duration_ms,
                        'image_url': _yt_image_url,
                        'source': match_source
                    }
                    if second and second.provider == 'spotify':
                        result['matched_data']['track_number'] = second.track_number
                        result['matched_data']['disc_number'] = second.disc_number
                    result['spotify_data'] = result['matched_data']

                    # Save to discovery cache (only high-confidence matches).
                    # not a spotify keep: the cache is filed under the primary
                    # source, and every other playlist reading it expects one
                    if best_confidence >= 0.7 and match_source == discovery_source:
                        try:
                            cache_db = deps.get_database()
                            cache_db.save_discovery_cache_match(
                                cache_key[0], cache_key[1], discovery_source, best_confidence,
                                result['matched_data'], cleaned_title, cleaned_artist
                            )
                            logger.info(f"CACHE SAVED: {cleaned_artist} - {cleaned_title} (confidence: {best_confidence:.3f})")
                        except Exception as cache_err:
                            logger.error(f"Cache save error: {cache_err}")

                elif upload := (exact_upload(playlist.get('source'), track.get('id'), track.get('extra_data'),
                                             cleaned_title, cleaned_artist, track.get('duration_ms', 0))
                                if url_hash.startswith('mirrored_') else None):
                    result['status'] = 'Exact upload'
                    result['status_class'] = 'found'
                    result['spotify_track'] = cleaned_title
                    result['spotify_artist'] = cleaned_artist
                    result['spotify_album'] = ''
                    result['matched_data'] = upload['matched_data']
                    result['spotify_data'] = upload['matched_data']
                    result['discovery_source'] = upload['provider']
                    result['confidence'] = upload['confidence']
                    result['exact_upload'] = True

                else:
                    # Auto Wing It fallback — build stub from raw source data
                    stub = deps.build_discovery_wing_it_stub(
                        cleaned_title, cleaned_artist, track.get('duration_ms', 0),
                        source_video_id=track.get('id') if playlist.get('source', 'youtube') in ('youtube', 'youtube_music', 'ytmusic') else None)
                    result['status'] = 'Wing It'
                    result['status_class'] = 'wing-it'
                    result['spotify_track'] = cleaned_title
                    result['spotify_artist'] = cleaned_artist
                    result['spotify_album'] = ''
                    result['matched_data'] = stub
                    result['spotify_data'] = stub
                    result['wing_it_fallback'] = True
                    state['wing_it_count'] = state.get('wing_it_count', 0) + 1

                state['discovery_results'].append(result)

                logger.info(f"  {'' if matched_track else ''} Track {i+1}/{len(tracks)}: {result['status']}")

            except Exception as e:
                logger.error(f"Error processing track {i}: {e}")
                result = {
                    'index': i,
                    'yt_track': track['name'],
                    'yt_artist': track['artists'][0] if track['artists'] else 'Unknown',
                    'status': 'Error',
                    'status_class': 'error',
                    'spotify_track': '',
                    'spotify_artist': '',
                    'spotify_album': '',
                    'duration': '0:00'
                }
                state['discovery_results'].append(result)

        # Complete discovery
        state['phase'] = 'discovered'
        state['status'] = 'complete'
        state['discovery_progress'] = 100

        # Sort results by index so array position matches result['index'].
        # Critical after retry where found results are kept at the front
        # and newly-discovered results are appended out of order.
        state['discovery_results'].sort(key=lambda r: r.get('index', 0))

        # Write back discovery results to DB for mirrored playlists
        if url_hash.startswith('mirrored_'):
            try:
                db = deps.get_database()
                for result in state['discovery_results']:
                    idx = result.get('index', -1)
                    if idx < 0 or idx >= len(tracks):
                        continue
                    db_track_id = tracks[idx].get('db_track_id')
                    if not db_track_id:
                        continue
                    if result.get('status_class') in ('found', 'wing-it') and result.get('matched_data'):
                        extra_data = {
                            'discovered': True,
                            'provider': result.get('discovery_source', discovery_source),
                            'confidence': result.get('confidence', 0),
                            'matched_data': result['matched_data'],
                        }
                        if result.get('exact_upload'):
                            extra_data['exact_upload'] = True
                        if result.get('manual_match'):
                            extra_data['manual_match'] = True
                        elif not result.get('wing_it_fallback'):
                            # extra_data merges: a real match has to clear the
                            # flag a past wing it left, or the pipeline keeps
                            # rediscovering it. a manual fix keeps it, that's how
                            # the pool lists what you resolved.
                            extra_data['wing_it_fallback'] = False
                        if result.get('wing_it_fallback'):
                            extra_data['wing_it_fallback'] = True
                            extra_data['provider'] = 'wing_it_fallback'
                        db.update_mirrored_track_extra_data(db_track_id, extra_data)
                    else:
                        extra_data = {
                            'discovered': False,
                            'discovery_attempted': True,
                            'provider': discovery_source,
                        }
                        db.update_mirrored_track_extra_data(db_track_id, extra_data)
                logger.info(f"Wrote discovery results to DB for {url_hash}")
            except Exception as wb_err:
                logger.error(f"Error writing discovery results to DB: {wb_err}")

        playlist_name = playlist['name']
        source_label = discovery_source.upper()
        wing_it_count = state.get('wing_it_count', 0)
        activity_msg = f"'{playlist_name}' - {state['spotify_matches']}/{len(tracks)} tracks found"
        if wing_it_count:
            activity_msg += f", {wing_it_count} wing it"
        deps.add_activity_item("", f"YouTube Identification Complete ({source_label})", activity_msg, "Now")

        logger.info(f"YouTube discovery complete ({discovery_source}): {state['spotify_matches']}/{len(tracks)} tracks matched, {wing_it_count} wing it")

    except Exception as e:
        logger.error(f"Error in YouTube discovery worker: {e}")
        state['status'] = 'error'
        state['phase'] = 'fresh'
    finally:
        deps.resume_enrichment_workers(_ew_state, 'YouTube discovery')
