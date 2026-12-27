"""Liked-artist multi-source matching — lifted from web_server.py.

Both function bodies are byte-identical to the originals. The
``spotify_client`` proxy + ``_get_*_client`` shims let the bodies resolve
their original names without any modification.
"""
import logging
import time

from core.settings import config_manager
from core.metadata.registry import (
    get_deezer_client,
    get_discogs_client,
    get_itunes_client,
    get_musicbrainz_client,
    get_spotify_client,
)

logger = logging.getLogger(__name__)


def _get_itunes_client():
    """Mirror of web_server._get_itunes_client — delegates to registry."""
    return get_itunes_client()


def _get_deezer_client():
    """Mirror of web_server._get_deezer_client — delegates to registry."""
    return get_deezer_client()


def _get_discogs_client(token=None):
    """Mirror of web_server._get_discogs_client — delegates to registry."""
    return get_discogs_client(token)


def _get_musicbrainz_client():
    """Mirror of web_server._get_musicbrainz_client — delegates to registry."""
    return get_musicbrainz_client()


class _SpotifyClientProxy:
    """Resolves the global Spotify client lazily so a Spotify re-auth that
    rebinds the cached client in core.metadata.registry is visible to the
    lifted bodies."""

    def __getattr__(self, name):
        client = get_spotify_client()
        if client is None:
            raise AttributeError(name)
        return getattr(client, name)

    def __bool__(self):
        return get_spotify_client() is not None


spotify_client = _SpotifyClientProxy()


def _match_liked_artists_to_all_sources(database, profile_id: int):
    """Match pending liked artists to ALL metadata sources (Spotify, iTunes, Deezer, Discogs).
    Uses the same matching pattern as the watchlist scanner: DB-first, then API search
    with fuzzy name matching. Stores all resolved IDs so source switching works instantly."""
    pending = database.get_liked_artists_pending_match(profile_id, limit=200)
    if not pending:
        return

    # Source → column mapping
    source_cols = {
        'spotify': 'spotify_artist_id',
        'itunes': 'itunes_artist_id',
        'deezer': 'deezer_artist_id',
        'discogs': 'discogs_artist_id',
        'musicbrainz': 'musicbrainz_artist_id',
    }
    id_cols = list(source_cols.values())

    # Reject known placeholder images and local server paths
    from core.metadata.artwork import is_placeholder_image_url

    def _valid_image(url):
        if not url or not url.strip():
            return None
        if is_placeholder_image_url(url):
            return None
        # Reject local media server paths (Plex/Jellyfin) — not loadable in browser
        if url.startswith('/') or url.startswith('\\'):
            return None
        if not url.startswith('http'):
            return None
        return url

    # Build search clients for each source
    from core.deezer_client import DeezerClient
    search_clients = {}
    if spotify_client and spotify_client.is_spotify_authenticated():
        search_clients['spotify'] = spotify_client
    try:
        search_clients['itunes'] = _get_itunes_client()
    except Exception as e:
        logger.debug("itunes client init failed: %s", e)
    try:
        search_clients['deezer'] = _get_deezer_client()
    except Exception as e:
        logger.debug("deezer client init failed: %s", e)
    try:
        dc = _get_discogs_client()
        # Only use Discogs if token is configured
        from core.settings import config_manager as _cm
        if _cm.get('discogs.token', ''):
            search_clients['discogs'] = dc
    except Exception as e:
        logger.debug("discogs client init failed: %s", e)
    try:
        search_clients['musicbrainz'] = _get_musicbrainz_client()
    except Exception as e:
        logger.debug("musicbrainz client init failed: %s", e)

    # Reuse watchlist scanner's fuzzy matching logic
    from core.watchlist_scanner import WatchlistScanner
    _normalize = WatchlistScanner._normalize_artist_name

    def _best_match(results, artist_name):
        """Pick best match from search results using name similarity (same as watchlist scanner)."""
        if not results:
            return None
        # Exact normalized match
        for r in results:
            if _normalize(r.name) == _normalize(artist_name):
                return r
        # Fuzzy scoring
        best = None
        best_sim = 0
        for r in results:
            # Simple normalized comparison
            n1 = _normalize(artist_name)
            n2 = _normalize(r.name)
            if n1 == n2:
                return r
            # Levenshtein-style similarity
            max_len = max(len(n1), len(n2))
            if max_len == 0:
                continue
            distance = sum(1 for a, b in zip(n1, n2, strict=False) if a != b) + abs(len(n1) - len(n2))
            sim = (max_len - distance) / max_len
            if sim > best_sim:
                best_sim = sim
                best = r
        if best and best_sim >= 0.85:
            return best
        return None

    api_calls = 0
    matched = 0
    capped = False

    for entry in pending:
        name = entry['artist_name']
        pool_id = entry['id']
        harvested_ids = {}
        best_image = None

        # Pre-load existing IDs from the entry itself
        for col in id_cols:
            if entry.get(col):
                harvested_ids[col] = entry[col]

        # --- DB STRATEGIES (free, no API calls) ---

        # 1. Library artists table
        try:
            conn = database._get_connection()
            cursor = conn.cursor()
            from core.library2.importer import normalize_name
            from core.library2.provider_ids import ARTIST_IDS_SQL
            # The catalogue's artist row under the per-source field names this
            # harvest already speaks, keyed by the stored fold (COLLATE NOCASE
            # is ASCII-only and missed every non-ASCII artist).
            cursor.execute(
                f"SELECT *, image_url AS thumb_url, {ARTIST_IDS_SQL}"
                f" FROM lib2_artists WHERE name_key = ? LIMIT 1",
                (normalize_name(name),))
            row = cursor.fetchone()
            if row:
                r = dict(row)
                # review 5 R5-C-3: ARTIST_IDS_SQL names these three deezer_id,
                # discogs_id and musicbrainz_id, so read them by those names
                lib_names = {'deezer_artist_id': 'deezer_id',
                             'discogs_artist_id': 'discogs_id',
                             'musicbrainz_artist_id': 'musicbrainz_id'}
                for col in id_cols:
                    value = r.get(col) or r.get(lib_names.get(col, col))
                    if value and col not in harvested_ids:
                        harvested_ids[col] = str(value)
                if _valid_image(r.get('thumb_url')):
                    best_image = r['thumb_url']
        except Exception as e:
            logger.debug("library artist lookup failed: %s", e)

        # 2. Watchlist artists
        try:
            conn = database._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM watchlist_artists WHERE artist_name = ? COLLATE NOCASE AND profile_id = ? LIMIT 1",
                (name, profile_id)
            )
            row = cursor.fetchone()
            if row:
                wl = dict(row)
                for col in id_cols:
                    if wl.get(col) and col not in harvested_ids:
                        harvested_ids[col] = str(wl[col])
                if _valid_image(wl.get('image_url')) and not best_image:
                    best_image = wl['image_url']
        except Exception as e:
            logger.debug("watchlist artist lookup failed: %s", e)

        # 3. Metadata cache (all sources)
        try:
            conn = database._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT entity_id, source, image_url FROM metadata_cache_entities WHERE entity_type = 'artist' AND name = ? COLLATE NOCASE",
                (name,)
            )
            for row in cursor.fetchall():
                col = source_cols.get(row['source'])
                if col and col not in harvested_ids:
                    harvested_ids[col] = row['entity_id']
                if _valid_image(row['image_url']) and not best_image:
                    best_image = row['image_url']
        except Exception as e:
            logger.debug("metadata cache lookup failed: %s", e)

        # --- API STRATEGIES (search each missing source) ---
        # Same pattern as watchlist scanner's _backfill_missing_ids
        for source, col in source_cols.items():
            if col in harvested_ids:
                continue  # Already have this source's ID
            client = search_clients.get(source)
            if not client:
                continue
            if api_calls >= 200:  # Hard cap per refresh cycle
                capped = True
                break
            try:
                results = client.search_artists(name, limit=5)
                best = _best_match(results, name)
                if best:
                    harvested_ids[col] = best.id
                    if hasattr(best, 'image_url') and _valid_image(best.image_url) and not best_image:
                        best_image = best.image_url
                api_calls += 1
                time.sleep(0.4)  # Rate limit breathing room
            except Exception as e:
                logger.debug(f"[Your Artists] {source} search failed for '{name}': {e}")
                api_calls += 1

        # Save all harvested IDs
        if harvested_ids:
            # Determine best active source/ID — prefer Spotify, then iTunes, Deezer, Discogs
            resolved_source = None
            resolved_id = None
            for src in ('spotify', 'itunes', 'deezer', 'discogs', 'musicbrainz'):
                col = source_cols[src]
                if col in harvested_ids:
                    resolved_source = src
                    resolved_id = harvested_ids[col]
                    break

            database.update_liked_artist_match(
                pool_id, active_source=resolved_source, active_source_id=resolved_id,
                image_url=best_image, all_ids=harvested_ids
            )
            matched += 1
        elif not capped:
            # nothing anywhere: try the others first next time. past the cap nobody
            # was asked about this one, so it isn't tried and keeps its place in front
            database.mark_liked_artist_match_attempted(pool_id)

    database.sync_liked_artists_watchlist_flags(profile_id)
    logger.info(f"[Your Artists] Matched {matched}/{len(pending)} artists to {len(search_clients)} sources ({api_calls} API calls)")

    # Image backfill: fetch images for matched artists that have IDs but no image
    _backfill_liked_artist_images(database, profile_id, search_clients)


def _backfill_liked_artist_images(database, profile_id: int, search_clients: dict):
    """Fetch images for matched artists missing artwork using their stored source IDs."""
    try:
        conn = database._get_connection()
        cursor = conn.cursor()
        from core.metadata.artwork import PLACEHOLDER_IMAGE_MARKERS

        # Built from the shared marker list so a newly discovered placeholder is
        # backfilled away here too, instead of only being rejected on write.
        placeholder_clause = " ".join(
            "OR image_url LIKE '%' || ? || '%'" for _ in PLACEHOLDER_IMAGE_MARKERS
        )
        # only rows this pass can fill: an artist with neither id was picked
        # again every run, and 100 of them kept every other artist waiting
        fillable = ["(deezer_artist_id IS NOT NULL AND deezer_artist_id != '')"]
        spotify = getattr(search_clients.get('spotify'), 'sp', None)
        if spotify:
            fillable.append("(spotify_artist_id IS NOT NULL AND spotify_artist_id != '')")
        cursor.execute(f"""
            SELECT id, artist_name, spotify_artist_id, itunes_artist_id, deezer_artist_id
            FROM liked_artists_pool
            WHERE profile_id = ? AND match_status = 'matched'
              AND (image_url IS NULL OR image_url = ''
                   {placeholder_clause}
                   OR image_url NOT LIKE 'http%')
              AND ({' OR '.join(fillable)})
            ORDER BY match_attempted_at IS NOT NULL, match_attempted_at, id
            LIMIT 100
        """, (profile_id, *PLACEHOLDER_IMAGE_MARKERS))
        rows = cursor.fetchall()
        if not rows:
            return

        logger.info(f"[Your Artists] Backfilling images for {len(rows)} artists...")
        filled = 0

        for row in rows:
            r = dict(row)
            image_url = None

            # Try Spotify artist lookup (has best images)
            if r.get('spotify_artist_id') and spotify:
                try:
                    artist_data = spotify.artist(r['spotify_artist_id'])
                    if artist_data and artist_data.get('images'):
                        image_url = artist_data['images'][0]['url']
                except Exception as e:
                    logger.debug("spotify artist image fetch failed: %s", e)
                time.sleep(0.3)

            # Try Deezer (direct image URL from ID)
            if not image_url and r.get('deezer_artist_id'):
                image_url = f"https://api.deezer.com/artist/{r['deezer_artist_id']}/image?size=big"

            if image_url:
                try:
                    cursor2 = conn.cursor()
                    cursor2.execute(
                        "UPDATE liked_artists_pool SET image_url = ? WHERE id = ?",
                        (image_url, r['id'])
                    )
                    # one at a time: kept open, the write lock was held through every wait
                    conn.commit()
                    filled += 1
                except Exception as e:
                    logger.debug("liked artist image update failed: %s", e)
            else:
                # no picture there: the ones without one yet go first next time
                database.mark_liked_artist_match_attempted(r['id'])

        if filled:
            logger.info(f"[Your Artists] Backfilled {filled}/{len(rows)} artist images")
    except Exception as e:
        logger.debug(f"[Your Artists] Image backfill error: {e}")
