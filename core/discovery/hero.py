"""Discover Hero endpoint — lifted from web_server.py.

The function body is byte-identical to the original. The
``spotify_client`` proxy + helper shims let the body resolve its
original names; the more complex ``_get_metadata_fallback_client``
is injected via init() because it composes multiple registry helpers
that web_server.py wires together.
"""
import logging

from flask import g, jsonify

from database.music_database import get_database
from core.metadata.registry import get_primary_source, get_spotify_client

logger = logging.getLogger(__name__)


# the one resolver (session, then the background profile an automation runs
# as, then admin). this module used to carry its own copy that only read g, so
# a sync thread running for a member looked up profile 1's matches.
from core.profile_context import get_current_profile_id  # noqa: E402,F401


def _get_active_discovery_source():
    """Mirror of web_server._get_active_discovery_source — delegates to registry."""
    return get_primary_source()


class _SpotifyClientProxy:
    """Resolves the global Spotify client lazily through core.metadata.registry."""

    def __getattr__(self, name):
        client = get_spotify_client()
        if client is None:
            raise AttributeError(name)
        return getattr(client, name)

    def __bool__(self):
        return get_spotify_client() is not None


spotify_client = _SpotifyClientProxy()


# Injected at runtime via init().
_get_metadata_fallback_client = None


def init(get_metadata_fallback_client_fn):
    """Bind web_server's _get_metadata_fallback_client helper."""
    global _get_metadata_fallback_client
    _get_metadata_fallback_client = get_metadata_fallback_client_fn


# The hero is the FIRST thing the discover page shows, and computing it is the
# single slowest request on the page (6-14s live: the 200-row consensus query,
# up to ten metadata fetches for missing art, a rotation write). Cache the
# payload per (profile, source) so only the first load after a restart pays;
# the featured-rotation still advances on every fresh compute, just not on
# every reload inside the window.
_HERO_CACHE = {}  # (profile_id, source) -> (expiry_ts, payload)
_HERO_TTL_S = 1800


def _starter_hero(database, profile_id, limit=10):
    """the starter shelf's first picks for a new profile's hero, or []."""
    try:
        from core.discovery import cold_start
        if not cold_start.is_new_profile(database, profile_id):
            return []
        from core.metadata.registry import get_deezer_client
        return cold_start.starter_shelf(database, get_deezer_client(), limit=limit)
    except Exception as e:  # noqa: BLE001 - the hero falls back to empty
        logger.debug("starter hero skipped: %s", e)
        return []


def billboard_order(hero_artists):
    """a billboard needs a photo. deezer answers "no photo" with a real url
    to a grey silhouette (the md5 of an empty string), and coldplay sat on
    the hero like that. placeholder urls become none so the ui shows its own
    fallback, and artists with a real photo go first. stable, so the
    least-recently-featured rotation still holds inside each group."""
    from core.metadata.artwork import usable_image_url
    for a in hero_artists:
        if a.get('image_url') and not usable_image_url(a.get('image_url')):
            a['image_url'] = None
    return sorted(hero_artists, key=lambda a: 0 if a.get('image_url') else 1)


def get_discover_hero():
    """Get featured similar artists for hero slideshow"""
    try:
        import time as _time
        database = get_database()

        # Determine active source
        active_source = _get_active_discovery_source()
        logger.info(f"Discover hero using source: {active_source}")

        _cache_key = (get_current_profile_id(), active_source)
        from core.discovery.feedback import Taste
        _hero_taste = Taste.load(database, get_current_profile_id())
        _cached = _HERO_CACHE.get(_cache_key)
        from core.discovery.warm_refresh import refreshing
        if _cached and _time.time() < _cached[0] and not refreshing():
            if _hero_taste.is_empty:
                return jsonify(_cached[1])
            # less like this ranks lower everywhere: sink disliked artists
            # below the visible cut even on a cached hero. the cached payload
            # is shared, so sort a copy.
            _payload = dict(_cached[1])
            _payload['artists'] = sorted(
                _payload.get('artists') or [],
                key=lambda a: _hero_taste.artist_factor(a.get('artist_name')),
                reverse=True)
            return jsonify(_payload)

        # Import fallback client for non-Spotify lookups
        itunes_client = _get_metadata_fallback_client()

        # Get top similar artists (excluding watchlist, cycled by last_featured)
        # Fetch more than needed since strict source filtering may drop many
        pid = get_current_profile_id()
        logger.info(f"[Discover Hero] Profile ID: {pid}, Active source: {active_source}")
        similar_artists = database.get_top_similar_artists(limit=200, profile_id=pid, require_source=active_source)

        # FALLBACK: If no similar artists exist, use watchlist artists for Hero section
        if not similar_artists:
            logger.warning("[Discover Hero] No similar artists found, falling back to watchlist artists")
            watchlist_artists = database.get_watchlist_artists(profile_id=pid)

            if not watchlist_artists:
                # a new profile: chart picks until it has taste of its own
                # (core/discovery/cold_start.py), never an empty hero
                starter = _starter_hero(database, pid)
                if starter:
                    return jsonify({"success": True, "artists": starter, "source": 'deezer',
                                    "fallback": "starter"})
                return jsonify({"success": True, "artists": [], "source": active_source})

            # Convert watchlist artists to hero format
            import random
            shuffled_watchlist = list(watchlist_artists)
            random.shuffle(shuffled_watchlist)

            hero_artists = []
            for artist in shuffled_watchlist[:10]:
                if active_source == 'spotify':
                    artist_id = artist.spotify_artist_id
                elif active_source == 'deezer':
                    artist_id = getattr(artist, 'deezer_artist_id', None) or artist.itunes_artist_id
                elif active_source == 'musicbrainz':
                    artist_id = getattr(artist, 'musicbrainz_artist_id', None) or artist.itunes_artist_id
                else:
                    artist_id = artist.itunes_artist_id
                if not artist_id:
                    continue

                artist_data = {
                    "spotify_artist_id": artist.spotify_artist_id,
                    "itunes_artist_id": artist.itunes_artist_id,
                    "artist_id": artist_id,
                    "artist_name": artist.artist_name,
                    "occurrence_count": 1,
                    "similarity_rank": 1,
                    "source": active_source,
                    "is_watchlist": True
                }

                # Use cached image from watchlist — no API call needed
                if hasattr(artist, 'image_url') and artist.image_url:
                    artist_data['image_url'] = artist.image_url

                try:
                    artist_data['owned_album_count'] = database.get_owned_album_count_by_artist_name(artist.artist_name)
                except Exception as count_err:
                    # The meter is garnish — never break the hero for it.
                    logger.debug(f"owned-album count failed for {artist.artist_name}: {count_err}")

                hero_artists.append(artist_data)

            hero_artists = billboard_order(hero_artists)
            logger.warning(f"[Discover Hero] Returning {len(hero_artists)} watchlist artists as fallback")
            _payload = {"success": True, "artists": hero_artists, "source": active_source, "fallback": "watchlist"}
            if hero_artists:
                _HERO_CACHE[_cache_key] = (_time.time() + _HERO_TTL_S, _payload)
            return jsonify(_payload)

        # Artists are already filtered by source in SQL — no post-filter needed
        valid_artists = list(similar_artists)

        # FALLBACK: If no valid artists for fallback source, try to resolve IDs on-the-fly
        if active_source in ('itunes', 'deezer', 'musicbrainz') and not valid_artists:
            logger.warning(f"[{active_source} Fallback] No artists with {active_source} IDs found, attempting on-the-fly resolution for {len(similar_artists)} artists")
            resolved_count = 0
            for artist in similar_artists:
                existing_id = getattr(artist, f'similar_artist_{active_source}_id', None) or (artist.similar_artist_itunes_id if active_source == 'itunes' else None)
                if existing_id:
                    valid_artists.append(artist)
                    continue
                # Try to resolve ID by name
                try:
                    resolve_client = itunes_client
                    if active_source == 'musicbrainz':
                        from core.metadata.registry import get_musicbrainz_client
                        resolve_client = get_musicbrainz_client()
                    search_results = resolve_client.search_artists(artist.similar_artist_name, limit=1)
                    if search_results and len(search_results) > 0:
                        resolved_id = search_results[0].id
                        # Cache the resolved ID for future use
                        if active_source == 'deezer':
                            database.update_similar_artist_deezer_id(artist.id, resolved_id)
                            artist.similar_artist_deezer_id = resolved_id
                        elif active_source == 'musicbrainz':
                            database.update_similar_artist_musicbrainz_id(artist.id, resolved_id)
                            artist.similar_artist_musicbrainz_id = resolved_id
                        else:
                            database.update_similar_artist_itunes_id(artist.id, resolved_id)
                            artist.similar_artist_itunes_id = resolved_id
                        valid_artists.append(artist)
                        resolved_count += 1
                        logger.info(f"  [Resolved] {artist.similar_artist_name} -> {active_source} ID: {resolved_id}")
                except Exception as resolve_err:
                    logger.error(f"  [Failed] Could not resolve {active_source} ID for {artist.similar_artist_name}: {resolve_err}")
                # Stop after 10 successful resolutions to avoid rate limiting
                if len(valid_artists) >= 10:
                    break
            logger.warning(f"[{active_source} Fallback] Resolved {resolved_count} artists with IDs")

        logger.info(f"[Discover Hero] Found {len(valid_artists)} valid artists for source: {active_source}")

        # this profile's blocked artists never make the hero (before the cut to
        # 10, so a block doesn't leave the rotation short)
        from core.discovery.blocked import BlockedArtists
        blocked = BlockedArtists.load(database, get_current_profile_id())
        if not blocked.is_empty:
            # and nobody of a genre this profile blocked
            blocked.prime(a.similar_artist_name for a in valid_artists)

            def _card(a):
                return {
                    'artist_name': a.similar_artist_name,
                    'spotify_artist_id': a.similar_artist_spotify_id,
                    'itunes_artist_id': a.similar_artist_itunes_id,
                    'deezer_artist_id': getattr(a, 'similar_artist_deezer_id', None),
                    'musicbrainz_id': getattr(a, 'similar_artist_musicbrainz_id', None),
                }
            valid_artists = [a for a in valid_artists
                             if not blocked.blocks_artist(_card(a)) and not blocked.blocks_genre(_card(a))]

        if not _hero_taste.is_empty:
            # less like this ranks lower everywhere: sink disliked artists
            # below the top-10 cut. the sort is stable, so the
            # least-recently-featured rotation holds among equally-liked
            # artists.
            valid_artists = sorted(valid_artists,
                                   key=lambda a: _hero_taste.artist_factor(a.similar_artist_name),
                                   reverse=True)

        # Take top 10 (already ordered by least-recently-featured, then quality)
        similar_artists = valid_artists[:10]

        # the artists of yours that point at each one, for the explanation
        from core.discovery.explain import consensus_confidence, explanation
        try:
            sources_by_name = database.get_recommendation_sources(
                [a.similar_artist_name for a in similar_artists],
                profile_id=get_current_profile_id()) or {}
        except Exception as e:
            logger.debug("hero recommendation-sources lookup failed: %s", e)
            sources_by_name = {}

        # Convert to JSON format — use cached metadata, only fetch from API if missing
        hero_artists = []
        for artist in similar_artists:
            # Use the ID for the active source, falling back to the other if needed
            if active_source == 'spotify':
                artist_id = artist.similar_artist_spotify_id or artist.similar_artist_itunes_id
            elif active_source == 'deezer':
                artist_id = getattr(artist, 'similar_artist_deezer_id', None) or artist.similar_artist_itunes_id or artist.similar_artist_spotify_id
            elif active_source == 'musicbrainz':
                artist_id = getattr(artist, 'similar_artist_musicbrainz_id', None) or artist.similar_artist_itunes_id or artist.similar_artist_spotify_id
            else:
                artist_id = artist.similar_artist_itunes_id or artist.similar_artist_spotify_id

            artist_data = {
                "spotify_artist_id": artist.similar_artist_spotify_id,
                "itunes_artist_id": artist.similar_artist_itunes_id,
                "musicbrainz_artist_id": getattr(artist, 'similar_artist_musicbrainz_id', None),
                "artist_id": artist_id,
                "artist_name": artist.similar_artist_name,
                "occurrence_count": artist.occurrence_count,
                "similarity_rank": artist.similarity_rank,
                "source": active_source
            }
            because = sources_by_name.get(artist.similar_artist_name) or []
            artist_data["explanation"] = explanation(
                'similar_to', because,
                consensus_confidence(len(because) or artist.occurrence_count))

            # Use cached metadata if available (a placeholder is not an image,
            # it goes down the fetch path like a missing one)
            from core.metadata.artwork import usable_image_url
            if usable_image_url(artist.image_url):
                artist_data['image_url'] = artist.image_url
                artist_data['genres'] = artist.genres or []
                artist_data['popularity'] = artist.popularity or 0
            else:
                # No cached metadata — fetch from API and cache for next time
                try:
                    if active_source == 'spotify' and artist.similar_artist_spotify_id:
                        if spotify_client and spotify_client.is_authenticated():
                            sp_artist = spotify_client.get_artist(artist.similar_artist_spotify_id)
                            if sp_artist and sp_artist.get('images'):
                                artist_data['artist_name'] = sp_artist.get('name', artist.similar_artist_name)
                                artist_data['image_url'] = sp_artist['images'][0]['url'] if sp_artist['images'] else None
                                artist_data['genres'] = sp_artist.get('genres', [])
                                artist_data['popularity'] = sp_artist.get('popularity', 0)
                                # Cache it
                                database.update_similar_artist_metadata(
                                    artist.id, artist_data.get('image_url'),
                                    artist_data.get('genres'), artist_data.get('popularity')
                                )
                    elif active_source in ('itunes', 'deezer', 'musicbrainz'):
                        if active_source == 'deezer':
                            fb_artist_id = getattr(artist, 'similar_artist_deezer_id', None) or artist.similar_artist_itunes_id
                            fetch_client = itunes_client
                        elif active_source == 'musicbrainz':
                            fb_artist_id = getattr(artist, 'similar_artist_musicbrainz_id', None)
                            from core.metadata.registry import get_musicbrainz_client
                            fetch_client = get_musicbrainz_client()
                        else:
                            fb_artist_id = artist.similar_artist_itunes_id
                            fetch_client = itunes_client
                        if fb_artist_id:
                            fb_artist_data = fetch_client.get_artist(fb_artist_id)
                            if fb_artist_data:
                                artist_data['artist_name'] = fb_artist_data.get('name', artist.similar_artist_name)
                                artist_data['image_url'] = fb_artist_data.get('images', [{}])[0].get('url') if fb_artist_data.get('images') else None
                                artist_data['genres'] = fb_artist_data.get('genres', [])
                                artist_data['popularity'] = fb_artist_data.get('popularity', 0)
                                # Cache it
                                database.update_similar_artist_metadata(
                                    artist.id, artist_data.get('image_url'),
                                    artist_data.get('genres'), artist_data.get('popularity')
                                )
                except Exception as img_err:
                    logger.error(f"Could not fetch artist image: {img_err}")

            try:
                artist_data['owned_album_count'] = database.get_owned_album_count_by_artist_name(artist.similar_artist_name)
            except Exception as count_err:
                # The meter is garnish — never break the hero for it.
                logger.debug(f"owned-album count failed for {artist.similar_artist_name}: {count_err}")

            hero_artists.append(artist_data)

        hero_artists = billboard_order(hero_artists)

        # Mark these artists as featured so they cycle to the back of the queue
        featured_names = [a["artist_name"] for a in hero_artists]
        database.mark_artists_featured(featured_names)

        _payload = {"success": True, "artists": hero_artists, "source": active_source}
        if hero_artists:
            # An empty answer stays uncached so data appearing (first scan
            # finishing, say) shows up on the next load, not in ten minutes.
            _HERO_CACHE[_cache_key] = (_time.time() + _HERO_TTL_S, _payload)
        return jsonify(_payload)

    except Exception as e:
        logger.error(f"Error getting discover hero: {e}")
        return jsonify({"success": False, "error": str(e)}), 500
