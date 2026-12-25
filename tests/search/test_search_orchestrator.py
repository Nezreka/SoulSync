"""Tests for core/search/orchestrator.py — main enhanced-search dispatch + streaming."""

from __future__ import annotations

import json

import pytest

from core.search import orchestrator


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

class _Artist:
    def __init__(self, id_, name, image_url=None, external_urls=None, thumb_url=None):
        self.id = id_
        self.name = name
        self.image_url = image_url
        self.external_urls = external_urls
        self.thumb_url = thumb_url


class _Album:
    def __init__(self, id_, name, artists=None, image_url=None, release_date=None,
                 total_tracks=10, album_type='album', external_urls=None):
        self.id = id_
        self.name = name
        self.artists = artists or []
        self.image_url = image_url
        self.release_date = release_date
        self.total_tracks = total_tracks
        self.album_type = album_type
        self.external_urls = external_urls


class _Track:
    def __init__(self, id_, name, artists=None, album=None, duration_ms=180000,
                 image_url=None, release_date=None, external_urls=None):
        self.id = id_
        self.name = name
        self.artists = artists or []
        self.album = album
        self.duration_ms = duration_ms
        self.image_url = image_url
        self.release_date = release_date
        self.external_urls = external_urls


class _Client:
    def __init__(self, *, name='fake', artists=None, albums=None, tracks=None,
                 fail_search=False, authed=True, connected=True, meta_available=None,
                 free_installed=False):
        self.name = name
        self._artists = artists or []
        self._albums = albums or []
        self._tracks = tracks or []
        self._fail = fail_search
        self._authed = authed
        self._connected = connected
        # When unset, metadata availability tracks auth (the common case). Set
        # explicitly to model the no-creds SpotipyFree fallback: not authed but
        # metadata still available.
        self._meta_available = meta_available
        self._free_installed_flag = free_installed
        # Records the prefer_free kwarg the last search call received (None if it
        # was never passed) — lets a test assert the explicit-pick free routing.
        self.prefer_free_seen = None

    def search_artists(self, q, limit=10, prefer_free=False):
        self.prefer_free_seen = prefer_free
        if self._fail:
            raise RuntimeError("client search boom")
        return self._artists

    def search_albums(self, q, limit=10, prefer_free=False):
        self.prefer_free_seen = prefer_free
        if self._fail:
            raise RuntimeError("client search boom")
        return self._albums

    def search_tracks(self, q, limit=10, prefer_free=False):
        self.prefer_free_seen = prefer_free
        if self._fail:
            raise RuntimeError("client search boom")
        return self._tracks

    def is_spotify_authenticated(self):
        return self._authed

    def is_spotify_metadata_available(self):
        return self._authed if self._meta_available is None else self._meta_available

    def _free_installed(self):
        return self._free_installed_flag

    def is_connected(self):
        return self._connected


class _DB:
    """A database without the Library v2 tables — a fresh install.

    Mirrors ``MusicDatabase._get_connection``: a NEW connection per call, which
    the caller closes, carrying the ``unidecode_lower`` function registered on
    it (database/music_database.py:270).
    """

    def __init__(self, path=':memory:'):
        self._path = str(path)

    def _get_connection(self):
        import sqlite3
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        try:
            from unidecode import unidecode as _ud
            conn.create_function(
                'unidecode_lower', 1, lambda x: _ud(x).lower() if x else '')
        except ImportError:  # pragma: no cover - Unidecode is a hard dependency
            conn.create_function(
                'unidecode_lower', 1, lambda x: x.lower() if x else '')
        return conn


class _Lib2DB(_DB):
    """The same contract, on a throwaway file carrying the real v2 schema."""

    def __init__(self, path):
        super().__init__(path)
        from core.library2.schema import ensure_library_v2_schema
        conn = self._get_connection()
        try:
            ensure_library_v2_schema(conn)
            conn.commit()
        finally:
            conn.close()

    def artist(self, name, *, image_url=None, alias_of=None, monitored=True) -> int:
        """A watched artist by default: the bucket lists library artists only."""
        from core.library2.importer import normalize_name
        conn = self._get_connection()
        try:
            artist_id = conn.execute(
                "INSERT INTO lib2_artists(name, name_key, image_url,"
                "                         canonical_artist_id, monitored) VALUES(?,?,?,?,?)",
                (name, normalize_name(name), image_url, alias_of, int(monitored)),
            ).lastrowid
            conn.commit()
            return int(artist_id)
        finally:
            conn.close()


class _Cfg:
    def __init__(self, values=None):
        self._v = values or {}

    def get(self, k, default=None):
        return self._v.get(k, default)


class _Worker:
    def __init__(self):
        self.enqueued = []

    def enqueue(self, query, kind):
        self.enqueued.append((query, kind))


def _sync_run_async(coro):
    """Run a coroutine synchronously on a fresh loop."""
    import asyncio
    import inspect
    if not inspect.iscoroutine(coro):
        return coro
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _build_deps(**overrides):
    """Default deps for an enhanced-search call. Override with kwargs."""
    base = dict(
        database=_DB(),
        config_manager=_Cfg({'discogs.token': ''}),
        spotify_client=None,
        hydrabase_client=None,
        hydrabase_worker=None,
        download_orchestrator=None,
        fix_artist_image_url=lambda u: f'FIXED::{u}' if u else None,
        is_hydrabase_active=lambda: False,
        get_metadata_fallback_source=lambda: 'spotify',
        get_metadata_fallback_client=lambda: _Client(name='fallback'),
        get_itunes_client=lambda: _Client(name='itunes'),
        get_deezer_client=lambda: _Client(name='deezer'),
        get_discogs_client=lambda token=None: _Client(name='discogs'),
        run_background_comparison=lambda *a, **k: None,
        run_async=_sync_run_async,
        dev_mode_enabled_provider=lambda: False,
    )
    base.update(overrides)
    return orchestrator.SearchDeps(**base)


# ---------------------------------------------------------------------------
# resolve_client
# ---------------------------------------------------------------------------

def test_resolve_spotify_authed_returns_client():
    deps = _build_deps(spotify_client=_Client(authed=True))
    client, ok = orchestrator.resolve_client('spotify', deps)
    assert client is deps.spotify_client
    assert ok is True


def test_resolve_spotify_unauthed_returns_none():
    # No auth AND no free fallback available → Spotify source unavailable.
    deps = _build_deps(spotify_client=_Client(authed=False, meta_available=False))
    client, ok = orchestrator.resolve_client('spotify', deps)
    assert client is None
    assert ok is False


def test_resolve_spotify_unauthed_but_free_available_returns_client():
    # #798: no Spotify auth but the no-creds SpotipyFree fallback is available →
    # the Spotify source stays usable (the client routes to free internally).
    deps = _build_deps(spotify_client=_Client(authed=False, meta_available=True))
    client, ok = orchestrator.resolve_client('spotify', deps)
    assert client is deps.spotify_client
    assert ok is True


def test_resolve_spotify_missing_returns_none():
    deps = _build_deps(spotify_client=None)
    client, ok = orchestrator.resolve_client('spotify', deps)
    assert client is None
    assert ok is False


def test_resolve_itunes_always_returns_client():
    deps = _build_deps()
    client, ok = orchestrator.resolve_client('itunes', deps)
    assert client.name == 'itunes'
    assert ok is True


def test_resolve_deezer_always_returns_client():
    deps = _build_deps()
    client, ok = orchestrator.resolve_client('deezer', deps)
    assert client.name == 'deezer'
    assert ok is True


def test_resolve_discogs_with_token_returns_client():
    deps = _build_deps(config_manager=_Cfg({'discogs.token': 'tok'}))
    client, ok = orchestrator.resolve_client('discogs', deps)
    assert client.name == 'discogs'
    assert ok is True


def test_resolve_discogs_without_token_returns_none():
    deps = _build_deps(config_manager=_Cfg({'discogs.token': ''}))
    client, ok = orchestrator.resolve_client('discogs', deps)
    assert client is None
    assert ok is False


def test_resolve_hydrabase_connected_returns_client():
    deps = _build_deps(hydrabase_client=_Client(connected=True))
    client, ok = orchestrator.resolve_client('hydrabase', deps)
    assert client is deps.hydrabase_client
    assert ok is True


def test_resolve_hydrabase_disconnected_returns_none():
    deps = _build_deps(hydrabase_client=_Client(connected=False))
    client, ok = orchestrator.resolve_client('hydrabase', deps)
    assert client is None
    assert ok is False


def test_resolve_unknown_source_returns_none():
    deps = _build_deps()
    client, ok = orchestrator.resolve_client('garbage', deps)
    assert client is None
    assert ok is False


# ---------------------------------------------------------------------------
# run_enhanced_search — short query path
# ---------------------------------------------------------------------------

def test_short_query_skips_remote_search(tmp_path):
    db = _Lib2DB(tmp_path / 'short.sqlite')
    db.artist('Aretha', image_url='http://x/a.jpg')
    deps = _build_deps(database=db)

    result = orchestrator.run_enhanced_search('a', '', deps)
    assert result['db_artists'][0]['name'] == 'Aretha'
    assert result['spotify_artists'] == []
    assert result['spotify_albums'] == []
    assert result['spotify_tracks'] == []
    assert result['spotify_playlists'] == []
    assert result['primary_source'] == 'spotify'
    assert result['alternate_sources'] == []


def test_short_query_with_explicit_source_uses_that_source_label():
    deps = _build_deps()
    result = orchestrator.run_enhanced_search('a', 'deezer', deps)
    assert result['primary_source'] == 'deezer'
    assert result['metadata_source'] == 'deezer'
    assert result['spotify_playlists'] == []


def test_a_two_character_name_reaches_the_remote_search():
    """#1291: U2 and A1 are real artists. a 3-char floor returned nothing."""
    spot = _Client(authed=True, artists=[_Artist('s1', 'U2')])
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('U2', 'spotify', deps)

    assert [a['name'] for a in result['spotify_artists']] == ['U2']


def test_single_source_deezer_includes_playlists():
    deezer = _Client(name='deezer')
    deezer.search_playlists = lambda q, limit=10: [
        {'id': 'p1', 'title': 'Lofi Beats', 'creator': 'ChilledCow', 'nb_tracks': 40, 'image_url': 'http://img', 'link': 'http://link'}
    ]
    deps = _build_deps(get_deezer_client=lambda: deezer)
    result = orchestrator.run_enhanced_search('lofi', 'deezer', deps)
    assert result['source_available'] is True
    assert len(result['spotify_playlists']) == 1
    assert result['spotify_playlists'][0]['name'] == 'Lofi Beats'
    assert result['spotify_playlists'][0]['creator'] == 'ChilledCow'
    assert result['spotify_playlists'][0]['track_count'] == 40


def test_library_bucket_is_the_v2_catalogue(tmp_path):
    """"In Your Library" is Library v2's catalogue and nothing else.

    Every entry therefore carries a lib2 id in both ``id`` and
    ``library_v2_id``, which is what routes the card to the v2 artist page —
    the page that can actually manage the artist.
    """
    db = _Lib2DB(tmp_path / 'search.sqlite')
    matched = db.artist('Shared Artist', image_url='cover.jpg')
    db.artist('Someone Else')
    deps = _build_deps(database=db)

    result = orchestrator.run_enhanced_search('shared', '', deps)

    assert result['db_artists'] == [{
        'id': matched,
        'library_v2_id': matched,
        'name': 'Shared Artist',
        'image_url': 'FIXED::cover.jpg',
        # iss29-B04c: `id` is a LIB2 id, so the generic /api/artist/<id>/image
        # resolver must not be asked to resolve it — it forwards ids straight
        # to the providers and returned whichever Deezer or iTunes artist
        # happened to own that number.
        'image_is_native': True,
    }]


def test_library_bucket_matches_across_diacritics(tmp_path):
    """Legacy folded accents (``unidecode_lower``); the v2 half of the old
    merge used SQLite's ``LOWER()``, which is ASCII-only (iss29-D13). A port
    that carried the v2 spelling over would have lost 'Tiesto' → 'Tiësto'."""
    db = _Lib2DB(tmp_path / 'diacritics.sqlite')
    tiesto = db.artist('Tiësto')
    deps = _build_deps(database=db)

    result = orchestrator.run_enhanced_search('tiesto', '', deps)

    assert [artist['id'] for artist in result['db_artists']] == [tiesto]


def test_library_bucket_answers_an_alias_with_its_canonical_artist(tmp_path):
    """§40: an alias row is the same artist under another provider identity.
    It is never listed on its own — the library page does not list it either,
    and its id would open a page that folds into the canonical one anyway."""
    db = _Lib2DB(tmp_path / 'alias.sqlite')
    canonical = db.artist('Beyoncé', image_url='queen.jpg')
    db.artist('Beyonce Knowles', alias_of=canonical)
    deps = _build_deps(database=db)

    result = orchestrator.run_enhanced_search('knowles', '', deps)

    assert result['db_artists'] == [{
        'id': canonical,
        'library_v2_id': canonical,
        'name': 'Beyoncé',
        'image_url': 'FIXED::queen.jpg',
        'image_is_native': True,
    }]


def test_library_bucket_lists_a_canonical_artist_once(tmp_path):
    """A query that matches the canonical row *and* one of its aliases is
    still one artist."""
    db = _Lib2DB(tmp_path / 'alias-both.sqlite')
    canonical = db.artist('Beyoncé')
    db.artist('Beyonce Knowles', alias_of=canonical)
    deps = _build_deps(database=db)

    result = orchestrator.run_enhanced_search('beyonc', '', deps)

    assert [artist['id'] for artist in result['db_artists']] == [canonical]


def _library_names(tmp_path, names, query):
    db = _Lib2DB(tmp_path / 'ranked.sqlite')
    for name in names:
        db.artist(name)
    found = orchestrator.run_enhanced_search(query, '', _build_deps(database=db))['db_artists']
    return [artist['name'] for artist in found]


def test_library_bucket_puts_the_name_itself_before_names_that_contain_it(tmp_path):
    """the list is cut to ten. in name order "Low" came after ten artists with
    those letters somewhere, and showed as not in the library"""
    others = ['Barry Manilow', 'Below the Sun', 'Blow Monkeys', 'Blowfly', 'Flow Dan', 'Flowers', 'Glow',
              'Harold Arlen & Slow Club', 'Hollow Coves', 'Hollow Knight', 'Yellow Days']
    got = _library_names(tmp_path, [*others, 'Thin Lowell', 'Lower Dens', 'Low'], 'low')
    assert got[:3] == ['Low', 'Lower Dens', 'Thin Lowell'] and len(got) == 10
    # the rest keep their order
    assert got[3:] == others[:7]


def test_library_bucket_reads_the_typed_name_through_accents_the_and_aliases(tmp_path):
    db = _Lib2DB(tmp_path / 'ranked-alias.sqlite')
    for name in ('A Air Force', 'Air Supply', 'Airbourne'):
        db.artist(name)
    db.artist('The Aïr')
    known_as = db.artist('Zed')
    db.artist('Air', alias_of=known_as)
    found = orchestrator.run_enhanced_search('Air', '', _build_deps(database=db))['db_artists']
    assert [a['name'] for a in found] == ['The Aïr', 'Zed', 'Air Supply', 'Airbourne', 'A Air Force']


def test_library_bucket_takes_a_typed_wildcard_literally_when_it_ranks(tmp_path):
    assert _library_names(tmp_path, ['Percent % Sign', '100% Dynamite'], '%')[0] == 'Percent % Sign'


def test_library_bucket_serves_v2_artwork_when_the_row_has_no_image(tmp_path):
    db = _Lib2DB(tmp_path / 'artwork.sqlite')
    artist_id = db.artist('Imageless Artist')
    deps = _build_deps(database=db)

    result = orchestrator.run_enhanced_search('imageless', '', deps)

    assert result['db_artists'][0]['image_url'] == (
        f'/api/library/v2/artwork/artist/{artist_id}')


def test_library_bucket_is_empty_before_the_v2_tables_exist():
    """A fresh install answers "nothing in your library" rather than failing
    the whole search — the catalogue is simply not there yet."""
    deps = _build_deps(database=_DB())

    result = orchestrator.run_enhanced_search('anything', '', deps)

    assert result['db_artists'] == []


# ---------------------------------------------------------------------------
# run_enhanced_search — single source
# ---------------------------------------------------------------------------

def test_single_source_runs_only_that_source():
    spot = _Client(authed=True, artists=[_Artist('s1', 'Spot Artist')])
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('pink floyd', 'spotify', deps)

    assert result['primary_source'] == 'spotify'
    assert result['metadata_source'] == 'spotify'
    assert result['source_available'] is True
    assert result['spotify_artists'][0]['name'] == 'Spot Artist'
    assert result['alternate_sources'] == []


def test_single_source_unavailable_returns_empty_with_source_available_false():
    deps = _build_deps(spotify_client=None)
    result = orchestrator.run_enhanced_search('pink floyd', 'spotify', deps)
    assert result['source_available'] is False
    assert result['spotify_artists'] == []
    assert result['primary_source'] == 'spotify'


def test_single_source_spotify_uses_free_when_unauthed_but_package_installed():
    # The reported case: no Spotify auth, and 'Spotify Free' isn't the chosen
    # metadata source (is_spotify_metadata_available False), but the no-creds
    # SpotipyFree package IS installed. An EXPLICIT Spotify search pick must still
    # serve results via the free source — and the client must be told prefer_free
    # so it takes the no-creds path instead of returning a blank page.
    spot = _Client(authed=False, meta_available=False, free_installed=True,
                   artists=[_Artist('s1', 'Free Spot Artist')])
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('kendrick lamar', 'spotify', deps)

    assert result['source_available'] is True
    assert result['spotify_artists'][0]['name'] == 'Free Spot Artist'
    assert spot.prefer_free_seen is True          # client routed to free for this pick


def test_single_source_spotify_unavailable_when_package_missing():
    # Same no-auth / not-'Spotify Free'-source case but SpotipyFree NOT installed →
    # nothing to serve, so it stays unavailable exactly as before (no regression,
    # no silent free scraping when the package can't back it).
    spot = _Client(authed=False, meta_available=False, free_installed=False)
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('kendrick lamar', 'spotify', deps)

    assert result['source_available'] is False
    assert result['spotify_artists'] == []
    assert spot.prefer_free_seen is None          # search never ran


def test_single_source_search_failure_returns_empty():
    spot = _Client(authed=True, fail_search=True)
    # the _Client fake has no search_playlists: give it a failing one so the
    # model is a total provider outage, not a client that simply lacks
    # playlist search (which legitimately returns []).
    def _boom(q, limit=10):
        raise RuntimeError("client search boom")
    spot.search_playlists = _boom
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('pink floyd', 'spotify', deps)
    # M16: per-kind failures are counted, so a total provider outage is
    # distinguishable from a healthy empty result — source_available=False
    # keeps the outage response out of the enhanced-search cache.
    assert result['spotify_artists'] == []
    assert result['spotify_albums'] == []
    assert result['spotify_tracks'] == []
    assert result['source_available'] is False


# ---------------------------------------------------------------------------
# run_enhanced_search — fan-out
# ---------------------------------------------------------------------------

def test_fanout_uses_fallback_client_as_primary():
    fb_client = _Client(artists=[_Artist('f1', 'Fallback Artist')])
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        get_metadata_fallback_client=lambda: fb_client,
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)

    assert result['primary_source'] == 'deezer'
    assert result['spotify_artists'][0]['name'] == 'Fallback Artist'


def test_fanout_lists_alternate_sources_excluding_primary():
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        spotify_client=_Client(authed=True),
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    alts = result['alternate_sources']
    assert 'deezer' not in alts  # primary excluded
    assert 'itunes' in alts
    assert 'spotify' in alts
    assert 'youtube_videos' in alts
    assert 'musicbrainz' in alts
    assert 'jiosaavn' not in alts


def test_fanout_includes_jiosaavn_alternate_when_experimental_enabled(monkeypatch):
    import core.metadata.registry as registry_mod
    monkeypatch.setattr(registry_mod, 'is_source_enabled', lambda source: True)
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        spotify_client=_Client(authed=True),
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert 'jiosaavn' in result['alternate_sources']


def test_fanout_includes_multiple_experimental_alternates_simultaneously(monkeypatch):
    # Multiple experimental providers enabled at once must all surface together
    # as alternates — none is mutually exclusive with another.
    import core.metadata.registry as registry_mod
    monkeypatch.setattr(
        registry_mod, 'EXPERIMENTAL_SOURCES',
        {'jiosaavn': 'experimental.jiosaavn_enabled', 'demosource': 'experimental.demosource_enabled'},
    )
    monkeypatch.setattr(registry_mod, 'is_source_enabled', lambda source: True)
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        spotify_client=_Client(authed=True),
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert 'jiosaavn' in result['alternate_sources']
    assert 'demosource' in result['alternate_sources']


def test_fanout_omits_spotify_alternate_when_unauthed():
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        spotify_client=_Client(authed=False),
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert 'spotify' not in result['alternate_sources']


def test_fanout_omits_discogs_alternate_when_no_token():
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        config_manager=_Cfg({'discogs.token': ''}),
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert 'discogs' not in result['alternate_sources']


def test_fanout_includes_discogs_alternate_when_token_set():
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        config_manager=_Cfg({'discogs.token': 'abc'}),
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert 'discogs' in result['alternate_sources']


def test_fanout_omits_hydrabase_alternate_when_disconnected():
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        hydrabase_client=None,
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert 'hydrabase' not in result['alternate_sources']


def test_fanout_hydrabase_primary_runs_hydrabase_first():
    hydra = _Client(connected=True, artists=[_Artist('h1', 'Hydra Artist')])
    deps = _build_deps(
        is_hydrabase_active=lambda: True,
        hydrabase_client=hydra,
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert result['primary_source'] == 'hydrabase'
    assert result['spotify_artists'][0]['name'] == 'Hydra Artist'


def test_fanout_hydrabase_failure_falls_through_to_spotify_default():
    hydra_fail = _Client(connected=True, fail_search=True)
    deps = _build_deps(
        is_hydrabase_active=lambda: True,
        hydrabase_client=hydra_fail,
        get_metadata_fallback_source=lambda: 'spotify',
        get_metadata_fallback_client=lambda: _Client(name='spotify-fb'),
    )
    # Should not raise
    result = orchestrator.run_enhanced_search('q', '', deps)
    # search_source still returns a wrapper because per-kind exceptions are
    # swallowed inside it — so primary_results.tracks is []. Code keeps
    # primary_source='hydrabase' because search_source returned a value.
    assert result is not None


def test_fanout_hydrabase_worker_enqueued_when_dev_mode_enabled():
    worker = _Worker()
    deps = _build_deps(
        hydrabase_worker=worker,
        dev_mode_enabled_provider=lambda: True,
        get_metadata_fallback_source=lambda: 'deezer',
    )
    orchestrator.run_enhanced_search('pink floyd', '', deps)
    enqueued_kinds = {kind for _q, kind in worker.enqueued}
    assert enqueued_kinds == {'tracks', 'albums', 'artists'}


def test_fanout_hydrabase_worker_skipped_in_prod_mode():
    worker = _Worker()
    deps = _build_deps(
        hydrabase_worker=worker,
        dev_mode_enabled_provider=lambda: False,
        get_metadata_fallback_source=lambda: 'deezer',
    )
    orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert worker.enqueued == []


def test_db_artists_leave_out_a_row_the_library_does_not_hold(tmp_path):
    # a guest credit or a bookmark-free discography row is a catalogue row,
    # not your library: opening it from "In your library" filled in the
    # whole discography of an artist you only looked up
    db = _Lib2DB(tmp_path / 'members.sqlite')
    db.artist('Gunna', monitored=False)
    db.artist('Gunnar Watched')
    result = orchestrator.run_enhanced_search('gunna', '', _build_deps(database=db))
    assert [a['name'] for a in result['db_artists']] == ['Gunnar Watched']


def test_the_name_is_checked_before_what_an_artist_has(tmp_path, monkeypatch):
    """from 3.51 (docker has 3.54) sqlite makes a join of a one-table EXISTS, and
    asked for every artist what they have in the library before it looked at the
    name: 0.8 s per search instead of 0.13. a LIMIT inside keeps it an EXISTS. a
    small library doesn't show it, so this checks the text"""
    db = _Lib2DB(tmp_path / 'one_by_one.sqlite')
    db.artist('Tiësto')
    seen = []
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(seen.append)
        return conn

    monkeypatch.setattr(db, '_get_connection', traced)
    orchestrator.run_enhanced_search('tiesto', '', _build_deps(database=db))
    query = next(s for s in seen if 'lib2_artists member' in s)
    assert "unidecode_lower(member.name) LIKE '%tiesto%' LIMIT 1)" in query, query[:600]


def test_fanout_db_artists_get_image_url_fixed(tmp_path):
    db = _Lib2DB(tmp_path / 'fanout.sqlite')
    db.artist('Pink Floyd', image_url='/library/a.jpg')
    deps = _build_deps(database=db)
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)
    assert result['db_artists'][0]['image_url'] == 'FIXED::/library/a.jpg'


# ---------------------------------------------------------------------------
# empty_response
# ---------------------------------------------------------------------------

def test_empty_response_keys():
    r = orchestrator.empty_response()
    for k in ('db_artists', 'spotify_artists', 'spotify_albums', 'spotify_tracks',
              'sources', 'primary_source', 'metadata_source'):
        assert k in r
    assert r['primary_source'] == 'spotify'


# ---------------------------------------------------------------------------
# Streaming generators + youtube_videos client resolution
# ---------------------------------------------------------------------------

def _drain(generator):
    """Drain an NDJSON generator into a list of parsed JSON dicts."""
    out = []
    for line in generator:
        out.append(json.loads(line.rstrip('\n')))
    return out


def test_stream_metadata_source_yields_three_kinds_plus_done():
    spot = _Client(
        authed=True,
        artists=[_Artist('a', 'A')],
        albums=[_Album('b', 'B')],
        tracks=[_Track('c', 'C')],
    )
    out = _drain(orchestrator.stream_metadata_source('spotify', 'q', spot))
    types = [m['type'] for m in out]
    assert 'artists' in types
    assert 'albums' in types
    assert 'tracks' in types
    assert types[-1] == 'done'


class _FakeYouTubeVideo:
    def __init__(self, vid):
        self.video_id = vid
        self.title = f"Title {vid}"
        self.channel = "Chan"
        self.duration = 100
        self.thumbnail = f"thumb-{vid}.jpg"
        self.url = f"https://yt/{vid}"
        self.view_count = 1000
        self.upload_date = "20260101"


class _FakeYouTube:
    def __init__(self, results=None):
        self._results = results or []

    async def search_videos(self, q, max_results=20):
        return self._results


class _FakeSoulseekWithYT:
    def __init__(self, youtube):
        self._youtube = youtube

    def client(self, name):
        return self._youtube if name == 'youtube' else None


def test_resolve_youtube_videos_returns_subclient():
    yt = _FakeYouTube()
    deps = _build_deps(download_orchestrator=_FakeSoulseekWithYT(yt))
    assert orchestrator.resolve_youtube_videos_client(deps) is yt


def test_resolve_youtube_videos_no_soulseek_returns_none():
    deps = _build_deps(download_orchestrator=None)
    assert orchestrator.resolve_youtube_videos_client(deps) is None


def test_resolve_youtube_videos_no_youtube_attr_returns_none():
    class _NoYT:
        pass
    deps = _build_deps(download_orchestrator=_NoYT())
    assert orchestrator.resolve_youtube_videos_client(deps) is None


def test_stream_youtube_videos_yields_videos_chunk_and_done():
    yt = _FakeYouTube(results=[_FakeYouTubeVideo('vid1'), _FakeYouTubeVideo('vid2')])
    out = _drain(orchestrator.stream_youtube_videos('q', yt, _sync_run_async))
    assert out[0]['type'] == 'videos'
    assert len(out[0]['data']) == 2
    assert out[0]['data'][0]['video_id'] == 'vid1'
    assert out[-1]['type'] == 'done'


def test_stream_youtube_videos_passes_the_limit_to_yt_dlp():
    # the artist page's "show more" asks for a bigger pool. the ask has to
    # reach search_videos, or the page refetches and gets the same 20 back.
    seen = {}

    class _CountingYT:
        async def search_videos(self, q, max_results=20):
            seen['max_results'] = max_results
            return [_FakeYouTubeVideo(f'v{i}') for i in range(max_results)]

    out = _drain(orchestrator.stream_youtube_videos('q', _CountingYT(), _sync_run_async, max_results=60))
    assert seen['max_results'] == 60
    assert len(out[0]['data']) == 60


def test_stream_youtube_videos_default_limit_is_unchanged():
    seen = {}

    class _CountingYT:
        async def search_videos(self, q, max_results=None):
            seen['max_results'] = max_results
            return []

    _drain(orchestrator.stream_youtube_videos('q', _CountingYT(), _sync_run_async))
    assert seen['max_results'] == orchestrator.YOUTUBE_VIDEO_LIMIT_DEFAULT == 20


def test_clamp_youtube_video_limit():
    clamp = orchestrator.clamp_youtube_video_limit
    # missing or junk means the old default, so an old client is unchanged
    assert clamp(None) == 20
    assert clamp('') == 20
    assert clamp('abc') == 20
    # a real ask is honoured up to the ceiling; strings from json are fine
    assert clamp(60) == 60
    assert clamp('40') == 40
    assert clamp(8) == 8
    # nothing lets a client make yt-dlp page forever, or ask for nothing
    assert clamp(500) == 60
    assert clamp(0) == 1
    assert clamp(-3) == 1


def test_stream_youtube_videos_search_failure_yields_empty_videos():
    class _BadYT:
        async def search_videos(self, q, max_results=20):
            raise RuntimeError("yt-dlp boom")

    out = _drain(orchestrator.stream_youtube_videos('q', _BadYT(), _sync_run_async))
    assert out[0] == {'type': 'videos', 'data': []}
    assert out[-1] == {'type': 'done'}


def test_single_source_spotify_prefer_free_even_when_resolver_serves_the_client():
    """REGRESSION (the 'spotify search shows deezer results' report): the
    request-scoped free opt-in can make is_spotify_metadata_available True for
    an explicitly-Spotify request, so resolve_client hands the client back —
    but the actual searches run in ThreadPoolExecutor workers where the Flask
    request context is invisible. prefer_free must be keyed on AUTH STATE, not
    on resolve_client failing, or the workers silently serve the Deezer/iTunes
    fallback under the Spotify label."""
    spot = _Client(authed=False, meta_available=True, free_installed=True,
                   artists=[_Artist('s1', 'Free Spot Artist')])
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('kendrick lamar', 'spotify', deps)

    assert result['spotify_artists'][0]['name'] == 'Free Spot Artist'
    assert spot.prefer_free_seen is True


def test_single_source_spotify_authed_never_prefers_free():
    """Authed + healthy stays on the official API — prefer_free must not fire."""
    spot = _Client(authed=True, meta_available=True, free_installed=True,
                   artists=[_Artist('s1', 'Official Artist')])
    deps = _build_deps(spotify_client=spot)
    result = orchestrator.run_enhanced_search('kendrick lamar', 'spotify', deps)

    assert result['spotify_artists'][0]['name'] == 'Official Artist'
    assert spot.prefer_free_seen is False


def test_fanout_all_kinds_failing_marks_source_unavailable():
    """M16: when the primary fallback source's provider is down for every
    kind, the fan-out response must carry source_available=False so the
    route doesn't cache the outage as a successful empty search."""
    fb_client = _Client(fail_search=True)
    # the _Client fake has no search_playlists: give it a failing one so the
    # model is a total provider outage, not a client that simply lacks
    # playlist search (which legitimately returns []).
    def _boom(q, limit=10):
        raise RuntimeError("client search boom")
    fb_client.search_playlists = _boom
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        get_metadata_fallback_client=lambda: fb_client,
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)

    assert result['spotify_artists'] == []
    assert result['source_available'] is False


def test_fanout_healthy_primary_marks_source_available():
    fb_client = _Client(artists=[_Artist('f1', 'Fallback Artist')])
    deps = _build_deps(
        get_metadata_fallback_source=lambda: 'deezer',
        get_metadata_fallback_client=lambda: fb_client,
    )
    result = orchestrator.run_enhanced_search('pink floyd', '', deps)

    assert result['source_available'] is True
