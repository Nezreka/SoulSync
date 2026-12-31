"""#2974, the library an older SoulSync filled: artists holding somebody else's
MusicBrainz id, the links made by his names, and acts cut at their "&" or comma.
The rows are shaped like the live ones."""

from __future__ import annotations

import json
from types import SimpleNamespace
from contextlib import closing

import pytest

from core.library.embedded_id_reconcile import _artist_id_fits
from core.library2 import artist_identity_repair as R
from core.library2 import dedup_repair, locks
from core.library2 import native_enrich as NE
from core.library2 import schema as S
from core.library2.artist_merges import keep_apart, kept_apart
from core.text.normalize import artist_name_key
from database.music_database import MusicDatabase
from tests.lib2_seed import album, track

WHITE = {"name": "Barry White", "sort-name": "White, Barry", "aliases": [{"name": "Barrence Carter"}]}
WHITES_NAMES = ["Barry White", "White, Barry", "Barrence Carter"]


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    return MusicDatabase(str(tmp_path_factory.mktemp("identity") / "music.db"))


@pytest.fixture
def conn(database):
    """one library for the file, put back after every test"""
    with closing(database._get_connection()) as c:
        c.execute("BEGIN")
        yield c
        c.rollback()
    locks.invalidate()      # a lock the test set is gone too


def artist(conn, name, **cols):
    ids = cols.pop("ids", {})
    if cols.get("musicbrainz_id"):
        ids = {**ids, "musicbrainz": cols["musicbrainz_id"]}
    if isinstance(cols.get("aliases"), list):
        cols["aliases"] = json.dumps(cols["aliases"])
    cols = {"name": name, "sort_name": name, "name_key": artist_name_key(name), "external_ids": json.dumps(ids), **cols}
    return conn.execute(f"INSERT INTO lib2_artists({', '.join(cols)}) VALUES({', '.join('?' for _ in cols)})",
                        tuple(cols.values())).lastrowid


def searched(conn, name, mbid, record, kind="artist"):
    conn.execute("INSERT INTO musicbrainz_cache(entity_type, entity_name, musicbrainz_id, metadata_json) "
                 "VALUES(?, ?, ?, ?)", (kind, name, mbid, json.dumps(record)))


def attempt(conn, artist_id, status="matched", detail=None):
    conn.execute("INSERT INTO lib2_provider_attempts(entity_type, entity_id, service, status, detail) "
                 "VALUES('artist', ?, 'musicbrainz', ?, ?)", (artist_id, status, detail))


def stranger(conn, name="Lucky White", mbid="mb-white", record=None, aliases=None, detail=None, **cols):
    """an artist the name search gave ``record``'s id"""
    record = record or WHITE
    artist_id = artist(conn, name, musicbrainz_id=mbid, aliases=aliases or [record["name"]], **cols)
    searched(conn, name, mbid, record)
    attempt(conn, artist_id, detail=detail)
    return artist_id


def row(conn, artist_id):
    return conn.execute("SELECT * FROM lib2_artists WHERE id = ?", (artist_id,)).fetchone()


def credits(conn, table, column, owner):
    return [tuple(r) for r in conn.execute(
        f"SELECT a.name, x.role FROM {table} x JOIN lib2_artists a ON a.id = x.artist_id "
        f"WHERE x.{column} = ? ORDER BY {'x.position, ' if table == 'lib2_track_artists' else ''}a.name", (owner,))]


def by(conn, song):
    return credits(conn, "lib2_track_artists", "track_id", song)


# --- ids that are somebody else's --------------------------------------------

def test_a_strangers_id_goes_and_his_names_and_links_with_it(conn):
    lucky = stranger(conn, aliases=WHITES_NAMES, ids={"deezer": "77"})
    barry = artist(conn, "Barry White", ids={"deezer": "1"})
    attempt(conn, barry, "error", "id is taken")
    carter = artist(conn, "Barrence Carter", canonical_artist_id=lucky)
    nickname = artist(conn, "Lucky W.", canonical_artist_id=lucky)      # not by his names
    same = artist(conn, "White, Barry", canonical_artist_id=lucky, ids={"deezer": "77"})
    track(conn, "Lucky White", "Lucky", "One")
    listed = album(conn, "Lucky White", "Only listed")

    stats = R.take_strangers_off(conn)

    assert {k: stats[k] for k in ("ids", "links", "asked_again", "stopped")} == {
        "ids": 1, "links": 1, "asked_again": 1, "stopped": False}
    healed = row(conn, lucky)
    assert healed["musicbrainz_id"] is None and json.loads(healed["external_ids"]) == {"deezer": "77"}
    assert json.loads(healed["aliases"]) == []
    assert row(conn, carter)["canonical_artist_id"] is None
    assert row(conn, nickname)["canonical_artist_id"] == lucky
    assert row(conn, same)["canonical_artist_id"] == lucky              # one Deezer id: one artist
    # the search is asked again, for the one who lost it and for its owner
    assert not conn.execute("SELECT 1 FROM lib2_provider_attempts WHERE service = 'musicbrainz' AND entity_type = 'artist' "
                            "AND entity_id IN (?, ?)", (lucky, barry)).fetchall()
    assert stats["albums"] == [conn.execute("SELECT id FROM lib2_albums WHERE title = 'Lucky'").fetchone()[0]]
    assert listed not in stats["albums"]
    assert R.take_strangers_off(conn)["ids"] == 0


def _own_name(conn):
    return stranger(conn, "Barry White")


def _another_name_of_his(conn):
    return stranger(conn, "Barrence Carter")


def _set_by_hand(conn):
    return stranger(conn, detail="manual match")


def _locked(conn):
    artist_id = stranger(conn)
    locks.set_lock(conn, "artist", artist_id, ["metadata"])
    return artist_id


def _from_a_files_tag(conn):
    # MusicBrainz was asked about somebody else, the id came another way
    artist_id = artist(conn, "Lucky White", musicbrainz_id="mb-white")
    searched(conn, "Barry White", "mb-white", WHITE)
    return artist_id


def _another_script(conn):
    return stranger(conn, "Sawano Hiroyuki", "mb-sawano", {"name": "澤野弘之"})


def _near_miss_with_his_album(conn):
    artist_id = stranger(conn, "Infraction Music", "mb-inf", {"name": "Infraction"})
    album(conn, "Infraction Music", "Vlog Music", musicbrainz_id="rel-1")
    searched(conn, "Vlog Music", "rel-1", {"artist-credit": [{"name": "Infraction", "artist": {"id": "mb-inf"}}]}, "release")
    return artist_id


def _proven_by_the_search(conn):
    return stranger(conn, "Infraction Music", "mb-inf", {"name": "Infraction", "_by_album": True})


def _half_a_list(conn):
    # a list from before the record's own name was kept in it
    artist_id = artist(conn, "Barry White", musicbrainz_id="mb-white", aliases=["Barrence Carter"])
    searched(conn, "Barry White", "mb-white", {"aliases": ["Barrence Carter"]}, "artist_aliases")
    return artist_id


@pytest.mark.parametrize("case", [_own_name, _another_name_of_his, _set_by_hand, _locked, _from_a_files_tag,
                                  _another_script, _near_miss_with_his_album, _proven_by_the_search, _half_a_list])
def test_an_id_with_a_reason_stays(conn, case):
    artist_id = case(conn)
    before = tuple(row(conn, artist_id))
    assert R.take_strangers_off(conn)["ids"] == 0
    assert tuple(row(conn, artist_id)) == before


def test_a_near_miss_without_an_album_goes(conn):
    one = stranger(conn, "Brenda Mayer", "mb-brendan", {"name": "Brendan Mayer"})
    two = stranger(conn, "Infraction Music", "mb-inf", {"name": "Infraction"})
    album(conn, "Infraction Music", "Vlog Music", musicbrainz_id="rel-1")
    searched(conn, "Vlog Music", "rel-1", {"artist-credit": [{"name": "Other", "artist": {"id": "mb-other"}}]}, "release")
    assert R.take_strangers_off(conn)["ids"] == 2
    assert row(conn, one)["musicbrainz_id"] is None and row(conn, two)["musicbrainz_id"] is None


def test_a_stopped_run_keeps_what_it_did_and_the_next_one_does_the_rest(conn):
    three = [stranger(conn, name, f"mb-{n}", {"name": f"Somebody {n}"})
             for n, name in enumerate(("Lucky White", "Dazmiere Jones", "El Nadie"))]
    looks = iter([False, False, True])
    stats = R.take_strangers_off(conn, should_stop=lambda: next(looks))
    assert (stats["ids"], stats["stopped"]) == (1, True)
    assert R.take_strangers_off(conn, should_stop=lambda: True) == {
        "ids": 0, "links": 0, "asked_again": 0, "albums": [], "stopped": True}
    assert R.take_strangers_off(conn)["ids"] == 2
    assert not [a for a in three if row(conn, a)["musicbrainz_id"]]


def test_one_that_fails_is_left_whole_and_the_others_go_on(conn, monkeypatch):
    broken, fine = stranger(conn, aliases=WHITES_NAMES), stranger(conn, "Dazmiere Jones", "mb-jones", {"name": "George Jones"})
    carter = artist(conn, "Barrence Carter", canonical_artist_id=broken)

    def fails(_conn, _artist_id):
        raise RuntimeError("no")
    monkeypatch.setattr("core.library2.artist_aliases.unlink_artist_alias", fails)
    assert R.take_strangers_off(conn)["ids"] == 1
    assert row(conn, broken)["musicbrainz_id"] == "mb-white" and json.loads(row(conn, broken)["aliases"]) == WHITES_NAMES
    assert row(conn, carter)["canonical_artist_id"] == broken
    assert row(conn, fine)["musicbrainz_id"] is None


# --- and don't come back -----------------------------------------------------

def test_a_files_tag_does_not_bring_it_back(conn):
    lucky = stranger(conn)
    assert _artist_id_fits(conn, lucky, "musicbrainz", "mb-white")
    R.take_strangers_off(conn)
    assert not _artist_id_fits(conn, lucky, "musicbrainz", "MB-white")
    assert _artist_id_fits(conn, lucky, "musicbrainz", "mb-lucky")


def test_the_enrich_button_takes_no_near_miss_either(conn, monkeypatch):
    from core.musicbrainz_service import MusicBrainzService
    brenda = artist(conn, "Brenda Mayer")

    def enrich(name):
        service = SimpleNamespace(
            artists_found=lambda _name: [{"id": "mb-1", "name": name, "score": 100}],
            answers_to=MusicBrainzService.answers_to, releases_of=lambda _mbid, _known: ([], True))
        monkeypatch.setattr("core.musicbrainz_service.get_musicbrainz_service", lambda: service)
        monkeypatch.setattr(NE, "refresh_native_entity_metadata", lambda *_a, **_k: None)
        monkeypatch.setattr(NE, "default_artwork_fetcher", lambda *_a, **_k: None)
        return NE.enrich_native_entity_for_service(conn, "artist", brenda, "musicbrainz", searcher=lambda *_a: [])

    assert enrich("Brendan Mayer")["success"] is False and row(conn, brenda)["musicbrainz_id"] is None
    assert enrich("Brenda Mayer")["success"] and row(conn, brenda)["musicbrainz_id"] == "mb-1"


def test_the_automatic_link_takes_no_word_of_a_name_and_no_strangers_list(conn):
    joe = artist(conn, "Big Joe Turner", musicbrainz_id="mb-joe", aliases=["Big Joe Turner", "Turner", "Joseph Vernon Turner"])
    lucky = artist(conn, "Lucky White", musicbrainz_id="mb-white", aliases=WHITES_NAMES)
    others = {name: artist(conn, name) for name in ("Turner", "Joseph Vernon Turner", "Barry White", "Barrence Carter")}
    dedup_repair._link_alias_named_twins(conn, {})
    assert {name: row(conn, i)["canonical_artist_id"] for name, i in others.items()} == {
        "Turner": None, "Joseph Vernon Turner": joe, "Barry White": None, "Barrence Carter": None}
    assert row(conn, lucky)["canonical_artist_id"] is None


def test_two_of_one_name_taken_apart_by_hand_stay_apart(conn):
    # two Deezer pages: linked, unless a person said otherwise
    first, second = artist(conn, "alt-J", ids={"deezer": "1", "spotify": "a"}), artist(conn, "alt-J", ids={"deezer": "2"})
    dedup_repair.merge_artist_twins(conn, {"artists_merged": 0, "alias_linked": 0})
    linked = next(a for a in (first, second) if row(conn, a)["canonical_artist_id"])
    conn.execute("UPDATE lib2_artists SET canonical_artist_id = NULL WHERE id = ?", (linked,))
    keep_apart(conn, first, second, "unlinked by hand")
    dedup_repair.merge_artist_twins(conn, {"artists_merged": 0, "alias_linked": 0})
    assert row(conn, linked)["canonical_artist_id"] is None


# --- acts cut at their "&" ---------------------------------------------------

def act(conn, name, *parts, known_at=("deezer", "itunes"), main=0, **cols):
    """``name`` as an alias of one of its parts, known whole at ``known_at``"""
    part_ids = [artist(conn, part) for part in parts]
    act_id = artist(conn, name, canonical_artist_id=part_ids[main], ids={s: f"{s}-{name}" for s in known_at}, **cols)
    for service in known_at:
        conn.execute("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, raw_json) "
                     "VALUES(?, 'artist', ?, ?, '{}')", (service, f"{service}-{name}", name))
    return act_id, part_ids


def song(conn, front, title, *who, on="An Album", listed=(), **cols):
    """a song on ``front``'s album, credited to ``who`` ((name, role) or a name)"""
    track_id = track(conn, front, on, title, **cols)
    for position, person in enumerate(who):
        name, role = person if isinstance(person, tuple) else (person, "primary")
        person_id = conn.execute("SELECT id FROM lib2_artists WHERE name = ?", (name,)).fetchone()[0]
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?, ?, ?, ?)",
                     (track_id, person_id, role, position))
        conn.execute("INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role) "
                     "SELECT album_id, ?, 'primary' FROM lib2_tracks WHERE id = ?", (person_id, track_id))
    for position, name in enumerate(listed):
        conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name) "
                     "VALUES('track', ?, 'deezer', ?, ?)", (track_id, position, name))
    return track_id


def rules(conn, artist_id):
    return {r[0]: r[1] for r in conn.execute("SELECT profile_id, monitored FROM lib2_monitor_rules "
                                             "WHERE entity_type = 'artist' AND entity_id = ?", (artist_id,))}


def follow(conn, artist_id, profile=1, monitored=1, provenance="user_explicit"):
    conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, provenance) "
                 "VALUES('artist', ?, ?, ?, ?)", (artist_id, profile, monitored, provenance))


def front(conn, title):
    return conn.execute("SELECT a.name FROM lib2_albums al JOIN lib2_artists a ON a.id = al.primary_artist_id "
                        "WHERE al.title = ?", (title,)).fetchone()[0]


def test_tyler_the_creator_is_one_artist_again(conn):
    tyler, (first, second) = act(conn, "Tyler, The Creator", "Tyler", "The Creator")
    # by name, every service knows a Tyler and a Creator
    conn.execute("UPDATE lib2_artists SET external_ids = '{\"deezer\":\"9\"}', spotify_id = 'sp' || id WHERE id IN (?, ?)",
                 (first, second))
    follow(conn, first, profile=3)
    igor = song(conn, "Tyler", "IGOR'S THEME", "Tyler", ("The Creator", "featured"), on="IGOR",
                track_artist="Tyler, The Creator")
    bare = song(conn, "Tyler", "EARFQUAKE", "Tyler", ("The Creator", "featured"), on="IGOR")    # nobody kept a credit
    guest = song(conn, "Giggs", "Yonkers", "Tyler", "The Creator", on="XL Recordings")

    stats = R.put_acts_together(conn)

    assert {k: stats[k] for k in ("acts", "songs", "moved", "albums")} == {"acts": 1, "songs": 3, "moved": 1, "albums": []}
    whole = "Tyler, The Creator"
    assert by(conn, igor) == by(conn, bare) == by(conn, guest) == [(whole, "primary")]
    assert (front(conn, "IGOR"), front(conn, "XL Recordings")) == (whole, "Giggs")
    assert credits(conn, "lib2_album_artists", "album_id",
                   conn.execute("SELECT id FROM lib2_albums WHERE title = 'IGOR'").fetchone()[0]) == [(whole, "primary")]
    assert row(conn, tyler)["canonical_artist_id"] is None
    # what the cut made up is gone, who followed it follows the act
    assert row(conn, first) is None and row(conn, second) is None
    assert rules(conn, tyler) == {3: 1} and not rules(conn, first)
    waiting = conn.execute("SELECT job_id, COUNT(*) FROM lib2_findings_followups GROUP BY job_id").fetchall()
    assert [count for _job, count in waiting] == [3, 3] and stats["files"] == 3
    assert R.put_acts_together(conn)["acts"] == 0


def test_macklemore_keeps_what_he_made_without_ryan_lewis(conn):
    name = "Macklemore & Ryan Lewis"
    both, (mack, ryan) = act(conn, name, "Macklemore", "Ryan Lewis")
    thrift = song(conn, "Macklemore", "Thrift Shop", "Macklemore", ("Ryan Lewis", "featured"), on="The Heist",
                  track_artist=f"{name}, Macklemore, Wanz", listed=(name, "Macklemore", "Wanz"))
    alone = song(conn, "Macklemore", "Can't Hold Us", "Macklemore", on="The Heist")
    apart = song(conn, "Macklemore", "Good Old Days", "Macklemore", ("Ryan Lewis", "featured"), on="Gemini",
                 listed=("Macklemore", "Ryan Lewis"))

    stats = R.put_acts_together(conn)

    assert by(conn, thrift) == [(name, "primary"), ("Macklemore", "featured")]
    assert by(conn, alone) == [("Macklemore", "primary")]
    assert by(conn, apart) == [("Macklemore", "primary"), ("Ryan Lewis", "featured")]     # a service lists two
    # an album of both is the release repair's to ask about
    assert front(conn, "The Heist") == front(conn, "Gemini") == "Macklemore" and stats["moved"] == 0
    assert stats["albums"] == [conn.execute("SELECT id FROM lib2_albums WHERE title = 'The Heist'").fetchone()[0]]
    assert row(conn, both)["canonical_artist_id"] is None and row(conn, mack) and row(conn, ryan)


def test_an_act_whose_first_half_held_its_id_gets_its_songs_too(conn):
    """the ids go first, and the link to the band stood on the band's own names"""
    name = "Sharon Jones & the Dap-Kings"
    band, (sharon, _kings) = act(conn, name, "Sharon Jones", "the Dap-Kings")
    searched(conn, "Sharon Jones", "mb-band", {"name": name})
    conn.execute("UPDATE lib2_artists SET musicbrainz_id = 'mb-band', external_ids = '{\"musicbrainz\":\"mb-band\"}', "
                 "aliases = ? WHERE id = ?", (json.dumps([name]), sharon))
    attempt(conn, sharon)
    theirs = song(conn, "Mark Ronson", "Pick It Up", "Sharon Jones", ("the Dap-Kings", "featured"), on="Version")

    ids = R.take_strangers_off(conn)
    assert (ids["ids"], ids["links"]) == (1, 0) and row(conn, band)["canonical_artist_id"] == sharon
    assert R.put_acts_together(conn)["acts"] == 1
    assert by(conn, theirs) == [(name, "primary")] and row(conn, sharon) is None


def test_the_files_own_words_are_enough(conn):
    act(conn, "Earth, Wind & Fire", "Earth", "Wind", "Fire")
    theirs = song(conn, "Earth", "September", "Earth", on="I Am")
    conn.execute("UPDATE lib2_track_files SET tags_json = ? WHERE track_id = ?",
                 (json.dumps({"artist": "Meghan Trainor, Earth, Wind and Fire"}), theirs))
    other = song(conn, "Aust", "Therapy", "Earth", on="Therapy")
    R.put_acts_together(conn)
    assert by(conn, theirs) == [("Earth, Wind & Fire", "primary")] and front(conn, "I Am") == "Earth, Wind & Fire"
    assert by(conn, other) == [("Earth", "primary")]


def _whole_at_one_service(conn):
    return act(conn, "bbno$, So Loki", "bbno$", "So Loki", known_at=("deezer",))


def _filed_under_him_by_hand(conn):
    return act(conn, "Iron & Wine", "Iron", "Wine", files_under_main=1)


def _act_locked(conn):
    made = act(conn, "Iron & Wine", "Iron", "Wine")
    locks.set_lock(conn, "artist", made[1][0], ["metadata"])
    return made


def _linked_to_somebody_else(conn):
    made = act(conn, "Iron & Wine", "Iron", "Wine")
    conn.execute("UPDATE lib2_artists SET canonical_artist_id = ? WHERE id = ?", (artist(conn, "Sam Beam"), made[0]))
    return made


@pytest.mark.parametrize("case", [_whole_at_one_service, _filed_under_him_by_hand, _act_locked, _linked_to_somebody_else])
def test_a_link_with_a_reason_stays(conn, case):
    act_id, parts = case(conn)
    names = [row(conn, part)["name"] for part in parts]
    title = song(conn, names[0], "A Song", *names, on="Theirs", track_artist=row(conn, act_id)["name"])
    before = by(conn, title), row(conn, act_id)["canonical_artist_id"]
    assert R.put_acts_together(conn)["acts"] == 0
    assert (by(conn, title), row(conn, act_id)["canonical_artist_id"]) == before


def test_musicbrainz_counts_as_a_service_by_its_own_list(conn):
    act_id, _parts = act(conn, "Death & Rebirth", "Death", "Rebirth", known_at=("deezer",))
    conn.execute("UPDATE lib2_artists SET musicbrainz_id = 'mb-dr', aliases = ? WHERE id = ?",
                 (json.dumps(["Death and Rebirth"]), act_id))
    assert R.put_acts_together(conn)["acts"] == 1


def test_what_people_gave_the_first_half_is_the_acts(conn):
    act_id, (first, _second) = act(conn, "Iron & Wine", "Iron", "Wine")
    song(conn, "Iron", "Flightless Bird", "Iron", "Wine", on="The Shepherd's Dog")
    follow(conn, first, profile=1)
    follow(conn, act_id, profile=1, monitored=0, provenance="legacy_import")      # nobody's word
    follow(conn, first, profile=2)
    follow(conn, act_id, profile=2, monitored=0)                                  # member 2's own
    conn.execute("INSERT INTO subsonic_stars(profile_id, kind, item_id) VALUES(2, 'ar', ?), (2, 'al', ?)", (first, first))
    conn.execute("INSERT INTO subsonic_ratings(profile_id, kind, item_id, rating) VALUES(2, 'ar', ?, 5)", (first,))
    conn.execute("INSERT INTO lib2_media_server_mappings(entity_type, entity_id, server_source, server_id) "
                 "VALUES('artist', ?, 'plex', '77')", (first,))

    R.put_acts_together(conn)

    assert row(conn, first) is None
    assert rules(conn, act_id) == {1: 1, 2: 0} and row(conn, act_id)["monitored"] == 1
    assert [tuple(r) for r in conn.execute("SELECT kind, item_id FROM subsonic_stars ORDER BY kind")] == [
        ("al", first), ("ar", act_id)]              # album number so and so is an album
    assert conn.execute("SELECT item_id FROM subsonic_ratings").fetchone()[0] == act_id
    assert conn.execute("SELECT entity_id FROM lib2_media_server_mappings WHERE server_id = '77'").fetchone()[0] == act_id


def test_a_first_half_that_stays_keeps_its_followers_too(conn):
    both, (mack, _ryan) = act(conn, "Macklemore & Ryan Lewis", "Macklemore", "Ryan Lewis")
    song(conn, "Macklemore", "Otherside", "Macklemore", on="The Unplanned Mixtape")
    song(conn, "Macklemore", "Same Love", "Macklemore", "Ryan Lewis", on="Same Love")
    follow(conn, mack)
    R.put_acts_together(conn)
    assert rules(conn, mack) == rules(conn, both) == {1: 1}


def _followed(conn, part):
    follow(conn, part, profile=2)


def _hearted(conn, part):
    conn.execute("INSERT INTO subsonic_stars(profile_id, kind, item_id) VALUES(2, 'ar', ?)", (part,))


def _has_a_song(conn, part):
    song(conn, "Aust", "Therapy", "Wine", on="Therapy")


def _has_another_name(conn, part):
    artist(conn, "The Wine", canonical_artist_id=part)


def _is_another_name(conn, part):
    conn.execute("UPDATE lib2_artists SET canonical_artist_id = ? WHERE id = ?", (artist(conn, "Winery"), part))


def _picture_chosen(conn, part):
    conn.execute("UPDATE lib2_artists SET art_locked = 1 WHERE id = ?", (part,))


@pytest.mark.parametrize("case", [_followed, _hearted, _has_a_song, _has_another_name, _is_another_name, _picture_chosen])
def test_an_emptied_half_somebody_needs_stays(conn, case):
    _act_id, (first, second) = act(conn, "Iron & Wine", "Iron", "Wine")
    song(conn, "Iron", "Flightless Bird", "Iron", "Wine", on="The Shepherd's Dog", track_artist="Iron & Wine")
    case(conn, second)
    R.put_acts_together(conn)
    assert row(conn, first) is None and row(conn, second)["name"] == "Wine"


def test_the_act_is_not_linked_or_cut_again(conn):
    act_id, (first, _second) = act(conn, "Iron & Wine", "Iron", "Wine")
    song(conn, "Aust", "Therapy", "Iron", on="Therapy")                 # another Iron keeps the name alive
    song(conn, "Iron", "Naked as We Came", "Iron", "Wine", on="Our Endless Numbered Days")
    R.put_acts_together(conn)
    conn.execute("UPDATE lib2_artists SET musicbrainz_id = 'mb-iron', aliases = ? WHERE id = ?",
                 (json.dumps(["Iron", "Iron & Wine"]), first))
    assert kept_apart(conn, act_id, first)
    dedup_repair._link_alias_named_twins(conn, {})
    assert row(conn, act_id)["canonical_artist_id"] is None


# --- once, at a start --------------------------------------------------------

def test_a_start_does_it_once_and_hands_the_albums_on(tmp_path):
    database = MusicDatabase(str(tmp_path / "music.db"))
    marks = ("musicbrainz_strangers_v2", "cut_acts_together_v2")
    with closing(database._get_connection()) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_upgrade_repairs "
                     "(name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("DELETE FROM lib2_upgrade_repairs WHERE name IN (?, ?)", marks)
        lucky = stranger(conn)
        track(conn, "Lucky White", "Lucky", "One")
        tyler, _parts = act(conn, "Tyler, The Creator", "Tyler", "The Creator")
        song(conn, "Tyler", "EARFQUAKE", "Tyler", "The Creator", on="IGOR")
        conn.commit()
        done = lambda: {r[0] for r in conn.execute("SELECT name FROM lib2_upgrade_repairs")} & set(marks)  # noqa: E731

        S.run_library_v2_backfills(conn, commit=True, should_stop=lambda: True)
        assert not done() and row(conn, lucky)["musicbrainz_id"]

        S.run_library_v2_backfills(conn, commit=True)
        assert done() == set(marks) and not conn.in_transaction
        assert row(conn, lucky)["musicbrainz_id"] is None and front(conn, "IGOR") == "Tyler, The Creator"
        assert row(conn, tyler)["canonical_artist_id"] is None
        assert [r[0] for r in conn.execute("SELECT al.title FROM lib2_release_rehome_held h "
                                           "JOIN lib2_albums al ON al.id = h.album_id")] == ["Lucky"]

        later = stranger(conn, "Dazmiere Jones", "mb-jones", {"name": "George Jones"})
        conn.commit()
        S.run_library_v2_backfills(conn, commit=True)
        assert row(conn, later)["musicbrainz_id"] == "mb-jones"


@pytest.mark.parametrize("cut_short", ["take_strangers_off", "put_acts_together"])
def test_one_cut_short_halfway_goes_on_at_the_next_start(tmp_path, monkeypatch, cut_short):
    """the server is stopped while it works: what it did stays, and it isn't called done"""
    database = MusicDatabase(str(tmp_path / "music.db"))
    mark = {"take_strangers_off": "musicbrainz_strangers_v2", "put_acts_together": "cut_acts_together_v2"}
    real = getattr(R, cut_short)
    with closing(database._get_connection()) as conn:
        conn.execute("DELETE FROM lib2_upgrade_repairs WHERE name = ?", (mark[cut_short],))
        lucky = stranger(conn)
        tyler, _parts = act(conn, "Tyler, The Creator", "Tyler", "The Creator")
        song(conn, "Tyler", "EARFQUAKE", "Tyler", "The Creator", on="IGOR")
        conn.commit()
        fixed = lambda: (row(conn, lucky)["musicbrainz_id"] is None,  # noqa: E731
                         row(conn, tyler)["canonical_artist_id"] is None)["put" in cut_short]
        done = lambda: conn.execute("SELECT 1 FROM lib2_upgrade_repairs WHERE name = ?",  # noqa: E731
                                    (mark[cut_short],)).fetchone() is not None

        with monkeypatch.context() as m:
            m.setattr(R, cut_short, lambda c, should_stop, commit: real(c, should_stop=lambda: True, commit=commit))
            S.run_library_v2_backfills(conn, commit=True)
        assert not fixed() and not done()
        S.run_library_v2_backfills(conn, commit=True)
        assert fixed() and done()


# --- several ids in one ---

ONE, TWO = "e2eb21ec-e275-40d3-87a5-c975beb363b0", "5f95889e-44d6-4258-921a-b1671a8a025f"


@pytest.mark.parametrize("joined", [f"{ONE}, {TWO}", f"{ONE};{TWO}", f"{ONE}/{TWO}"])
def test_the_ids_of_everybody_on_a_song_are_nobodys(conn, joined):
    pools = artist(conn, "Hotel Pools", musicbrainz_id=joined, ids={"deezer": "49392262"})
    fine = artist(conn, "Brothertiger", musicbrainz_id=TWO)
    attempt(conn, pools)
    attempt(conn, fine)
    assert R.take_joined_ids_off(conn)["ids"] == 1
    left = conn.execute("SELECT musicbrainz_id, external_ids FROM lib2_artists WHERE id=?", (pools,)).fetchone()
    assert left[0] is None and json.loads(left[1]) == {"deezer": "49392262"}
    assert conn.execute("SELECT musicbrainz_id FROM lib2_artists WHERE id=?", (fine,)).fetchone()[0] == TWO
    # asked for again by name, and only this one
    from core.library2.provider_attempts import due_entities
    due = due_entities(conn, entity_type="artist", service="musicbrainz")
    assert pools in due and fine not in due
    assert R.take_joined_ids_off(conn)["ids"] == 0


def test_an_old_library_doesnt_bring_them_back(conn):
    from core.library2.importer import _ArtistResolver
    assert _ArtistResolver._clean_ids({"musicbrainz": f"{ONE}, {TWO}", "spotify": "5bQ1"}) == {"spotify": "5bQ1"}
    assert _ArtistResolver._clean_ids({"musicbrainz": ONE}) == {"musicbrainz": ONE}
