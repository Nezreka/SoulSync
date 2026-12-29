"""Background recording-MBID enrichment for keyless plays.

MetaSync DESIGN-LISTEN-TRACK-SIGNALS.md §4, supply fix 3: plays still
keyless after import retention and the library join are resolved by
the playlist-track matcher, cached per unique track — match AND
no-match — as background enrichment, never in the endpoint's path.
The properties pinned here:

* only the SHARED pile is enriched (it is the only pile the track
  endpoint reads);
* a hit is stamped onto every keyless play of the track, and the
  ledger makes the next pass free;
* a miss is cached too: the resolver is not asked twice;
* a play whose library track already lends an id is not a candidate;
* resolution is keyed by the unique track, not per play.
"""

from __future__ import annotations

import pytest

from core.listening_import import mbid_enrichment
from database.music_database import MusicDatabase

REC = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
SHARED = 1
HOUSEMATE = 7


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "mbid_enrichment.db"))


def _play(db, title, artist="The Testers", album="An Album", *,
          profile_id=SHARED, lib2_track_id=None, mbid=None, at="2026-10-20 10:00:00"):
    conn = db._get_connection()
    conn.execute(
        "INSERT INTO listening_history (track_id, title, artist, album, "
        "played_at, server_source, lib2_track_id, profile_id, "
        "musicbrainz_recording_id) VALUES (?, ?, ?, ?, ?, 'listenbrainz', ?, ?, ?)",
        (f"src-{title}-{at}-{profile_id}", title, artist, album, at,
         lib2_track_id, profile_id, mbid))
    conn.commit()


def _mbids(db, title):
    conn = db._get_connection()
    return [r[0] for r in conn.execute(
        "SELECT musicbrainz_recording_id FROM listening_history WHERE title = ?",
        (title,)).fetchall()]


class _Resolver:
    def __init__(self, answers, source="musicbrainz"):
        self.answers = answers  # {(artist, title): mbid}
        self.source = source
        self.calls = []

    def __call__(self, artist, title):
        self.calls.append((artist, title))
        mbid = self.answers.get((artist, title))
        return (mbid, self.source) if mbid else (None, None)


def _age_ledger(db, days=31):
    conn = db._get_connection()
    conn.execute(
        "UPDATE listening_mbid_matches SET updated_at = "
        "strftime('%Y-%m-%d %H:%M:%S', 'now', ?)", (f"-{days} days",))
    conn.commit()


def test_a_hit_is_stamped_onto_every_keyless_play_of_the_track(db):
    _play(db, "Keyless Song", at="2026-10-20 10:00:00")
    _play(db, "Keyless Song", at="2026-10-21 10:00:00")
    resolver = _Resolver({("The Testers", "Keyless Song"): REC})
    stats = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert stats["resolved"] == 1
    assert stats["stamped"] == 2
    assert _mbids(db, "Keyless Song") == [REC, REC]
    # One resolution for the unique track, not one per play.
    assert resolver.calls == [("The Testers", "Keyless Song")]


def test_a_miss_is_cached_and_not_resolved_twice(db):
    _play(db, "Obscure Song")
    resolver = _Resolver({})
    first = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    second = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert first["missed"] == 1
    # The fresh miss is pre-filtered in SQL: the second pass never
    # even sees the track, let alone re-asks the resolver.
    assert second["considered"] == 0
    assert second["cached"] == 0
    assert resolver.calls == [("The Testers", "Obscure Song")]
    assert _mbids(db, "Obscure Song") == [None]


def test_only_the_shared_pile_is_enriched(db):
    _play(db, "Housemate Song", profile_id=HOUSEMATE)
    resolver = _Resolver({("The Testers", "Housemate Song"): REC})
    stats = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert stats["considered"] == 0
    assert resolver.calls == []
    assert _mbids(db, "Housemate Song") == [None]


def test_a_play_with_a_library_id_is_not_a_candidate(db):
    conn = db._get_connection()
    from tests.lib2_seed import track
    lib_track = track(conn, "The Testers", "An Album", "Library Song",
                      musicbrainz_id=REC)
    conn.commit()
    _play(db, "Library Song", lib2_track_id=lib_track)
    resolver = _Resolver({})
    stats = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert stats["considered"] == 0
    assert resolver.calls == []


def test_a_new_play_of_a_known_track_is_stamped_from_the_ledger(db):
    _play(db, "Known Song", at="2026-10-20 10:00:00")
    resolver = _Resolver({("The Testers", "Known Song"): REC})
    mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    # A later import of the same track arrives keyless: the next pass
    # stamps it from the ledger without asking the resolver again.
    _play(db, "Known Song", at="2026-10-22 10:00:00")
    stats = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert stats["cached"] == 1
    assert stats["stamped"] == 1
    assert resolver.calls == [("The Testers", "Known Song")]
    assert _mbids(db, "Known Song") == [REC, REC]


def test_a_cache_rung_hit_is_soft_and_re_resolves_after_the_window(db):
    # The waterfall's first rung (its persistent cache) is the one
    # ungated source: a hit from it must not become permanent here.
    _play(db, "Cached Song", at="2026-10-20 10:00:00")
    cache = _Resolver({("The Testers", "Cached Song"): REC}, source="cache")
    mbid_enrichment.enrich_once(db, resolve_fn=cache)
    assert _mbids(db, "Cached Song") == [REC]
    # Inside the window the ledger serves it without re-asking.
    mbid_enrichment.enrich_once(db, resolve_fn=cache)
    assert len(cache.calls) == 1
    # After the window the track is resolved again — the cache was
    # purged meanwhile and the gated rungs name a different recording.
    _age_ledger(db)
    corrected = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    gated = _Resolver({("The Testers", "Cached Song"): corrected})
    _play(db, "Cached Song", at="2026-10-21 10:00:00")
    stats = mbid_enrichment.enrich_once(db, resolve_fn=gated)
    assert stats["resolved"] == 1
    # The play stamped during the soft window keeps its first id
    # (first attested wins); the still-keyless play gets the corrected
    # one, and the ledger now holds the gated answer.
    assert sorted(_mbids(db, "Cached Song")) == sorted([REC, corrected])
    stats2 = mbid_enrichment.enrichment_stats(db)
    assert stats2["ledger_hits"] == 1


def test_a_gated_hit_never_re_resolves(db):
    _play(db, "Gated Song")
    resolver = _Resolver({("The Testers", "Gated Song"): REC})
    mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    _age_ledger(db)
    _play(db, "Gated Song", at="2026-10-22 10:00:00")
    stats = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert stats["cached"] == 1  # stamped from the ledger, no new call
    assert len(resolver.calls) == 1
    assert _mbids(db, "Gated Song") == [REC, REC]


def test_a_soft_hit_that_stops_resolving_becomes_a_miss(db):
    _play(db, "Vanishing Song", at="2026-10-20 10:00:00")
    cache = _Resolver({("The Testers", "Vanishing Song"): REC}, source="cache")
    mbid_enrichment.enrich_once(db, resolve_fn=cache)
    _age_ledger(db)
    # A fresh keyless play brings the track back as a candidate; the
    # stale soft hit is re-resolved, the cache no longer answers, and
    # the ledger becomes a plain miss.
    _play(db, "Vanishing Song", at="2026-10-21 10:00:00")
    gone = _Resolver({})
    stats = mbid_enrichment.enrich_once(db, resolve_fn=gone)
    assert stats["missed"] == 1
    # The play stamped while the cache spoke keeps the id it got; the
    # new play stays keyless.
    assert _mbids(db, "Vanishing Song") == [REC, None]
    assert mbid_enrichment.enrichment_stats(db)["ledger_misses"] == 1


def test_an_uppercase_answer_is_stored_lowercase(db):
    _play(db, "Loud Song")
    resolver = _Resolver({("The Testers", "Loud Song"): REC.upper()})
    mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert _mbids(db, "Loud Song") == [REC]


def test_stamp_refuses_a_play_that_gained_a_library_id(db):
    from tests.lib2_seed import track
    _play(db, "Late Linked Song")
    conn = db._get_connection()
    ids = mbid_enrichment._play_ids(
        conn, {"key": mbid_enrichment.track_key("The Testers", "Late Linked Song", "An Album"),
               "triples": [("The Testers", "Late Linked Song", "An Album")]}, SHARED)
    assert len(ids) == 1
    lib_track = track(conn, "The Testers", "An Album", "Late Linked Song",
                      musicbrainz_id=REC)
    conn.execute("UPDATE listening_history SET lib2_track_id = ? WHERE id = ?",
                 (lib_track, ids[0]))
    conn.commit()
    stamped = mbid_enrichment._stamp(conn, ids, "ffffffff-ffff-4fff-8fff-ffffffffffff", SHARED)
    assert stamped == 0
    assert _mbids(db, "Late Linked Song") == [None]


def test_an_unlabelled_hit_is_soft_too(db):
    # Permanence is earned by a gated rung's label, never assumed:
    # a resolver that returns no source gets the cache's treatment.
    _play(db, "Unlabelled Song", at="2026-10-20 10:00:00")
    resolver = _Resolver({("The Testers", "Unlabelled Song"): REC}, source=None)
    mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert _mbids(db, "Unlabelled Song") == [REC]
    _age_ledger(db)
    _play(db, "Unlabelled Song", at="2026-10-21 10:00:00")
    stats = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert stats["resolved"] == 1  # re-asked after the window
    assert len(resolver.calls) == 2


def test_a_null_album_miss_is_pre_filtered_like_any_other(db):
    conn = db._get_connection()
    conn.execute(
        "INSERT INTO listening_history (track_id, title, artist, album, "
        "played_at, server_source, profile_id) VALUES "
        "('null-album-1', 'No Album Song', 'The Testers', NULL, "
        "'2026-10-20 10:00:00', 'listenbrainz', 1)")
    conn.commit()
    resolver = _Resolver({})
    first = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    second = mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    assert first["missed"] == 1
    assert second["considered"] == 0
    assert second["cached"] == 0  # filtered in SQL, NULL album and all
    assert len(resolver.calls) == 1


def test_enrichment_stats_count_keyless_plays_and_ledger(db):
    _play(db, "Keyless Song")
    _play(db, "Resolved Song")
    resolver = _Resolver({("The Testers", "Resolved Song"): REC})
    mbid_enrichment.enrich_once(db, resolve_fn=resolver)
    stats = mbid_enrichment.enrichment_stats(db)
    assert stats == {"keyless_plays": 1, "ledger_hits": 1, "ledger_misses": 1}


def test_an_outage_is_not_a_no(db):
    """musicbrainz was down and hundreds of songs were written off for a month"""
    for n in range(6):
        _play(db, f"Song {n}")
    down = _Resolver({})
    stats = mbid_enrichment.enrich_once(db, resolve_fn=down, answered_fn=lambda a, t: False)
    assert (stats["unanswered"], stats["missed"], len(down.calls)) == (3, 0, 3)
    up = _Resolver({("The Testers", f"Song {n}"): REC for n in range(6)})
    assert mbid_enrichment.enrich_once(db, resolve_fn=up)["resolved"] == 6


@pytest.mark.parametrize("answer, asked_again", [(None, True), ("nothing found", False)])
def test_only_what_musicbrainz_really_said_is_kept(db, monkeypatch, answer, asked_again):
    from core.exports import export_sources
    from core.musicbrainz_service import MusicBrainzService

    service = MusicBrainzService(db)
    monkeypatch.setattr(export_sources, "_get_mb_service", lambda: service)
    calls = []

    def search(title, artist, **kwargs):
        calls.append(title)
        if answer is None:
            raise ConnectionError("musicbrainz is down")
        return None, 0, False

    monkeypatch.setattr(service, "_search_recording_chain", search)
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    _play(db, "Lost Song")
    mbid_enrichment.enrich_once(db)
    mbid_enrichment.enrich_once(db)
    assert len(calls) == (2 if asked_again else 1)


def test_the_pass_ends_when_somebody_waits(db):
    _play(db, "One")
    _play(db, "Two")
    resolver = _Resolver({})
    mbid_enrichment.enrich_once(db, resolve_fn=resolver, should_stop=lambda: bool(resolver.calls))
    assert len(resolver.calls) == 1


@pytest.mark.parametrize("node, asked, wanted", [("", False, False), ("http://nas:7777", False, True), ("", True, True)])
def test_only_somebody_on_metasync_asks_musicbrainz(db, node, asked, wanted):
    from core.listening_stats_worker import ListeningStatsWorker

    class Config:
        def get(self, key, default=None):
            return node if key == "metasync.node_url" else default

    if asked:
        db.set_metadata(mbid_enrichment.ASKED_KEY, "1")
    assert ListeningStatsWorker(db, Config())._listening_ids_wanted() is wanted
