"""Whose release is it: the provider that lists it says, not a track's lead and
not an album artist tag somebody (SoulSync included) once wrote.

The shapes are the ones a real library held: a soundtrack filed once per
performer, a duo's album under one member, songs whose album id a search by
title had put there, files tagged with a guess.
"""

from __future__ import annotations

import json

import pytest

from core.library2 import release_credit as C
from core.library2.release_artist_repair import plan_rehomes, rehome_track_lead_releases
from tests.library2.test_release_artists_2142 import _album, _artist, _track


def _tracklist(conn, album_id, release_id, tracks, *, provider="deezer"):
    """the tracklist the completeness fetch stores: ``tracks`` as (title, [artists])"""
    from core.library2.provider_snapshots import record_provider_snapshot
    record_provider_snapshot(
        conn, provider=provider, entity_type="album", entity_id=album_id, scope="tracklist",
        provider_entity_id=str(release_id), parser_version="t", is_complete=True,
        payload={"reference": {}, "tracks": [
            {"title": title, "track_number": n, "disc_number": 1, "artists": list(artists)}
            for n, (title, artists) in enumerate(tracks, 1)]})


def _row(conn, artist_id, title, release_id, song, credits, tracklist, *, tag=None, number=1,
         owned=True, provider="deezer", **cols):
    """one library row of a release: the artist it is filed under, one song"""
    ids = ({"spotify_id": str(release_id)} if provider == "spotify"
           else {"external_ids": json.dumps({provider: str(release_id)})})
    album = _album(conn, artist_id, title, **ids, **cols)
    track = _track(conn, album, song, credits, number=number, album_artist_tag=tag, owned=owned)
    _tracklist(conn, album, release_id, tracklist, provider=provider)
    return album, track


def _says(conn, album_id, title, *artists, release_id="900", provider="deezer"):
    C.record(conn, album_id, provider, release_id, title=title, artists=artists)


def _owner(conn, album_id):
    row = conn.execute("SELECT ar.name FROM lib2_albums al JOIN lib2_artists ar"
                       " ON ar.id=al.primary_artist_id WHERE al.id=?", (album_id,)).fetchone()
    return row[0] if row else None


SCORE = "Night Drive (Original Soundtrack)"
SCORE_TRACKS = [("Overture", ["The Composer"]), ("Neon", ["Singer A"]), ("Chase", ["Singer B", "Guest"]),
                ("Finale", ["Singer C"])]


def _soundtrack_per_singer(conn, tag="Various Artists"):
    rows = {}
    for number, (song, artists) in enumerate(SCORE_TRACKS[1:], 2):
        singer = _artist(conn, artists[0])
        rows[artists[0]] = _row(conn, singer, SCORE, 900, song, [(singer, "primary")], SCORE_TRACKS,
                                tag=tag, number=number)
    return rows


def test_a_soundtrack_filed_per_singer_is_one_release_of_the_artist_its_provider_names(imported_conn):
    """the files all say Various Artists: the tag check's own guess for three
    singers in one folder. the provider names the composer"""
    rows = _soundtrack_per_singer(imported_conn)
    for album, _track_id in rows.values():
        _says(imported_conn, album, SCORE, {"name": "The Composer", "id": "77"})

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)

    assert (stats["albums_moved"], stats["albums_merged"]) == (1, 2)
    left = imported_conn.execute("SELECT id FROM lib2_albums WHERE title=?", (SCORE,)).fetchall()
    assert len(left) == 1 and _owner(imported_conn, left[0][0]) == "The Composer"
    assert imported_conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE album_id=?",
                                 (left[0][0],)).fetchone()[0] == 3
    # each singer keeps the song and the release under Appears On
    singers = {r[0] for r in imported_conn.execute(
        "SELECT ar.name FROM lib2_album_artists aa JOIN lib2_artists ar ON ar.id=aa.artist_id"
        " WHERE aa.album_id=? AND aa.role='featured'", (left[0][0],))}
    assert singers == {"Singer A", "Singer B", "Singer C"}
    assert imported_conn.execute("SELECT json_extract(external_ids,'$.deezer') FROM lib2_artists"
                                 " WHERE name='The Composer'").fetchone()[0] == "77"


@pytest.mark.parametrize("credited", [
    ["The Composer"], ["Various Artists"], ["The Composer", "Second Composer"], ["Big & Small"]])
@pytest.mark.parametrize("tag", ["Various Artists", "Singer A", "Somebody"])
def test_a_healed_release_stays_healed(imported_conn, credited, tag):
    """the files still say what the old filing wrote until Re-tag ran, and the
    new owner leads only songs that are not on disk: neither moves it back"""
    album, _t = _soundtrack_per_singer(imported_conn, tag=tag)["Singer A"]
    _track(imported_conn, album, "Overture", [(_artist(imported_conn, credited[0]), "primary")],
           number=1, owned=False)
    _says(imported_conn, album, SCORE, *credited)
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None, album_ids=[album])
    assert _owner(imported_conn, album) == credited[0]
    assert plan_rehomes(imported_conn, album_ids=[album]) == []


@pytest.mark.parametrize("filed", ["Various Artists", "Varios Artistas"])
def test_a_release_the_files_guess_put_under_various_artists_comes_back(imported_conn, filed):
    """Various Artists is no artist: it has no song that could prove whose
    release the row holds. the songs' own artists do"""
    nobody = _artist(imported_conn, filed)
    singer = _artist(imported_conn, "Singer A")
    album, _t = _row(imported_conn, nobody, SCORE, 900, "Neon", [(singer, "primary")], SCORE_TRACKS,
                     tag="Various Artists")
    _says(imported_conn, album, SCORE, "The Composer")
    assert rehome_track_lead_releases(imported_conn, fetch_snapshot=None)["albums_moved"] == 1
    assert _owner(imported_conn, album) == "The Composer"
    assert plan_rehomes(imported_conn, album_ids=[album]) == []


@pytest.mark.parametrize("song,tracklist", [
    ("Neon", [("Neon", ["Reel Karaoke Crew"]), ("Chase", ["Reel Karaoke Crew"])]),   # covers
    ("Neon", [("Chase", ["Singer A"])]),                                             # not that song
])
def test_a_strangers_release_takes_nothing_from_various_artists(imported_conn, song, tracklist):
    """the same title, an id a search left, and none of the row's songs as its
    own artist sings it"""
    nobody = _artist(imported_conn, "Various Artists")
    singer = _artist(imported_conn, "Singer A")
    album, _t = _row(imported_conn, nobody, SCORE, 900, song, [(singer, "primary")], tracklist)
    _says(imported_conn, album, SCORE, "Reel Karaoke Crew")
    assert rehome_track_lead_releases(imported_conn, fetch_snapshot=None)["albums_moved"] == 0
    assert _owner(imported_conn, album) == "Various Artists"


def test_no_guess_while_the_provider_was_not_asked(imported_conn):
    """the tags name an artist, but the release's own source can say: it is
    asked first, and nothing moves until it was"""
    rows = _soundtrack_per_singer(imported_conn)
    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert stats["waiting"] == sorted(album for album, _t in rows.values())
    assert stats["track_ids"] == []


def test_a_source_that_names_nobody_leaves_it_to_the_files(imported_conn):
    rows = _soundtrack_per_singer(imported_conn, tag="The Composer")
    for album, _track_id in rows.values():
        _says(imported_conn, album, SCORE)
    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert stats["waiting"] == [] and stats["albums_moved"] + stats["albums_merged"] == 3


@pytest.mark.parametrize("filed,tracklist,song,says,why", [
    ("Real Band", [("Ember", ["Reel Karaoke Crew"])], "Ember", ("Ember", "Reel Karaoke Crew"),
     "a cover act's single: the filed artist is on none of its songs"),
    ("Real Band", [("Ember", ["Real Band"]), ("Other", ["Someone"])], "Ember",
     ("Sweet Chillout Mix", "Various Artists"), "an id a search by title left: another title"),
    ("Real Band", [("Ember", ["Someone"]), ("Glow", ["Real Band"])], "Ember", ("Ember", "Someone"),
     "the band is on the release, but not with the song the row holds"),
    ("Léa Moreau-Smith", [("Ember", ["Lea Moreau Smith"])], "Ember", ("Ember", "Lea Moreau Smith"),
     "the same artist in another spelling"),
    ("Varios Artistas", [("Ember", ["Real Band"])], "Ember", ("Ember", "Various Artists"),
     "various artists in another language"),
    ("Second Name", [("Ember", ["First Name", "Second Name"])], "Ember",
     ("Ember", "First Name", "Second Name"), "one of the two artists it is credited to"),
])
def test_an_answer_about_something_else_moves_nothing(imported_conn, filed, tracklist, song, says, why):
    artist = _artist(imported_conn, filed)
    album, _t = _row(imported_conn, artist, "Ember", 900, song, [(artist, "primary")], tracklist)
    title, *names = says
    _says(imported_conn, album, title, *names)
    assert plan_rehomes(imported_conn) == [], why


def test_a_duos_album_is_not_its_members_even_with_both_members_in_the_library(imported_conn):
    """"Big & Small" is one artist at the source: the library knowing a Big
    and a Small with releases of their own does not split it"""
    for name in ("Big", "Small"):
        own = _album(imported_conn, _artist(imported_conn, name), f"{name} Alone")
        _track(imported_conn, own, "Solo", [])
    small = imported_conn.execute("SELECT id FROM lib2_artists WHERE name='Small'").fetchone()[0]
    album, _t = _row(imported_conn, small, "Fate", 900, "tu me manques", [(small, "primary")],
                     [("Intro", ["Big & Small"]), ("tu me manques", ["Small"])])
    _says(imported_conn, album, "Fate", {"name": "Big & Small", "id": "5"})
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, album) == "Big & Small"


@pytest.mark.parametrize("line", ["Soprano/Tenor/Conductor", "Soprano & Tenor", "Soprano, Tenor"])
def test_a_credit_line_the_filed_artist_leads_makes_no_new_artist(imported_conn, line):
    """an opera's cast as one "artist" of the source: the release is the one
    named first already. the act is another matter once the library has it"""
    soprano = _artist(imported_conn, "Soprano")
    album, _t = _row(imported_conn, soprano, "Opera", 900, "Aria", [(soprano, "primary")],
                     [("Overture", [line]), ("Aria", ["Soprano"])])
    _says(imported_conn, album, "Opera", {"name": line, "id": "5"})
    assert plan_rehomes(imported_conn) == []
    _artist(imported_conn, line)
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, album) == line


@pytest.mark.parametrize("line", ["Big & Small", "Big | Small"])
@pytest.mark.parametrize("row_exists", [True, False])
def test_a_list_its_first_artist_has_already_stays_there(imported_conn, line, row_exists):
    """a two artist line with an id of its own at the source, and Big and
    Small artists of the library: it reads a list there, and a release filed
    under the whole line is its first artist's (#2240). it is theirs already"""
    for name in ("Big", "Small"):
        own = _album(imported_conn, _artist(imported_conn, name), f"{name} Alone")
        _track(imported_conn, own, "Solo", [])
    if row_exists:   # a leftover with no release of its own
        _artist(imported_conn, line)
    big = imported_conn.execute("SELECT id FROM lib2_artists WHERE name='Big'").fetchone()[0]
    album, _t = _row(imported_conn, big, "Bad Dreams", 900, "Bad Dreams", [(big, "primary")],
                     [("Bad Dreams", [line])], tag="Big")
    _says(imported_conn, album, "Bad Dreams", {"name": line, "id": "5"})
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, album) == "Big"
    assert bool(imported_conn.execute("SELECT 1 FROM lib2_artists WHERE name=?", (line,)).fetchone()) is row_exists


def test_a_credit_line_from_a_source_that_only_has_a_string_names_no_new_artist(imported_conn):
    """apple gives "Headliner, Friend & Other" as one name: the kernel reads
    it, and a line nothing explains is nobody's"""
    friend = _artist(imported_conn, "Friend")
    album, _t = _row(imported_conn, friend, "Joint", 900, "Joint", [(friend, "primary")],
                     [("Joint", ["Headliner, Friend & Other"])], provider="itunes")
    _says(imported_conn, album, "Joint", "Headliner, Friend & Other", provider="itunes")
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, album) == "Friend"
    assert imported_conn.execute("SELECT 1 FROM lib2_artists WHERE name LIKE 'Headliner%'"
                                 ).fetchone() is None


def test_the_files_choose_among_the_credited_artists_and_no_one_else(imported_conn):
    """#2142: a single fetched for its second artist is tagged theirs. a tag
    naming someone the release isn't credited to is no reason"""
    lead = _artist(imported_conn, "Lead")
    tracks = [("Taco", ["Lead", "Second"])]
    theirs, _t = _row(imported_conn, lead, "Taco", 900, "Taco", [(lead, "primary")], tracks, tag="Second")
    guess, _t = _row(imported_conn, lead, "Torta", 901, "Torta", [(lead, "primary")],
                     [("Torta", ["Lead"])], tag="Various Artists")
    _says(imported_conn, theirs, "Taco", "Lead", "Second")
    _says(imported_conn, guess, "Torta", "Lead", release_id="901")
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, theirs) == "Second" and _owner(imported_conn, guess) == "Lead"


def test_a_file_that_joins_a_listed_song_is_handed_to_the_projection_jobs(legacy_db, imported_conn,
                                                                           monkeypatch):
    """the composer's row lists the song already, so the file hangs off that
    row after the merge: its tags and folder still say the old filing"""
    from core.library2 import bootstrap
    from core.library2.various_artists_guard import take_findings_followups
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "waiting_for_source"})
    composer = _artist(imported_conn, "The Composer")
    own = _album(imported_conn, composer, SCORE, external_ids=json.dumps({"deezer": "900"}))
    singer = _artist(imported_conn, "Singer A")
    listed = _track(imported_conn, own, "Neon", [(singer, "primary")], number=2, owned=False)
    album, track = _row(imported_conn, singer, SCORE, 900, "Neon", [(singer, "primary")], SCORE_TRACKS,
                        number=2)
    _says(imported_conn, album, SCORE, "The Composer")
    imported_conn.commit()
    path = imported_conn.execute("SELECT path FROM lib2_track_files WHERE track_id=?", (track,)).fetchone()[0]
    assert bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)["albums_merged"] == 1
    assert imported_conn.execute("SELECT track_id FROM lib2_track_files WHERE path=?",
                                 (path,)).fetchone()[0] == listed
    assert take_findings_followups(imported_conn) == {"library_retag": [path], "library_reorganize": [path]}


def test_two_releases_of_one_name_stay_two(imported_conn):
    """the composer already has another release of that name: moved next to
    it, not into it"""
    composer = _artist(imported_conn, "The Composer")
    other = _album(imported_conn, composer, SCORE, external_ids=json.dumps({"deezer": "555"}))
    _track(imported_conn, other, "Overture", [(composer, "primary")])
    album, _t = _soundtrack_per_singer(imported_conn)["Singer A"]
    _says(imported_conn, album, SCORE, "The Composer")
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None, album_ids=[album])
    assert _owner(imported_conn, album) == _owner(imported_conn, other) == "The Composer"


def test_a_locked_album_stays_and_says_so(imported_conn):
    from core.library2 import locks
    album, _t = _soundtrack_per_singer(imported_conn)["Singer A"]
    _says(imported_conn, album, SCORE, "The Composer")
    imported_conn.execute(locks.LIB2_ENTITY_LOCKS_DDL)
    locks.set_lock(imported_conn, "album", album, ["match"])
    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, album) == "Singer A" and stats["held"] == [album]


def test_a_wished_song_is_filed_before_its_file_arrives_a_discography_row_is_not_touched(imported_conn):
    singer = _artist(imported_conn, "Singer A")
    wished, _t = _row(imported_conn, singer, SCORE, 900, "Neon", [(singer, "primary")], SCORE_TRACKS,
                      owned=False)
    listed, _t = _row(imported_conn, singer, "Other Score", 901, "Neon", [(singer, "primary")],
                      SCORE_TRACKS, owned=False)
    imported_conn.execute("UPDATE lib2_albums SET origin='discography' WHERE id=?", (listed,))
    _says(imported_conn, wished, SCORE, "The Composer")
    _says(imported_conn, listed, "Other Score", "The Composer", release_id="901")
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, wished) == "The Composer" and _owner(imported_conn, listed) == "Singer A"


def test_the_fetcher_asks_by_id_once_and_keeps_an_empty_answer(legacy_db, imported_conn):
    rows = _soundtrack_per_singer(imported_conn)
    ids = sorted(album for album, _t in rows.values())
    imported_conn.commit()
    asked = []

    def lookup(provider, release_id):
        asked.append((provider, release_id))
        return {"title": SCORE, "artists": [{"name": "The Composer", "id": "77"}]} if len(asked) < 3 else None

    assert C.ensure(legacy_db, ids, lookup=lookup) == 3
    assert C.ensure(legacy_db, ids, lookup=lookup) == 0
    assert asked == [("deezer", "900")] * 3
    release = C.held_release(imported_conn, ids[2])
    assert C.stored_credit(imported_conn, ids[2], release)["artists"] == []
    # an empty answer may have been an outage: asked again after a while
    imported_conn.execute("UPDATE library_provider_snapshots SET fetched_at='2020-01-01T00:00:00+00:00'"
                          " WHERE scope='release_credit'")
    assert C.stored_credit(imported_conn, ids[2], release) is None
    assert C.stored_credit(imported_conn, ids[0], release)["artists"]


@pytest.mark.parametrize("how", ["fails", "paused", "goes down"])
def test_an_outage_is_no_answer(legacy_db, imported_conn, how):
    """"names nobody" hands a release to its files' tags. a service that is
    down names nobody either: that is not stored, it is not asked for the
    rest of the pass, and the other services still are"""
    from core import outage
    rows = _soundtrack_per_singer(imported_conn)
    ids = sorted(album for album, _t in rows.values())
    host = _artist(imported_conn, "Host")
    ids.append(_row(imported_conn, host, "Mix", 55, "Cut", [(host, "primary")], [("Cut", ["Guest"])],
                    provider="discogs")[0])
    imported_conn.commit()
    asked = []

    def lookup(provider, release_id):
        asked.append(provider)
        if provider == "discogs":
            return {"title": "Mix", "artists": ["Guest"]}
        if how == "fails":
            outage.get("deezer").record_failure("timed out")
        else:
            outage.get("deezer").trip("timed out")
        return None

    if how == "paused":
        outage.get("deezer").trip("timed out")
    assert C.ensure(legacy_db, ids, lookup=lookup) == 1
    assert asked == ([] if how == "paused" else ["deezer"]) + ["discogs"]
    assert plan_waiting(imported_conn) == ids[:3]
    # it is back: asked again, and what it says counts
    outage.reset_all()
    assert C.ensure(legacy_db, ids, lookup=lambda *_: {"title": SCORE, "artists": ["The Composer"]}) == 3
    assert plan_waiting(imported_conn) == []


def test_spotifys_ban_is_no_answer(legacy_db, imported_conn, monkeypatch):
    rows = _soundtrack_per_singer(imported_conn)
    ids = sorted(album for album, _t in rows.values())
    imported_conn.commit()
    monkeypatch.setattr("core.spotify_client._is_globally_rate_limited", lambda: True)
    assert C.refuses("spotify") and not C.refuses("deezer")
    monkeypatch.setattr(C, "refuses", lambda provider: provider == "deezer")
    assert C.ensure(legacy_db, ids, lookup=lambda *_: pytest.fail("asked during a ban")) == 0


def plan_waiting(conn):
    stats = {}
    plan_rehomes(conn, stats=stats)
    return stats["waiting"]


def test_a_rematched_album_forgets_the_old_releases_answer(imported_conn):
    album, _t = _soundtrack_per_singer(imported_conn)["Singer A"]
    _says(imported_conn, album, SCORE, "The Composer")
    imported_conn.execute("UPDATE lib2_albums SET external_ids=? WHERE id=?",
                          (json.dumps({"deezer": "901"}), album))
    assert C.held_release(imported_conn, album) is None
    assert plan_rehomes(imported_conn, album_ids=[album])[0]["reason"] == "track_lead"


# --- a song arrives ------------------------------------------------------------

SPOTIFY_ID = "4aawyAB9vmqN3uQ7FjRGTy"


def _wish(song, artist, *, album=SCORE, release_id="900", source="deezer", number=1, album_artists=None):
    release_id = SPOTIFY_ID if source == "spotify" and release_id else release_id
    data = {"id": f"t-{artist}-{song}", "name": song, "artists": [{"name": artist, "id": f"a-{artist}"}],
            "source": source, "track_number": number,
            "album": {"id": release_id, "name": album, "album_type": "album", "total_tracks": 4}}
    if album_artists:
        data["album"]["artists"] = [{"name": n} for n in album_artists]
    return data


def _wished(conn, *args, **kw):
    from core.library2.materialize import materialize_from_spotify_track
    return materialize_from_spotify_track(conn, _wish(*args, **kw))["album_id"]


@pytest.mark.parametrize("source", ["deezer", "spotify", "itunes"])
def test_songs_of_one_release_are_one_album_whoever_sings_them(imported_conn, source):
    """the payload names the release by id and not whose it is: the second
    singer's song made the release a second album"""
    first = _wished(imported_conn, "Neon", "Singer A", source=source, number=2)
    assert _wished(imported_conn, "Chase", "Singer B", source=source, number=3) == first
    assert _wished(imported_conn, "Finale", "Singer C", source=source, number=4) == first
    leads = {r[0] for r in imported_conn.execute(
        "SELECT ar.name FROM lib2_tracks t JOIN lib2_track_artists ta ON ta.track_id=t.id"
        " JOIN lib2_artists ar ON ar.id=ta.artist_id WHERE t.album_id=?", (first,))}
    assert leads == {"Singer A", "Singer B", "Singer C"}


def test_a_wished_release_ends_up_under_the_artist_its_provider_names(imported_conn):
    album = _wished(imported_conn, "Neon", "Singer A", number=2)
    _wished(imported_conn, "Chase", "Singer B", number=3)
    _tracklist(imported_conn, album, 900, SCORE_TRACKS)
    assert rehome_track_lead_releases(imported_conn, fetch_snapshot=None)["waiting"] == [album]
    _says(imported_conn, album, SCORE, {"name": "The Composer", "id": "77"})
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _owner(imported_conn, album) == "The Composer"
    # and a later song finds it there
    assert _wished(imported_conn, "Finale", "Singer C", number=4) == album


@pytest.mark.parametrize("later", [
    {"release_id": "901"}, {"source": "spotify"}, {"album": "Night Drive (Karaoke)"}, {"release_id": None}])
def test_another_id_source_or_title_is_not_that_release(imported_conn, later):
    first = _wished(imported_conn, "Neon", "Singer A")
    assert _wished(imported_conn, "Neon", "Singer B", **later) != first


def test_an_id_a_search_left_on_a_strangers_album_draws_no_songs_there(imported_conn):
    """Real Band's "Ember" got the cover act's release id by a search by name:
    the cover act's own song is not filed on it"""
    band = _artist(imported_conn, "Real Band")
    stranger, _t = _row(imported_conn, band, "Ember", 900, "Ember", [(band, "primary")],
                        [("Ember", ["Reel Karaoke Crew"])])
    album = _wished(imported_conn, "Ember", "Reel Karaoke Crew", album="Ember")
    assert album != stranger and _owner(imported_conn, album) == "Reel Karaoke Crew"


def test_a_download_links_to_the_track_its_row_was_merged_into(imported_conn, legacy_db, monkeypatch):
    """the grab started from a row the healer has since folded into the
    release's own: the file goes where that row went, not on a new album"""
    from core.library2 import autolink as A
    from core.library2.album_versions import merge_album_into
    monkeypatch.setattr(A, "_warm_new_artwork", lambda *_a, **_k: None)
    monkeypatch.setattr("database.music_database.get_database", lambda: legacy_db)
    composer, singer = _artist(imported_conn, "The Composer"), _artist(imported_conn, "Singer A")
    kept = _album(imported_conn, composer, SCORE)
    target = _track(imported_conn, kept, "Neon", [(singer, "primary")], number=2, owned=False)
    old = _album(imported_conn, singer, SCORE)
    grabbed = _track(imported_conn, old, "Neon", [(singer, "primary")], number=2, owned=False)
    merge_album_into(imported_conn, kept, old)
    imported_conn.commit()
    file_id = A.link_download_into_library_v2({
        "_final_processed_path": "/m/neon.flac", "lib2_entity": {"track_id": grabbed, "album_id": old},
        "track_info": {"name": "Neon", "artists": [{"name": "Singer A"}], "album": SCORE}})
    assert imported_conn.execute("SELECT track_id FROM lib2_track_files WHERE id=?",
                                 (file_id,)).fetchone()[0] == target


# --- the files follow ----------------------------------------------------------

def _album_artist_change(conn, track_id, in_file):
    from core.library2 import retag
    return retag.stored_differences(conn, track_id, {"albumartist": in_file, "title": "Neon"}, ["album_artist"])


@pytest.mark.parametrize("filed,in_file", [
    ("Various Artists", "Singer A"), ("The Composer", "Various Artists"), ("The Composer", "Singer A")])
def test_retag_writes_the_album_artist_the_provider_names(imported_conn, filed, in_file):
    """the two guards for an album artist nobody vouches for (#800: Various
    Artists over a real name; a folder's name over Various Artists) left a
    healed release split on the server for good"""
    from core.library2 import retag
    owner = _artist(imported_conn, filed)
    singer = _artist(imported_conn, "Singer A")
    album, track = _row(imported_conn, owner, SCORE, 900, "Neon", [(singer, "primary")], SCORE_TRACKS)
    _says(imported_conn, album, SCORE, filed)
    assert _album_artist_change(imported_conn, track, in_file) == {"album_artist": (in_file, filed)}
    row = retag._track_rows(imported_conn, [track])[0]
    assert retag._db_data_for_row(imported_conn, row)["album_artist_vouched"] is True


@pytest.mark.parametrize("why", ["nobody asked", "names another", "other title", "id gone"])
@pytest.mark.parametrize("filed,in_file", [("Various Artists", "Singer A"), ("The Composer", "Various Artists")])
def test_an_album_artist_nobody_vouches_for_keeps_the_guards(imported_conn, why, filed, in_file):
    owner = _artist(imported_conn, filed)
    singer = _artist(imported_conn, "Singer A")
    album, track = _row(imported_conn, owner, SCORE, 900, "Neon", [(singer, "primary")], SCORE_TRACKS)
    if why != "nobody asked":
        _says(imported_conn, album, "Another Score" if why == "other title" else SCORE,
              "Somebody" if why == "names another" else filed)
    if why == "id gone":
        imported_conn.execute("UPDATE lib2_albums SET external_ids='{}' WHERE id=?", (album,))
    assert _album_artist_change(imported_conn, track, in_file) == {}


def test_a_persons_word_is_written_and_not_healed_away(imported_conn):
    """they said yes to "Various Artists"; the provider answers something
    else afterwards"""
    from core.library2.release_artist_repair import file_under
    rows = _soundtrack_per_singer(imported_conn, tag="Singer A")
    track_ids = file_under(imported_conn, [a for a, _t in rows.values()], {"name": "Various Artists"})
    album = imported_conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (track_ids[0],)).fetchone()[0]
    assert len(track_ids) == 3 and _owner(imported_conn, album) == "Various Artists"
    assert all(_album_artist_change(imported_conn, t, "Singer A") for t in track_ids)
    _says(imported_conn, album, SCORE, "The Composer")
    assert plan_rehomes(imported_conn) == []
