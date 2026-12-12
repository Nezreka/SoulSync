"""Cover Art Filler — the scan's own decisions, against the Library-v2 catalogue.

These tests used to build a hand-rolled ``artists``/``albums``/``tracks`` schema
and monkeypatch ``get_client_for_source``/``get_primary_source`` on the job
module. Both are gone: the scan walks ``active_album_subjects`` and asks
``core.library2.provider_adapters.fetch_artwork_url`` for a URL, and the
per-source client walk it replaced has been deleted from the job along with the
search-result matching helpers it used.

That split is why this file is now shorter. *Which* provider answers, in what
order, and whether a fuzzy search result may be trusted are properties of
``fetch_artwork_url`` and ``core.metadata.art_lookup``, tested in
``tests/library2/test_provider_adapters.py``. What is still this job's own is
the decision to raise a finding at all: DB image, embedded art, and cover.jpg
sidecar, each checked against the path the file actually lives at.
"""

import pytest
import sqlite3
import sys
import types
from types import SimpleNamespace

# Stub optional Spotify dependency so metadata_service can import in tests.
if 'spotipy' not in sys.modules:
    spotipy = types.ModuleType('spotipy')
    oauth2 = types.ModuleType('spotipy.oauth2')

    class _DummySpotify:
        pass

    class _DummyOAuth:
        pass

    spotipy.Spotify = _DummySpotify
    oauth2.SpotifyOAuth = _DummyOAuth
    oauth2.SpotifyClientCredentials = _DummyOAuth
    spotipy.oauth2 = oauth2
    sys.modules['spotipy'] = spotipy
    sys.modules['spotipy.oauth2'] = oauth2

if 'core.settings' not in sys.modules:
    config_mod = types.ModuleType('config')
    settings_mod = types.ModuleType('core.settings')

    class _DummyConfigManager:
        def get(self, key, default=None):
            return default

        def get_active_media_server(self):
            return "plex"

    settings_mod.config_manager = _DummyConfigManager()
    config_mod.settings = settings_mod
    sys.modules['config'] = config_mod
    sys.modules['core.settings'] = settings_mod

from core.library2.provider_adapters import ArtworkProviderResult
from core.repair_jobs import missing_cover_art as mca


_REAL_NAME_SEARCH = mca._artist_art_by_name



@pytest.fixture(autouse=True)
def _fresh_signatures(monkeypatch):
    # these tests change rows between runs and expect the next run to see it;
    # reuse across runs has its own tests (test_album_signature_reuse.py)
    from core.library2 import album_changes as _ac
    monkeypatch.setattr(_ac, "SIGNATURE_REUSE_S", 0.0)

@pytest.fixture(autouse=True)
def _no_artist_name_search(monkeypatch):
    """the name-search fallback talks to real clients; tests opt in"""
    monkeypatch.setattr(mca, '_artist_art_by_name', lambda *a, **k: (None, None))


def _found(url='https://img/found', source='spotify'):
    return ArtworkProviderResult(
        kind='album', source=source, provider_entity_id='sp-album', url=url)


def _make_db(*, album_image='', file_path=None, album_external_ids='{}'):
    from core.library2.schema import ensure_library_v2_schema

    class SharedConnection(sqlite3.Connection):
        def close(self):  # This fixture lends its one in-memory database to readers/writers.
            pass
    conn = sqlite3.connect(':memory:', factory=SharedConnection)
    conn.row_factory = sqlite3.Row
    ensure_library_v2_schema(conn)
    conn.execute(
        "INSERT INTO lib2_artists (id, name, sort_name, image_url) "
        "VALUES (1, 'Artist', 'Artist', 'https://artist/thumb')")
    conn.execute(
        "INSERT INTO lib2_albums (id, primary_artist_id, title, image_url, external_ids) "
        "VALUES (1, 1, 'Album', ?, ?)", (album_image, album_external_ids))
    conn.execute(
        "INSERT INTO lib2_tracks (id, album_id, title, track_number) "
        "VALUES (1, 1, 'Track', 1)")
    if file_path:
        conn.execute(
            "INSERT INTO lib2_track_files (track_id, path, format, is_primary) "
            "VALUES (1, ?, 'flac', 1)", (file_path,))
    conn.commit()
    return conn


def _make_context(conn, **settings):
    values = {'features.library_v2': True, **settings}
    findings = []
    return SimpleNamespace(
        db=SimpleNamespace(_get_connection=lambda: conn),
        config_manager=SimpleNamespace(
            get=lambda key, default=None: values.get(key, default)),
        check_stop=lambda: False,
        wait_if_paused=lambda: False,
        update_progress=lambda *args, **kwargs: None,
        report_progress=lambda *args, **kwargs: None,
        # Mirror real `_create_finding` contract: True on insert.
        create_finding=lambda **kwargs: (findings.append(kwargs) or True),
        findings=findings,
    )


def _patch_disk(monkeypatch, *, resolved, embedded, sidecar, record=None):
    monkeypatch.setattr('core.library2.paths.resolve_lib2_path',
                        lambda raw, **k: resolved(raw) if callable(resolved) else resolved)
    monkeypatch.setattr('core.metadata.art_apply.file_has_embedded_art',
                        lambda p: (record.append(p) if record is not None else None) or embedded)
    monkeypatch.setattr('core.metadata.art_apply.folder_has_cover_sidecar',
                        lambda d: (record.append(d) if record is not None else None) or sidecar)
    monkeypatch.setattr('core.library2.tag_cache.read_tag_snapshot',
                        lambda p: (record.append(p) if record is not None else None) or {'has_cover_art': embedded, 'cover_sidecar': sidecar})


def _patch_artwork(monkeypatch, album=None, artist=None, calls=None):
    def fake(kind, **kwargs):
        if calls is not None:
            calls.append((kind, kwargs))
        return album if kind == 'album' else artist

    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url', fake)


# ── which sources the job asks for, and in what order ────────────────────────

def test_prefer_source_leads_the_configured_order(monkeypatch):
    """The job's own ``prefer_source`` setting goes to the FRONT of the order it
    hands the adapter, and does not appear twice."""
    conn = _make_db(file_path='/music/Album/01.flac')
    context = _make_context(
        conn,
        **{'repair.jobs.missing_cover_art.settings': {'prefer_source': 'spotify'},
           'metadata_enhancement.album_art_order': ['itunes', 'spotify', 'deezer']})
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    calls = []
    _patch_artwork(monkeypatch, album=_found(), calls=calls)

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 1
    album_call = next(kwargs for kind, kwargs in calls if kind == 'album')
    assert album_call['source_order'] == ('spotify', 'itunes', 'deezer')


def test_configured_art_order_is_passed_through_unchanged(monkeypatch):
    """`album_art_order` is the same 'cover art sources' notion the Re-tag job
    and the post-process embed honour."""
    conn = _make_db(file_path='/music/Album/01.flac')
    context = _make_context(
        conn, **{'metadata_enhancement.album_art_order': ['itunes', 'deezer']})
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    calls = []
    _patch_artwork(monkeypatch, album=_found(url='https://configured/art.jpg'), calls=calls)

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 1
    album_call = next(kwargs for kind, kwargs in calls if kind == 'album')
    assert album_call['source_order'] == ('itunes', 'deezer')
    assert context.findings[0]['details']['found_artwork_url'] == 'https://configured/art.jpg'


def test_artist_art_is_only_offered_when_it_differs(monkeypatch):
    """Pache711: artist art is a separate, independently applyable target — but
    offering the image the artist already has would be a no-op finding."""
    conn = _make_db(file_path='/music/Album/01.flac')
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    _patch_artwork(
        monkeypatch, album=_found(),
        artist=ArtworkProviderResult(kind='artist', source='spotify',
                                     provider_entity_id='sp-artist',
                                     url='https://artist/thumb'))

    mca.MissingCoverArtJob().scan(context)

    assert context.findings[0]['details']['found_artist_url'] is None


# ── disk-art check must run on the RESOLVED path (flags-every-album bug) ─────

def test_scan_checks_disk_art_on_resolved_path(monkeypatch):
    """The stored path may only resolve via mapping. Checking the raw path
    failed on every path-mapped setup and flagged the whole library, while the
    apply — which resolves — found the art sitting right there."""
    conn = _make_db(album_image='https://has/thumb', file_path='/plex/raw/song.flac')
    context = _make_context(conn)
    checked = []
    _patch_disk(
        monkeypatch,
        resolved=lambda raw: '/resolved/song.flac' if raw == '/plex/raw/song.flac' else None,
        embedded=True, sidecar=True, record=checked)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(context)

    assert checked[0] == '/resolved/song.flac'   # resolved, not raw
    assert result.findings_created == 0          # embedded + cover.jpg → not flagged


def test_unresolvable_path_is_not_claimed_as_missing_art(monkeypatch):
    """An unreachable file cannot be said to lack art — don't false-flag it."""
    conn = _make_db(album_image='https://has/thumb', file_path='/gone/song.flac')
    context = _make_context(conn)
    called = []
    _patch_disk(monkeypatch, resolved=None, embedded=False, sidecar=False, record=called)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 0   # thumb present, disk unknown → not flagged
    assert called == []                   # never checked art on a None path


def test_album_with_art_everywhere_is_not_flagged(monkeypatch):
    """Boulder: don't flag albums that already have art."""
    conn = _make_db(album_image='https://has/thumb', file_path='/music/Album/01.flac')
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=True, sidecar=True)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 0
    assert result.skipped == 1


def test_a_blank_catalogue_image_is_a_gap_of_its_own(monkeypatch):
    """Art on disk does not cover an empty ``lib2_albums.image_url``: that is
    what the library grid draws, so the album renders blank there. The legacy
    scan treated the DB thumb as a cache and stayed quiet; the native one names
    the gap, and ``details`` says which of the three it is."""
    conn = _make_db(album_image='', file_path='/music/Album/01.flac')
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=True, sidecar=True)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 1
    details = context.findings[0]['details']
    assert (details['db_missing'], details['embed_missing'],
            details['sidecar_from_embedded']) == (True, False, False)


def test_embedded_art_but_no_cover_jpg_is_flagged(monkeypatch):
    """Sokhi: files have embedded art but no cover.jpg. Flagged so the filler
    writes the sidecar — even when no provider offers a URL, because the apply
    extracts the embedded art instead."""
    conn = _make_db(album_image='https://has/thumb', file_path='/music/Album/01.flac')
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=True, sidecar=False)
    _patch_artwork(monkeypatch, album=None)   # provider finds nothing

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 1
    assert context.findings[0]['details']['sidecar_from_embedded'] is True
    # #2202: the library's own cover is the first pick when it has one
    assert context.findings[0]['details']['artwork_source'] == 'library'


def test_files_genuinely_without_art_are_flagged(monkeypatch):
    conn = _make_db(album_image='', file_path='/music/Album/01.flac')
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    _patch_artwork(monkeypatch, album=_found(url='https://img/x'))

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 1
    assert context.findings[0]['entity_id'] == 'lib2:1'


def test_an_album_with_no_files_is_not_this_job(monkeypatch):
    """``active_album_subjects`` requires an active file. A fileless release is
    a wanted one, and its image is the enrichment workers' job — this scan is
    about art on disk and the catalogue entry beside it."""
    conn = _make_db(album_image='', file_path=None)
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(context)

    assert result.scanned == 0
    assert result.findings_created == 0


def test_unresolved_path_falls_back_to_raw_when_the_file_is_really_there(
        tmp_path, monkeypatch):
    """Docker case (Sokhi): the mapping layer returns nothing, but the stored
    path is already a real file inside the container. Use it as-is, or the
    album's folder never gets looked at."""
    track = tmp_path / 'Album' / '01.flac'
    track.parent.mkdir()
    track.write_bytes(b'')
    conn = _make_db(album_image='https://has/thumb', file_path=str(track))
    context = _make_context(conn)
    monkeypatch.setattr('core.library2.paths.resolve_lib2_path', lambda raw, **k: None)
    monkeypatch.setattr('core.metadata.art_apply.file_has_embedded_art', lambda p: True)
    monkeypatch.setattr('core.library2.tag_cache.read_tag_snapshot', lambda p: {'has_cover_art': True, 'cover_sidecar': False})
    _patch_artwork(monkeypatch, album=None)   # real folder has no cover.jpg

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 1
    assert context.findings[0]['details']['sidecar_from_embedded'] is True


def test_cover_art_download_off_stops_the_sidecar_flag(monkeypatch):
    """With sidecar writing disabled, a missing cover.jpg is not a gap."""
    conn = _make_db(album_image='https://has/thumb', file_path='/music/Album/01.flac')
    context = _make_context(conn, **{'metadata_enhancement.cover_art_download': False})
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=True, sidecar=False)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(context)

    assert result.findings_created == 0
    assert result.skipped == 1


def test_an_artist_no_provider_id_reaches_is_found_by_name(monkeypatch):
    """3.6.1 searched artist photos by name. v2 asked by provider id only, so
    an artist with no ids never got a photo offered. #2169: only an artist
    with no photo at all gets one suggested"""
    conn = _make_db(file_path='/music/Album/01.flac')
    conn.execute("UPDATE lib2_artists SET image_url=''")
    conn.commit()
    context = _make_context(conn)
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    _patch_artwork(monkeypatch, album=_found(), artist=None)
    monkeypatch.setattr(mca, '_artist_art_by_name',
                        lambda name, *a, **k: ('https://by-name/artist.jpg', 'deezer')
                        if name == 'Artist' else (None, None))

    mca.MissingCoverArtJob().scan(context)

    details = context.findings[0]['details']
    assert details['found_artist_url'] == 'https://by-name/artist.jpg'
    assert details['artist_artwork_source'] == 'deezer'


def test_the_name_search_takes_only_an_exact_name(monkeypatch):
    class _Client:
        def search_artists(self, name, limit=5):
            return [{'name': 'Artistic Collective', 'image_url': 'https://wrong'},
                    {'name': 'The Artist', 'image_url': 'https://right'}]

    import core.metadata_service as ms
    monkeypatch.setattr(ms, 'get_client_for_source', lambda source: _Client())
    assert _REAL_NAME_SEARCH('Artist', ['deezer']) == ('https://right', 'deezer')
    assert _REAL_NAME_SEARCH('Nobody', ['deezer']) == (None, None)


# ── a whole-library run judges the changed albums only (album_changes) ───────

def _three_album_db():
    conn = _make_db(file_path='/music/A1/01.flac')
    for album_id in (2, 3):
        conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title, image_url, external_ids) "
                     "VALUES (?, 1, ?, '', '{}')", (album_id, f'Album {album_id}'))
        conn.execute("INSERT INTO lib2_tracks (id, album_id, title, track_number) VALUES (?, ?, 'T', 1)",
                     (album_id, album_id))
        conn.execute("INSERT INTO lib2_track_files (track_id, path, format, is_primary) "
                     "VALUES (?, ?, 'flac', 1)", (album_id, f'/music/A{album_id}/01.flac'))
    conn.commit()
    return conn


def _warm(conn, monkeypatch):
    """one plain run reads every file's tags into the cache, as the library's
    scans have long done: an album with unread tags is never remembered as
    judged (album_changes), so the runs after this one are the ones measured"""
    _run(conn, monkeypatch)
    assert conn.execute("SELECT COUNT(*) FROM lib2_track_files"
                        " WHERE COALESCE(tags_json,'') IN ('', '{}', 'null')").fetchone()[0] == 0


def _run(conn, monkeypatch, changes=None, progress=None):
    context = _make_context(conn)
    context.album_changes = changes
    if progress is not None:
        context.update_progress = lambda done, total: progress.append((done, total))
    seen = []
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False, record=seen)
    _patch_artwork(monkeypatch, album=_found())
    result = mca.MissingCoverArtJob().scan(context)
    return result, {p.split('/')[2] for p in seen if p.startswith('/music/')}


def test_a_changed_albums_run_reads_only_the_changed_albums(monkeypatch):
    from core.library2.album_changes import AlbumChanges
    conn = _three_album_db()
    _warm(conn, monkeypatch)
    db = SimpleNamespace(_get_connection=lambda: conn)

    first = AlbumChanges(db, 'missing_cover_art', {}, now=1000.0)
    result, read = _run(conn, monkeypatch, first)
    assert result.scanned == 3 and read == {'A1', 'A2', 'A3'}
    first.record_run(now=1001.0)

    unchanged = AlbumChanges(db, 'missing_cover_art', {}, now=2000.0)
    result, read = _run(conn, monkeypatch, unchanged)
    assert result.scanned == 0 and read == set()

    conn.execute("UPDATE lib2_albums SET image_url='https://new/cover' WHERE id=2")
    conn.commit()
    changed = AlbumChanges(db, 'missing_cover_art', {}, now=3000.0)
    result, read = _run(conn, monkeypatch, changed)
    assert result.scanned == 1 and read == {'A2'}


def test_a_whole_pass_cut_short_goes_on_after_the_last_whole_chunk(monkeypatch):
    from core.library2.album_changes import AlbumChanges
    from core.library2 import maintenance_subjects as ms
    monkeypatch.setattr(ms, 'ALBUM_CHUNK', 1)
    conn = _three_album_db()
    _warm(conn, monkeypatch)
    db = SimpleNamespace(_get_connection=lambda: conn)

    cut = AlbumChanges(db, 'missing_cover_art', {}, now=1000.0)
    context = _make_context(conn)
    context.album_changes = cut
    calls = {'n': 0}

    def stop_on_third_album():
        calls['n'] += 1
        return calls['n'] >= 3
    context.check_stop = stop_on_third_album
    _patch_disk(monkeypatch, resolved=lambda raw: raw, embedded=False, sidecar=False)
    _patch_artwork(monkeypatch, album=_found())
    assert mca.MissingCoverArtJob().scan(context).scanned == 2

    resumed = AlbumChanges(db, 'missing_cover_art', {}, now=1100.0)
    result, read = _run(conn, monkeypatch, resumed)
    assert read == {'A3'}


def test_the_bar_moves_while_the_run_works(monkeypatch):
    from core.library2 import maintenance_subjects as ms
    monkeypatch.setattr(ms, 'ALBUM_CHUNK', 1)
    conn = _three_album_db()
    progress = []
    _run(conn, monkeypatch, progress=progress)
    assert progress[0] == (0, 3)
    assert progress[-1] == (3, 3)


def test_an_artist_photo_is_looked_up_once_per_run(monkeypatch):
    """a DJ with a thousand albums and no photo: one lookup, not a thousand"""
    from core.repair_jobs import missing_cover_art as mca
    calls = []
    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url',
                        lambda kind, **k: calls.append(('fetch', k['artist_name'])) or None)
    monkeypatch.setattr(mca, '_artist_art_by_name',
                        lambda name, source_order=None: calls.append(('name', name)) or ('u', 'deezer'))
    job = mca.MissingCoverArtJob()
    job._artist_photos = {}
    dj = {'artist_id': 7, 'artist_name': 'DJ', 'artist_source_ids': {}}
    other = {'artist_id': 8, 'artist_name': 'Other', 'artist_source_ids': {}}
    results = [job._artist_photo(s) for s in (dj, dj, dj, other, dj)]
    assert calls == [('fetch', 'DJ'), ('name', 'DJ'), ('fetch', 'Other'), ('name', 'Other')]
    assert all(r is results[0] for r in (results[1], results[2], results[4]))
    assert results[0].url == 'u'


class _FakeMemory:
    def __init__(self, empty=()):
        self.empty = set(empty)
        self.remembered, self.forgotten = [], []

    def recently_empty(self, key, sig):
        return key in self.empty

    def remember(self, key, sig):
        self.remembered.append(key)

    def forget(self, key):
        self.forgotten.append(key)


class _Health:
    count = 0


def test_an_artist_with_no_photo_is_not_asked_again_after_a_restart(monkeypatch):
    """remembered as photo-less: the next run (a new job object) skips the lookup"""
    from core.repair_jobs import missing_cover_art as mca
    calls = []
    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url',
                        lambda kind, **k: calls.append(k['artist_name']) or None)
    monkeypatch.setattr(mca, '_artist_art_by_name', lambda name, source_order=None: (None, None))
    job = mca.MissingCoverArtJob()
    job._artist_memory, job._artist_health = _FakeMemory(empty={'7'}), _Health()
    dj = {'artist_id': 7, 'artist_name': 'DJ', 'artist_source_ids': {}}
    new = {'artist_id': 8, 'artist_name': 'New', 'artist_source_ids': {}}
    assert job._artist_photo(dj) is None and job._artist_photo(new) is None
    assert calls == ['New']
    assert job._artist_memory.remembered == ['8']


def test_a_failed_photo_lookup_is_not_remembered_as_empty(monkeypatch):
    from core.repair_jobs import missing_cover_art as mca
    health = _Health()

    def fetch(kind, **k):
        health.count += 1  # a throttled request
        return None
    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url', fetch)
    monkeypatch.setattr(mca, '_artist_art_by_name', lambda name, source_order=None: (None, None))
    job = mca.MissingCoverArtJob()
    job._artist_memory, job._artist_health = _FakeMemory(), health
    job._artist_photo({'artist_id': 9, 'artist_name': 'X', 'artist_source_ids': {}})
    assert job._artist_memory.remembered == []


def test_a_found_photo_clears_the_memory(monkeypatch):
    from core.repair_jobs import missing_cover_art as mca
    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url', lambda kind, **k: None)
    monkeypatch.setattr(mca, '_artist_art_by_name', lambda name, source_order=None: ('u', 'deezer'))
    job = mca.MissingCoverArtJob()
    job._artist_memory, job._artist_health = _FakeMemory(), _Health()
    assert job._artist_photo({'artist_id': 9, 'artist_name': 'X', 'artist_source_ids': {}}).url == 'u'
    assert job._artist_memory.forgotten == ['9'] and job._artist_memory.remembered == []


class _FoundMemory:
    def __init__(self, stored=None):
        self.stored = dict(stored or {})
        self.remembered, self.forgotten = {}, []

    def recent(self, key):
        return self.stored.get(key)

    def remember(self, key, value):
        self.remembered[key] = value

    def forget(self, key):
        self.forgotten.append(key)


def test_a_found_artist_photo_is_reused_by_the_next_run(monkeypatch):
    """only suggested, so the artist stays photo-less: the next run (a new job
    object, after a restart too) takes the kept photo instead of searching"""
    from core.repair_jobs import missing_cover_art as mca
    calls = []
    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url',
                        lambda kind, **k: calls.append(k['artist_name']) or None)
    monkeypatch.setattr(mca, '_artist_art_by_name',
                        lambda name, source_order=None: ('https://img/1', 'deezer'))
    first = mca.MissingCoverArtJob()
    first._artist_memory, first._artist_health = _FakeMemory(), _Health()
    first._artist_found = _FoundMemory()
    dj = {'artist_id': 7, 'artist_name': 'DJ', 'artist_source_ids': {}}
    assert first._artist_photo(dj).url == 'https://img/1'
    kept = first._artist_found.remembered

    second = mca.MissingCoverArtJob()
    second._artist_memory, second._artist_health = _FakeMemory(), _Health()
    second._artist_found = _FoundMemory(kept)
    again = second._artist_photo(dj)
    assert again.url == 'https://img/1' and again.source == 'deezer'
    assert calls == ['DJ']


def test_a_kept_photo_for_other_provider_ids_is_not_reused(monkeypatch):
    from core.repair_jobs import missing_cover_art as mca
    import json as _json
    calls = []
    monkeypatch.setattr('core.library2.provider_adapters.fetch_artwork_url',
                        lambda kind, **k: calls.append(1) or None)
    monkeypatch.setattr(mca, '_artist_art_by_name', lambda name, source_order=None: (None, None))
    job = mca.MissingCoverArtJob()
    job._artist_memory, job._artist_health = _FakeMemory(), _Health()
    job._artist_found = _FoundMemory({'7': _json.dumps({'sig': 'other', 'url': 'u', 'source': 's'})})
    assert job._artist_photo({'artist_id': 7, 'artist_name': 'DJ',
                              'artist_source_ids': {'deezer': '1'}}) is None
    assert calls and job._artist_found.forgotten == ['7']
