"""#2142 second pass: the Artists list is the artists whose releases you have.

Ericsson added 12th Planet and 16BL and got PhaseOne, Rampa and every
performer of a 61-track compilation as cards of their own. A download that
didn't start from a Library v2 row filed its release under the track's lead
artist while the file was tagged (and foldered) under the album artist, so
each performer held a release of their own; and the first fix's rule let
anyone leading most of a release's tracks in, which a one-track row of a
17-track mix or a one-track single always is.
"""

from __future__ import annotations

import json
import threading

import pytest

from core.library2 import autolink as A
from core.library2 import queries as Q


@pytest.fixture(autouse=True)
def _no_artwork_warmup(monkeypatch):
    monkeypatch.setattr(A, "_warm_new_artwork", lambda *_args, **_kwargs: None)


@pytest.fixture
def lib2_enabled(monkeypatch, legacy_db):
    from core.settings import config_manager
    real_get = config_manager.get
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: (
        True if key == "features.library_v2" else real_get(key, default)))
    monkeypatch.setattr("database.music_database.get_database", lambda: legacy_db)
    return legacy_db


def _download(path, title, track_artists, album, album_artists, *, total=1,
              album_type="single"):
    """an album download's context, the shape the album pipeline hands autolink"""
    return {
        "_final_processed_path": path,
        "username": "usenet",
        "spotify_artist": {"name": album_artists[0]},
        "spotify_album": {"name": album, "album_type": album_type, "total_tracks": total,
                          "artists": [{"name": n} for n in album_artists]},
        "track_info": {"name": title, "artists": [{"name": n} for n in track_artists],
                       "provider": "spotify"},
        "_embedded_id_tags": {},
    }


def _filed_under(conn, file_id):
    return conn.execute(
        "SELECT ar.name FROM lib2_track_files tf JOIN lib2_tracks t ON t.id = tf.track_id"
        " JOIN lib2_albums al ON al.id = t.album_id"
        " JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE tf.id = ?",
        (file_id,)).fetchone()[0]


def _listed(conn):
    return {a["name"] for a in Q.list_artists(conn, limit=500)[0]}


def _artist(conn, name, **cols):
    keys = ["name", *cols]
    return conn.execute(
        f"INSERT INTO lib2_artists({', '.join(keys)}) VALUES({', '.join('?' * len(keys))})",
        (name, *cols.values())).lastrowid


def _album(conn, artist_id, title, **cols):
    keys = ["primary_artist_id", "title", "origin", *cols]
    album_id = conn.execute(
        f"INSERT INTO lib2_albums({', '.join(keys)}) VALUES({', '.join('?' * len(keys))})",
        (artist_id, title, "library", *cols.values())).lastrowid
    conn.execute("INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role)"
                 " VALUES(?,?,'primary')", (album_id, artist_id))
    return album_id


def _track(conn, album_id, title, credits, *, number=1, album_artist_tag=None, owned=True):
    """``credits``: [(artist_id, role)] in order"""
    track_id = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number)"
                            " VALUES(?,?,?)", (album_id, title, number)).lastrowid
    for position, (artist_id, role) in enumerate(credits):
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position)"
                     " VALUES(?,?,?,?)", (track_id, artist_id, role, position))
    if owned:
        tags = json.dumps({"albumartist": album_artist_tag} if album_artist_tag else {})
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary, tags_json)"
                     " VALUES(?,?,1,?)", (track_id, f"/music/x/{album_id}/{track_id}.flac", tags))
    return track_id


def _findings_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS repair_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT, finding_type TEXT, severity TEXT,
            entity_type TEXT, entity_id TEXT, file_path TEXT,
            title TEXT, description TEXT, details_json TEXT,
            status TEXT DEFAULT 'pending', user_action TEXT,
            resolved_at TIMESTAMP, updated_at TIMESTAMP
        )
    """)


# --- filing a download --------------------------------------------------------

def test_a_dj_mix_track_files_under_the_mix_not_its_performer(lib2_enabled, imported_conn):
    """Rampa's shape: track 8 of 16BL's mix, by Rampa and WhoMadeWho"""
    file_id = A.link_download_into_library_v2(_download(
        "/music/16BL/Anjunadeep Open Air Prague/08 Tell Me Are We.m4a", "Tell Me Are We",
        ["Rampa", "WhoMadeWho"], "Anjunadeep Open Air Prague", ["16BL"],
        total=17, album_type="compilation"))

    assert _filed_under(imported_conn, file_id) == "16BL"
    listed = _listed(imported_conn)
    assert "16BL" in listed and "Rampa" not in listed
    # Rampa keeps the track credit: their page has the mix under Appears On
    rampa = imported_conn.execute("SELECT id FROM lib2_artists WHERE name='Rampa'").fetchone()[0]
    page = Q.get_artist(imported_conn, rampa)
    assert page["albums"] == [] and page["singles"] == []
    assert [a["title"] for a in page["appears_on"]] == ["Anjunadeep Open Air Prague"]


def test_a_single_files_under_its_album_artist_tag(lib2_enabled, imported_conn, monkeypatch):
    """PhaseOne's shape: the provider lists PhaseOne first on the single, the
    file's album artist tag says 12th Planet. the tag wins"""
    monkeypatch.setattr("core.imports.track_number.read_embedded_album_artist",
                        lambda path: "12th Planet")
    file_id = A.link_download_into_library_v2(_download(
        "/music/12th Planet/Taco Bout It/01 Taco Bout It.flac", "Taco Bout It",
        ["PhaseOne", "12th Planet"], "Taco Bout It", ["PhaseOne", "12th Planet"]))

    assert _filed_under(imported_conn, file_id) == "12th Planet"
    listed = _listed(imported_conn)
    assert "12th Planet" in listed and "PhaseOne" not in listed
    # still findable: search lists credited artists, and so does "featured"
    assert "PhaseOne" in {a["name"] for a in Q.list_artists(imported_conn, credit="featured")[0]}


def test_a_collab_album_artist_stays_with_its_first_listed_artist(lib2_enabled, imported_conn,
                                                                monkeypatch):
    """"A & B" with the lead listed first is the lead's, as its folder is"""
    monkeypatch.setattr("core.imports.track_number.read_embedded_album_artist",
                        lambda path: "Duo Lead & Partner")
    file_id = A.link_download_into_library_v2(_download(
        "/music/Duo Lead/Joint/01 Song.flac", "Song", ["Duo Lead", "Partner"], "Joint",
        ["Duo Lead", "Partner"], total=10, album_type="album"))
    assert _filed_under(imported_conn, file_id) == "Duo Lead"


# --- the rule -----------------------------------------------------------------

def test_leading_the_only_track_of_someone_elses_single_is_a_guest(imported_conn):
    """the first fix let a lead on more than half the tracks in: one track of
    12th Planet's one-track single is all of it"""
    planet = _artist(imported_conn, "12th Planet")
    phase = _artist(imported_conn, "PhaseOne")
    single = _album(imported_conn, planet, "Taco Bout It", album_type="single")
    _track(imported_conn, single, "Taco Bout It", [(phase, "primary"), (planet, "featured")])
    imported_conn.commit()

    listed = _listed(imported_conn)
    assert "12th Planet" in listed and "PhaseOne" not in listed
    page = Q.get_artist(imported_conn, phase)
    assert page["singles"] == [] and [a["title"] for a in page["appears_on"]] == ["Taco Bout It"]


def test_one_held_track_of_a_long_mix_is_not_most_of_it(imported_conn):
    """even with a stray primary album credit: 1 of 17 by the provider's count"""
    host = _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    mix = _album(imported_conn, host, "Anjunadeep Open Air Prague", expected_track_count=17)
    imported_conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role)"
                          " VALUES(?,?,'primary')", (mix, rampa))
    _track(imported_conn, mix, "Tell Me Are We", [(rampa, "primary")], number=8)
    imported_conn.commit()

    assert "Rampa" not in _listed(imported_conn)


def test_a_real_collaboration_is_both_artists(imported_conn):
    """an album credited to both: filed under one, the other credited primary
    on the album and on most of its tracks, or primary beside the album's
    artist on them"""
    first = _artist(imported_conn, "First Half")
    second = _artist(imported_conn, "Second Half")
    third = _artist(imported_conn, "Third Wheel")
    joint = _album(imported_conn, first, "Together")
    imported_conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role)"
                          " VALUES(?,?,'primary')", (joint, second))
    for n in range(3):
        _track(imported_conn, joint, f"Duet {n}",
               [(first, "primary"), (second, "primary"), (third, "primary")], number=n + 1)
    imported_conn.commit()

    listed = _listed(imported_conn)
    # second: an album credit and most tracks; third: primary beside first
    assert {"First Half", "Second Half", "Third Wheel"} <= listed
    assert [a["title"] for a in Q.get_artist(imported_conn, second)["albums"]] == ["Together"]


def test_a_watched_artist_with_nothing_filed_is_listed(imported_conn):
    _artist(imported_conn, "Wanted Act", monitored=1)
    imported_conn.commit()
    assert "Wanted Act" in _listed(imported_conn)


def test_a_bands_own_releases_and_a_guest_led_single_stay_theirs(imported_conn):
    """the band's releases are filed under them; their single that credits a
    guest first is still theirs, and the guest isn't a release artist"""
    band = _artist(imported_conn, "Home Band")
    guest = _artist(imported_conn, "Front Guest")
    lp = _album(imported_conn, band, "Home LP")
    for n in range(3):
        _track(imported_conn, lp, f"Song {n}", [(band, "primary")], number=n + 1,
               album_artist_tag="Home Band")
    single = _album(imported_conn, band, "Guest First", album_type="single")
    _track(imported_conn, single, "Guest First", [(guest, "primary"), (band, "featured")],
           album_artist_tag="Home Band")
    imported_conn.commit()

    listed = _listed(imported_conn)
    assert "Home Band" in listed and "Front Guest" not in listed
    page = Q.get_artist(imported_conn, band)
    assert {a["title"] for a in page["albums"] + page["singles"]} == {"Home LP", "Guest First"}

    # and the repair leaves them alone: the files name the band
    from core.library2.release_artist_repair import rehome_track_lead_releases
    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert stats["albums_moved"] == stats["albums_merged"] == 0


def test_a_stray_primary_credit_is_not_counted_on_the_artists_card(imported_conn):
    """the card's completeness reads the list's rule: a guest's stray primary
    album credit on someone else's release is no release of theirs"""
    from core.library2.artist_completeness import compute
    host = _artist(imported_conn, "Host Act")
    guest = _artist(imported_conn, "Verse Guest")
    own = _album(imported_conn, guest, "Own Record", expected_track_count=1)
    _track(imported_conn, own, "Own Song", [(guest, "primary")])
    hosted = _album(imported_conn, host, "Hosted Record")  # size never looked up
    imported_conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role)"
                          " VALUES(?,?,'primary')", (hosted, guest))
    _track(imported_conn, hosted, "Intro", [(host, "primary")], number=1)
    _track(imported_conn, hosted, "Verse", [(guest, "primary")], number=2)
    imported_conn.commit()

    fact = compute(imported_conn).artists[guest]
    assert fact.unverified_albums == 0 and fact.state == "complete"


# --- the repair ---------------------------------------------------------------

def test_the_repair_moves_a_mix_row_filed_under_its_performer(imported_conn):
    """Rampa's library as 3.6.7 left it: a one-track "Anjunadeep Open Air
    Prague" of Rampa's, tagged 16BL, with 16BL's own row of it beside"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    host = _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    who = _artist(imported_conn, "WhoMadeWho")
    mine = _album(imported_conn, host, "Anjunadeep Open Air Prague")
    _track(imported_conn, mine, "Opening", [(host, "primary")], number=1, album_artist_tag="16BL")
    split = _album(imported_conn, rampa, "Anjunadeep Open Air Prague")
    _track(imported_conn, split, "Tell Me Are We", [(rampa, "primary"), (who, "featured")],
           number=8, album_artist_tag="16BL")
    imported_conn.commit()
    assert "Rampa" in _listed(imported_conn)

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    imported_conn.commit()

    assert stats["albums_merged"] == 1
    assert imported_conn.execute("SELECT COUNT(*) FROM lib2_albums WHERE id=?",
                                 (split,)).fetchone()[0] == 0
    assert imported_conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE album_id=?",
                                 (mine,)).fetchone()[0] == 2
    listed = _listed(imported_conn)
    assert "16BL" in listed and "Rampa" not in listed
    assert [a["title"] for a in Q.get_artist(imported_conn, rampa)["appears_on"]] == [
        "Anjunadeep Open Air Prague"]


def test_the_repair_folds_a_compilation_split_per_performer(imported_conn):
    """Paul McCartney 1/61, Neil Sedaka 2/61: one compilation, one row per
    performer, each with the provider's 61. its files say Various Artists"""
    from core.library2.artist_completeness import compute
    from core.library2.release_artist_repair import rehome_track_lead_releases
    paul = _artist(imported_conn, "Paul McCartney")
    neil = _artist(imported_conn, "Neil Sedaka")
    pieces = {}
    for artist, songs in ((paul, ["Band On The Run"]), (neil, ["Oh Carol", "Calendar Girl"])):
        album = _album(imported_conn, artist, "Sixties Gold", expected_track_count=61)
        pieces[artist] = album
        for n, song in enumerate(songs):
            _track(imported_conn, album, song, [(artist, "primary")], number=n + 1,
                   album_artist_tag="Various Artists")
    imported_conn.commit()
    assert {"Paul McCartney", "Neil Sedaka"} <= _listed(imported_conn)
    assert compute(imported_conn).artists[paul].total == 61

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    imported_conn.commit()

    assert stats["albums_moved"] + stats["albums_merged"] == 2
    albums = imported_conn.execute(
        "SELECT al.id, ar.name FROM lib2_albums al JOIN lib2_artists ar"
        " ON ar.id = al.primary_artist_id WHERE al.title='Sixties Gold'").fetchall()
    assert [row[1] for row in albums] == ["Various Artists"]
    listed = _listed(imported_conn)
    assert "Paul McCartney" not in listed and "Neil Sedaka" not in listed
    facts = compute(imported_conn).artists
    assert facts[paul].total == 1 and facts[neil].total == 2  # their own tracks, not 61
    # each keeps their own songs on the track rows
    assert imported_conn.execute(
        "SELECT COUNT(*) FROM lib2_track_artists ta JOIN lib2_tracks t ON t.id = ta.track_id"
        " WHERE t.album_id=? AND ta.artist_id IN (?,?)",
        (albums[0][0], paul, neil)).fetchone()[0] == 3


def test_the_repair_fetches_a_missing_snapshot_when_the_folder_disagrees(imported_conn):
    """a healer reads the catalogue: a file never read is read once by the
    snapshot fetcher, stored, and the stored snapshot is what decides"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    planet = _artist(imported_conn, "12th Planet")
    phase = _artist(imported_conn, "PhaseOne")
    single = _album(imported_conn, phase, "Taco Bout It", album_type="single")
    track = _track(imported_conn, single, "Taco Bout It", [(phase, "primary")], owned=False)
    # the schema's default snapshot: never read
    imported_conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary)"
                          " VALUES(?, '/music/12th Planet/Taco Bout It/01.flac', 1)", (track,))
    imported_conn.commit()
    reads = []

    def fetch(conn, file_id, path):
        reads.append(path)
        conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?",
                     (json.dumps({"albumartist": "12th Planet"}), file_id))

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    imported_conn.commit()

    assert reads == ["/music/12th Planet/Taco Bout It/01.flac"]
    assert stats["albums_moved"] == 1 and stats["track_ids"] == [track]
    # every start runs the repair, but a file is read once: the next pass
    # reads the stored snapshot (it used to be a once-marker for this)
    again = rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    assert reads == ["/music/12th Planet/Taco Bout It/01.flac"] and again["file_reads"] == 0
    assert imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (single,)).fetchone()[0] == planet
    assert "PhaseOne" not in _listed(imported_conn)


def test_the_repair_leaves_a_locked_album_and_disagreeing_files(imported_conn):
    from core.library2.release_artist_repair import rehome_track_lead_releases
    lead = _artist(imported_conn, "Track Lead")
    mixed = _album(imported_conn, lead, "Mixed Up")
    _track(imported_conn, mixed, "One", [(lead, "primary")], number=1, album_artist_tag="Someone")
    _track(imported_conn, mixed, "Two", [(lead, "primary")], number=2, album_artist_tag="Else")
    hand_set = _album(imported_conn, lead, "Hand Set")
    _track(imported_conn, hand_set, "Three", [(lead, "primary")], album_artist_tag="Someone")
    from core.library2.locks import LIB2_ENTITY_LOCKS_DDL
    imported_conn.execute(LIB2_ENTITY_LOCKS_DDL)
    imported_conn.execute("INSERT INTO lib2_entity_locks(entity_type, entity_id, scopes)"
                          " VALUES('album', ?, 'tags')", (hand_set,))
    imported_conn.commit()

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)

    assert stats["albums_moved"] == stats["albums_merged"] == 0
    # the locked one stays (its lock remembers it), the disagreeing one is no proposal
    assert stats["held"] == [hand_set] and stats["track_ids"] == []


def test_the_repair_leaves_an_album_whose_artist_is_no_performer_there(imported_conn):
    """the old filing put the release under one of its performers. an album
    under an artist credited on none of its tracks was put there on purpose
    (a reassign the files don't know about yet)"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    owner = _artist(imported_conn, "Chosen Owner")
    singer = _artist(imported_conn, "Some Singer")
    album = _album(imported_conn, owner, "Moved By Hand")
    _track(imported_conn, album, "Song", [(singer, "primary")], album_artist_tag="Old Owner")
    imported_conn.commit()

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)

    assert stats["albums_moved"] == stats["albums_merged"] == 0


@pytest.mark.parametrize("tag,library", [
    ("Marc Streitenfeld, Ben Frost", ["Ben Frost"]),
    ("Elton John, Dua Lipa", ["Elton John"]),
])
def test_a_credit_line_nobody_proves_gets_no_artist_of_its_own(imported_conn, tag, library):
    """Nezreka's review of #2372, 2: files tagged with a whole credit line
    that nothing proves a list moved the release to a new artist named after
    the line. it stays"""
    from core.library2.release_artist_repair import plan_rehomes, rehome_track_lead_releases
    for name in library:
        _artist(imported_conn, name)
    lead = _artist(imported_conn, "PNAU")
    album = _album(imported_conn, lead, "Cold Heart")
    _track(imported_conn, album, "Cold Heart", [(lead, "primary")], album_artist_tag=tag)
    imported_conn.commit()
    before = imported_conn.execute("SELECT COUNT(*) FROM lib2_artists").fetchone()[0]

    assert plan_rehomes(imported_conn) == []
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (album,)).fetchone()[0] == lead
    assert imported_conn.execute("SELECT COUNT(*) FROM lib2_artists").fetchone()[0] == before


def test_a_guest_credit_line_goes_to_its_lead_never_to_its_ghost(imported_conn):
    """Nezreka's review of #2372, 2: a ghost row with an id named after the
    whole line ("Blackstreet feat. Dr. Dre & Queen Pen") does not make it one
    artist. a feat. always cuts: the release goes to Blackstreet"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    line = "Blackstreet feat. Dr. Dre & Queen Pen"
    lead = _artist(imported_conn, "Blackstreet", spotify_id="sp-bs")
    ghost = _artist(imported_conn, line, spotify_id="ghost-id")
    dre = _artist(imported_conn, "Dr. Dre")
    album = _album(imported_conn, dre, "No Diggity")
    _track(imported_conn, album, "No Diggity", [(dre, "primary")], album_artist_tag=line)
    imported_conn.commit()

    assert rehome_track_lead_releases(imported_conn, fetch_snapshot=None)["albums_moved"] == 1
    owner = imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                  (album,)).fetchone()[0]
    assert owner == lead != ghost


def test_a_band_named_like_a_list_still_gets_its_release(imported_conn):
    """the evidence that keeps a band whole moves its release: an identified
    "Above & Beyond". A track's contributor list is no evidence of whose
    album it is, so "Simon & Garfunkel" credited as one on a track but known
    nowhere as an act stays where it is filed"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    _artist(imported_conn, "Above & Beyond", spotify_id="sp-ab")
    bayer = _artist(imported_conn, "Andrew Bayer")
    first = _album(imported_conn, bayer, "Group Therapy")
    _track(imported_conn, first, "Sun & Moon", [(bayer, "primary")],
           album_artist_tag="Above & Beyond")
    paul = _artist(imported_conn, "Paul Simon")
    second = _album(imported_conn, paul, "Bookends")
    track = _track(imported_conn, second, "America", [(paul, "primary")],
                   album_artist_tag="Simon & Garfunkel")
    imported_conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source,"
                          " position, name, source_artist_id) VALUES('track', ?, 'spotify', 0,"
                          " 'Simon & Garfunkel', 'sg')", (track,))
    imported_conn.commit()

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    owners = dict(imported_conn.execute(
        "SELECT al.id, ar.name FROM lib2_albums al JOIN lib2_artists ar"
        " ON ar.id = al.primary_artist_id WHERE al.id IN (?, ?)", (first, second)).fetchall())
    assert stats["albums_moved"] == 1
    assert owners == {first: "Above & Beyond", second: "Paul Simon"}


@pytest.mark.parametrize("act,members,identified", [
    ("Angus & Julia Stone", ["Angus", "Julia Stone"], True),
    ("Jonathan Tyler & The Northern Lights", ["Jonathan Tyler", "The Northern Lights"], False),
    ("Jess Gallo & Samson", ["Jess Gallo", "Samson"], False),
])
def test_an_act_its_members_are_listed_for_keeps_its_releases(imported_conn, act, members,
                                                              identified):
    """Nezreka's review of #2372, 1: Deezer lists the members on the tracks,
    the files tag the act. A track's contributor list names who plays, not
    whose album it is, and a whole-credit row only ever goes to an artist
    the Library page lists: no new "Angus", nothing moves"""
    from core.library2.release_artist_repair import plan_rehomes
    act_id = _artist(imported_conn, act, **({"spotify_id": "sp-act"} if identified else {}))
    album = _album(imported_conn, act_id, "An Album")
    track = _track(imported_conn, album, "A Song", [(act_id, "primary")], album_artist_tag=act)
    for pos, member in enumerate(members):
        imported_conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source,"
                              " position, name, source_artist_id) VALUES('track', ?, 'deezer',"
                              " ?, ?, ?)", (track, pos, member, f"dz{pos}"))
    imported_conn.commit()
    assert plan_rehomes(imported_conn) == []


def test_an_alias_target_files_under_its_canonical_artist(imported_conn):
    """Nezreka's review of #2372: a target that is an alias row files under
    the artist it was folded into, not the alias"""
    from core.library2.artist_aliases import link_artist_alias
    from core.library2.release_artist_repair import rehome_track_lead_releases
    real = _artist(imported_conn, "16BL")
    alias = _artist(imported_conn, "Sixteen BL")
    link_artist_alias(imported_conn, alias, real)
    rampa = _artist(imported_conn, "Rampa")
    split = _album(imported_conn, rampa, "Anjunadeep Open Air Prague")
    _track(imported_conn, split, "Tell Me Are We", [(rampa, "primary")],
           album_artist_tag="Sixteen BL")
    imported_conn.commit()

    from core.library2.release_artist_repair import plan_rehomes
    assert [p["target"] for p in plan_rehomes(imported_conn)] == ["16BL"]
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (split,)).fetchone()[0] == real
    # already under the canonical artist: the plan proposes nothing
    assert plan_rehomes(imported_conn) == []


def _own_release(conn, name, **cols):
    """an artist with a release of its own on disk"""
    artist_id = _artist(conn, name, **cols)
    own = _album(conn, artist_id, f"{name}: own")
    _track(conn, own, "Own", [(artist_id, "primary")], album_artist_tag=name)
    return artist_id


@pytest.mark.parametrize("tag,filed,owner", [
    ("Krept & Konan, Abra Cadabra", "Krept", "Krept & Konan"),
    ("A1 x J1", "A1", "A1 x J1"),
])
def test_a_line_starting_with_the_filed_name_is_the_kernels_to_read(imported_conn, tag,
                                                                    filed, owner):
    """Nezreka's 4th review of #2153, through the release repair: a credit
    line that starts with the filed artist's name ("Krept & Konan, ..." under
    Krept) is not that artist with company; the kernel names its owner"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    for name in ("Krept", "Konan", "Abra Cadabra", "A1", "J1", "A1 x J1"):
        _own_release(imported_conn, name)
    _artist(imported_conn, "Krept & Konan", spotify_id="sp-kk")
    lead = imported_conn.execute("SELECT id FROM lib2_artists WHERE name=?",
                                 (filed,)).fetchone()[0]
    album = _album(imported_conn, lead, "The Single")
    _track(imported_conn, album, "The Single", [(lead, "primary")], album_artist_tag=tag)
    imported_conn.commit()

    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert imported_conn.execute(
        "SELECT ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.id=?", (album,)).fetchone()[0] == owner


def test_same_name_is_identity_never_company():
    from core.library2.artist_merges import _same_act, _same_name
    assert _same_name("Oliver Tree", "Oliver") and _same_name("The Beatles", "Beatles")
    assert _same_act("Krept", "Krept & Konan") and not _same_name("Krept", "Krept & Konan")
    assert not _same_name("A1", "A1 x J1")


def test_the_start_runs_the_repair_every_time_after_the_import(legacy_db, imported_conn,
                                                               monkeypatch):
    """a healer, not a once-marker: a release the old filing split after the
    last pass is found on the next start, and the moved files wait in the
    follow-up queue for a findings-only Re-tag and Reorganize run (the start
    runs before the repair worker)"""
    from core.library2 import bootstrap
    from core.library2.bootstrap import _rehome_track_lead_releases
    from core.library2.various_artists_guard import take_findings_followups
    host = _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    split = _album(imported_conn, rampa, "Anjunadeep Open Air Prague")
    first = _track(imported_conn, split, "Tell Me Are We", [(rampa, "primary")],
                   album_artist_tag="16BL")
    imported_conn.commit()
    # not before the upgrade import is done
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "running"})
    assert _rehome_track_lead_releases(legacy_db, imported_conn) == {}
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})

    assert _rehome_track_lead_releases(legacy_db, imported_conn)["albums_moved"] == 1
    assert imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (split,)).fetchone()[0] == host
    first_path = imported_conn.execute("SELECT path FROM lib2_track_files WHERE track_id=?",
                                       (first,)).fetchone()[0]
    assert take_findings_followups(imported_conn) == {
        "library_retag": [first_path], "library_reorganize": [first_path]}
    # a settled library: nothing moves, nothing is queued
    assert _rehome_track_lead_releases(legacy_db, imported_conn) == {}
    assert take_findings_followups(imported_conn) == {}
    # filed wrong after that pass: the next start finds it
    later = _album(imported_conn, rampa, "Another Mix")
    cut = _track(imported_conn, later, "Cut", [(rampa, "primary")], album_artist_tag="16BL")
    imported_conn.commit()
    assert _rehome_track_lead_releases(legacy_db, imported_conn)["albums_moved"] == 1
    cut_path = imported_conn.execute("SELECT path FROM lib2_track_files WHERE track_id=?",
                                     (cut,)).fetchone()[0]
    assert take_findings_followups(imported_conn)["library_retag"] == [cut_path]


def test_the_start_reads_only_the_albums_whose_files_changed(legacy_db, imported_conn,
                                                            monkeypatch):
    """#2372's review, 3: a full pass every start cost 45-60 s on an 11 GB
    library. one full pass per version of the repair, then only the albums
    whose files changed since the last pass"""
    from core.library2 import bootstrap
    from core.library2 import release_artist_repair as R
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    seen = []
    real = R.rehome_track_lead_releases

    def spy(conn, **kw):
        seen.append(kw.get("album_ids"))
        return real(conn, **kw)
    monkeypatch.setattr(R, "rehome_track_lead_releases", spy)
    host = _artist(imported_conn, "16BL")
    first = _album(imported_conn, host, "One")
    one = _track(imported_conn, first, "A", [(host, "primary")], album_artist_tag="16BL")
    second = _album(imported_conn, host, "Two")
    two = _track(imported_conn, second, "B", [(host, "primary")], album_artist_tag="16BL")

    def touch(track, when):
        imported_conn.execute("UPDATE lib2_track_files SET updated_at=? WHERE track_id=?",
                              (when, track))
        imported_conn.commit()
    touch(one, "2030-01-01 00:00:00")
    touch(two, "2030-01-02 00:00:00")

    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert seen == [None]                     # the version's full pass
    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert seen[-1] == [second]               # the last pass's newest file only
    touch(one, "2030-02-01 00:00:00")         # a snapshot of album One arrived
    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    # album Two's file sits on the last mark's second, read again (>=)
    assert sorted(seen[-1]) == sorted([first, second])
    # a new version of the repair reads everything once more
    monkeypatch.setattr(R, "PASS_VERSION", R.PASS_VERSION + 1)
    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert seen[-1] is None


def test_an_album_unlocked_after_the_pass_moves_on_the_next_start(legacy_db, imported_conn,
                                                                   monkeypatch):
    """the start reads only changed albums, and an unlock changes no file:
    the albums a lock held are read again on every start"""
    from core.library2 import bootstrap, locks
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    host = _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    split = _album(imported_conn, rampa, "Anjunadeep Open Air Prague")
    _track(imported_conn, split, "Tell Me Are We", [(rampa, "primary")], album_artist_tag="16BL")
    imported_conn.execute(locks.LIB2_ENTITY_LOCKS_DDL)
    locks.set_lock(imported_conn, "album", split, ["match"])
    imported_conn.commit()

    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (split,)).fetchone()[0] == rampa
    locks.clear_lock(imported_conn, "album", split)
    imported_conn.execute("UPDATE lib2_track_files SET updated_at='2000-01-01 00:00:00'")
    imported_conn.commit()

    assert bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)["albums_moved"] == 1
    assert imported_conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (split,)).fetchone()[0] == host


def test_an_unreadable_file_is_not_read_again_every_start(imported_conn):
    """a failed read stores its own sentinel (missing_tags_json 'null'):
    the start's repair doesn't go back to the file each time"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    phase = _artist(imported_conn, "PhaseOne")
    single = _album(imported_conn, phase, "Broken File", album_type="single")
    track = _track(imported_conn, single, "Broken File", [(phase, "primary")], owned=False)
    imported_conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary)"
                          " VALUES(?, '/music/12th Planet/Broken File/01.flac', 1)", (track,))
    imported_conn.commit()
    reads = []

    def fetch(conn, file_id, path):
        reads.append(path)
        conn.execute("UPDATE lib2_track_files SET tags_json='{}', missing_tags_json='null'"
                     " WHERE id=?", (file_id,))

    rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    assert len(reads) == 1


@pytest.mark.parametrize("title,performers", [
    ("Taxi 5 (Bande originale inspirée du film)",
     [("Lartiste", "Attache ta ceinture", 3),
      ("Alonzo", "Santana", 5),
      ("Marwa Loud", "Calma", 9)]),
    ("Midnight Signal OST",
     [("Performer Alpha", "Opening Theme", 1),
      ("Performer Beta", "Chase Scene", 4),
      ("Performer Gamma", "End Credits", 8)]),
])
def test_unread_split_release_foldered_under_track_artist_is_rehomed_and_keeps_featured(
        imported_conn, title, performers):
    """A compilation or soundtrack split across performers whose folders ALSO
    carry each performer's name (/Transfer/Lartiste/Taxi 5/...) still gets its
    unread albumartist tag checked, merges into one release under Various
    Artists, and keeps every merged performer credited as featured (Appears On).
    Unrelated unique solo albums with matching folders cost zero disk reads."""
    from core.library2.release_artist_repair import rehome_track_lead_releases

    artist_ids = {}
    for name, song, num in performers:
        aid = _artist(imported_conn, name)
        artist_ids[name] = aid
        alb = _album(imported_conn, aid, title)
        trk = _track(imported_conn, alb, song, [(aid, "primary")], number=num, owned=False)
        imported_conn.execute(
            "INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?,?,1)",
            (trk, f"/app/Transfer/{name}/{title}/{num:02d} - {song}.flac"))

    # An unrelated unique solo album in its own artist folder must not be read.
    solo = _artist(imported_conn, "Solo Act")
    solo_alb = _album(imported_conn, solo, "Completely Unique Record")
    solo_trk = _track(imported_conn, solo_alb, "Track 1", [(solo, "primary")], owned=False)
    solo_path = "/app/Transfer/Solo Act/Completely Unique Record/01 - Track 1.flac"
    imported_conn.execute(
        "INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?,?,1)",
        (solo_trk, solo_path))
    imported_conn.commit()

    reads = []

    def fetch(conn, file_id, path):
        reads.append(path)
        conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?",
                     (json.dumps({"albumartist": "Various Artists"}), file_id))

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    imported_conn.commit()

    assert solo_path not in reads
    assert len(reads) == 3
    assert stats["albums_moved"] == 1 and stats["albums_merged"] == 2
    rows = imported_conn.execute(
        "SELECT al.id, ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.title=?", (title,)).fetchall()
    assert len(rows) == 1 and rows[0][1] == "Various Artists"
    kept_album_id = rows[0][0]
    featured = {r[0] for r in imported_conn.execute(
        "SELECT artist_id FROM lib2_album_artists WHERE album_id=? AND role='featured'",
        (kept_album_id,))}
    assert set(artist_ids.values()) <= featured


@pytest.mark.parametrize("duo_name,member_name,album_title,song_title", [
    ("Bigflo & Oli", "Oli", "Karma", "tumemanques"),
    ("Daft & Punk", "Punk", "Shared Horizon", "Solo Interlude"),
])
def test_solo_track_split_off_duo_album_merges_even_when_folder_matches_member(
        imported_conn, duo_name, member_name, album_title, song_title):
    """Reported shape (Karma: Bigflo & Oli vs Oli) and hostile twin: a solo
    track split into the member's own folder still merges back into the
    identified duo's album and preserves the member's featured credit."""
    from core.library2.release_artist_repair import rehome_track_lead_releases

    duo = _artist(imported_conn, duo_name, musicbrainz_id="f4824366-d97b-4929-a970-a94845306f4a")
    member = _artist(imported_conn, member_name)
    duo_album = _album(imported_conn, duo, album_title)
    _track(imported_conn, duo_album, "Opening Track", [(duo, "primary")],
           number=1, album_artist_tag=duo_name)

    split_album = _album(imported_conn, member, album_title)
    split_track = _track(imported_conn, split_album, song_title, [(member, "primary")],
                         number=11, owned=False)
    imported_conn.execute(
        "INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?,?,1)",
        (split_track, f"/app/Transfer/{member_name}/{album_title}/11 - {song_title}.flac"))
    imported_conn.commit()

    def fetch(conn, file_id, path):
        conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?",
                     (json.dumps({"albumartist": duo_name}), file_id))

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    imported_conn.commit()

    assert stats["albums_merged"] == 1
    owners = [r[0] for r in imported_conn.execute(
        "SELECT ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.title=?", (album_title,))]
    assert owners == [duo_name]
    roles = {r[0]: r[1] for r in imported_conn.execute(
        "SELECT artist_id, role FROM lib2_album_artists WHERE album_id=?", (duo_album,))}
    assert roles[duo] == "primary" and roles[member] == "featured"


def test_unread_single_track_compilation_in_performer_folder_is_checked(imported_conn):
    """Even with only one performer in the library, an unread album typed
    compilation under a non-VA artist has its embedded albumartist read."""
    from core.library2.release_artist_repair import rehome_track_lead_releases

    performer = _artist(imported_conn, "Performer One")
    comp = _album(imported_conn, performer, "Lone Compilation", album_type="compilation")
    trk = _track(imported_conn, comp, "Hit Single", [(performer, "primary")], owned=False)
    imported_conn.execute(
        "INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?,?,1)",
        (trk, "/app/Transfer/Performer One/Lone Compilation/01 - Hit Single.flac"))
    imported_conn.commit()

    def fetch(conn, file_id, path):
        conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?",
                     (json.dumps({"albumartist": "Various Artists"}), file_id))

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=fetch)
    assert stats["albums_moved"] == 1
    owner = imported_conn.execute(
        "SELECT ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.id=?", (comp,)).fetchone()[0]
    assert owner == "Various Artists"


def test_unsplit_multi_artist_lead_credit_still_rehomes_but_featured_only_does_not(imported_conn):
    """Before Split Artists runs, a track credited to 'Lartiste, Naza' on an
    album filed under Lartiste still proves Lartiste leads the track; a track
    credited to 'Naza feat. Lartiste' (featured only) does not."""
    from core.library2.release_artist_repair import rehome_track_lead_releases

    lartiste = _artist(imported_conn, "Lartiste")
    combined_lead = _artist(imported_conn, "Lartiste, Naza")
    combined_feat = _artist(imported_conn, "Naza feat. Lartiste")

    lead_album = _album(imported_conn, lartiste, "Soundtrack Lead")
    _track(imported_conn, lead_album, "Attache ta ceinture", [(combined_lead, "primary")],
           album_artist_tag="Various Artists")

    feat_album = _album(imported_conn, lartiste, "Soundtrack Featured")
    _track(imported_conn, feat_album, "Guest Cut", [(combined_feat, "primary")],
           album_artist_tag="Various Artists")
    imported_conn.commit()

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert stats["albums_moved"] == 1
    owners = {r[0]: r[1] for r in imported_conn.execute(
        "SELECT al.id, ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.id IN (?,?)", (lead_album, feat_album))}
    assert owners[lead_album] == "Various Artists"
    assert owners[feat_album] == "Lartiste"


@pytest.mark.parametrize("state", ["done", "waiting_for_source"])
def test_the_worker_heals_what_a_job_just_read_without_a_restart(legacy_db, imported_conn, monkeypatch,
                                                                 state):
    """a snapshot a job stored makes a filing provable: the release moves
    right after that job, the finding that would write the old artist is
    settled, its files go to Re-tag and Reorganize, and the next tick has
    nothing to do. an install
    that never had a legacy library stays ``waiting_for_source`` for good and
    is healed like any other"""
    from core.library2 import bootstrap
    from core.library2 import release_artist_repair as R
    from core.library2.various_artists_guard import take_findings_followups
    from core.repair_worker import RepairWorker

    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": state})
    monkeypatch.setattr(R, "fetch_tag_snapshot", lambda *_a, **_k: None)
    worker = RepairWorker(legacy_db)
    singer = _artist(imported_conn, "Track Lead")
    album = _album(imported_conn, singer, "Best Of Compilation")
    track = _track(imported_conn, album, "Song", [(singer, "primary")], owned=False)
    path = "/app/Transfer/Track Lead/Best Of Compilation/02 - Song.flac"
    imported_conn.execute(
        "INSERT INTO lib2_track_files(track_id, path, is_primary, tags_json, updated_at)"
        " VALUES(?,?,1,'{}','2030-01-01 00:00:00')", (track, path))
    imported_conn.commit()

    def owner():
        return imported_conn.execute(
            "SELECT ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
            " WHERE al.id=?", (album,)).fetchone()[0]

    worker._maybe_rehome_releases(force=True)
    assert owner() == "Track Lead"
    imported_conn.execute(
        "UPDATE lib2_track_files SET tags_json=?, updated_at='2030-01-02 00:00:00' WHERE track_id=?",
        (json.dumps({"albumartist": "Various Artists"}), track))
    _findings_table(imported_conn)
    finding_id = imported_conn.execute(
        "INSERT INTO repair_findings(job_id, finding_type, severity, entity_type, entity_id,"
        " file_path, title, description, status)"
        " VALUES('library_retag','library_retag','info','track',?,?,'Tags out of date',"
        " 'Album artist: Various Artists -> Track Lead','pending')",
        (f"lib2:{track}", path)).lastrowid
    imported_conn.commit()

    assert worker._maybe_rehome_releases(force=True)["albums_moved"] == 1
    assert owner() == "Various Artists" and worker._followups_next == 0.0
    assert tuple(imported_conn.execute("SELECT status, user_action FROM repair_findings WHERE id=?",
                                       (finding_id,)).fetchone()) == ("resolved", "obsolete")
    assert take_findings_followups(imported_conn) == {
        "library_retag": [path], "library_reorganize": [path]}
    monkeypatch.setattr(R, "rehome_track_lead_releases", lambda *a, **k: pytest.fail("nothing changed"))
    assert worker._maybe_rehome_releases(force=True) == {}


def test_the_idle_worker_asks_the_provider_and_heals_in_one_go(legacy_db, imported_conn, monkeypatch):
    """a tracklist that names other leads than the filed artist: the healer
    asks for the release's artist through the fetcher, at most so many a
    tick, and an album still unasked is read again though nothing changed"""
    from core.library2 import album_versions, bootstrap, provider_credits, release_credit
    from core.repair_worker import RepairWorker
    from tests.library2.test_release_credit import SCORE, _owner, _soundtrack_per_singer

    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "waiting_for_source"})
    monkeypatch.setattr(provider_credits, "ONLINE_REFRESH", True)
    monkeypatch.setattr(release_credit, "MAX_LOOKUPS", 2)
    monkeypatch.setattr(album_versions, "fetch_release_facts", lambda provider, release_id: {
        "title": SCORE, "artists": [{"name": "The Composer", "id": "77"}]})
    rows = _soundtrack_per_singer(imported_conn)
    imported_conn.commit()
    worker = RepairWorker(legacy_db)
    worker.enabled = True

    assert "albums_moved" not in worker._maybe_rehome_releases(force=True)   # a job's end asks no one
    worker._rehome_next = 0.0
    assert worker._maybe_rehome_releases() == {
        "albums_checked": 2, "albums_moved": 1, "albums_merged": 1, "files_followed_up": 2}
    worker._rehome_next = 0.0
    assert worker._maybe_rehome_releases()["albums_merged"] == 1
    left = {_owner(imported_conn, album) for album, _t in rows.values()} - {None}
    assert left == {"The Composer"}
    worker._rehome_next = 0.0
    assert worker._maybe_rehome_releases() == {}


@pytest.fixture
def asking(legacy_db, imported_conn, monkeypatch):
    """an idle worker over a library whose releases wait for their provider.
    ``answers``: what it says by release id, ``asked`` and ``read``: whom the
    worker asked and which albums each pass read"""
    from types import SimpleNamespace
    from core.library2 import album_versions, bootstrap, provider_credits, release_credit
    from core.library2 import release_artist_repair as R
    from core.repair_worker import RepairWorker
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "waiting_for_source"})
    monkeypatch.setattr(provider_credits, "ONLINE_REFRESH", True)
    monkeypatch.setattr(release_credit, "MAX_LOOKUPS", 2)
    asked, answers, read, real = [], {}, [], R.rehome_track_lead_releases
    here = threading.get_ident()

    def facts(provider, release_id):
        asked.append((provider, release_id))
        return answers.get(release_id)

    def spy(conn, **kw):
        # a worker an earlier test left running can wake up in the middle
        if threading.get_ident() == here:
            read.append(kw["album_ids"])
        return real(conn, **kw)
    monkeypatch.setattr(album_versions, "fetch_release_facts", facts)
    monkeypatch.setattr(R, "rehome_track_lead_releases", spy)
    worker = RepairWorker(legacy_db)
    worker.enabled = True

    def idle():
        worker._rehome_next = 0.0
        return worker._maybe_rehome_releases()
    return SimpleNamespace(conn=imported_conn, asked=asked, answers=answers, read=read, idle=idle)


def _mixes(conn, count, *, provider="deezer", first_id=900):
    """``count`` mixes filed under a performer; their source knows the host"""
    from tests.library2.test_release_credit import _row
    albums = []
    for number in range(count):
        singer = _artist(conn, f"Performer {provider} {number}")
        albums.append(_row(conn, singer, f"Mix {first_id + number}", first_id + number, "Cut",
                           [(singer, "primary")],
                           [("Cut", [f"Performer {provider} {number}"]), ("Other", ["The Host"])],
                           provider=provider)[0])
    # no two files stored in the same second: a mark's own second is read again
    conn.execute("UPDATE lib2_track_files SET updated_at=datetime('2030-01-01', '+' || id || ' seconds')")
    conn.commit()
    return albums


def _the_host_has(*release_ids):
    return {str(i): {"title": f"Mix {i}", "artists": ["The Host"]} for i in release_ids}


def test_an_idle_minute_reads_only_the_albums_it_asked_about(asking):
    """a 72,000 album library had 4,400 releases waiting. read again in full
    every minute, twice, that was 20 seconds of work a minute for two hours"""
    albums = _mixes(asking.conn, 12)
    asking.answers.update(_the_host_has(*range(900, 912)))
    asking.idle()
    assert asking.read == [None, albums[:2]]          # the version's full pass, then the two it asked about
    asking.conn.execute("DELETE FROM lib2_albums WHERE id=?", (albums[2],))   # gone while it waited
    asking.conn.commit()
    for _minute in range(6):
        asking.idle()
    # what the last answers and the newest file changed, or the next two: never the whole queue
    assert max(len(scope) for scope in asking.read[1:]) <= 4
    assert asking.asked == [("deezer", str(n)) for n in range(900, 912) if n != 902]
    assert {_filed(asking.conn, album) for album in albums if album != albums[2]} == {"The Host"}
    assert asking.idle() == {} and asking.idle() == {}


def test_a_service_that_is_down_does_not_hold_up_the_others(asking):
    """the first in the queue were always the ones it could not ask about"""
    from core import outage
    down, up = _mixes(asking.conn, 3), _mixes(asking.conn, 2, provider="discogs", first_id=50)
    asking.answers.update(_the_host_has(900, 901, 902, 50, 51))
    outage.get("deezer").trip("timed out")
    asking.idle()
    assert [_filed(asking.conn, album) for album in up] == ["The Host"] * 2
    assert asking.asked == [("discogs", "50"), ("discogs", "51")]
    asked = len(asking.read)
    assert asking.idle() is not None and asking.idle() == {}
    assert len(asking.read) <= asked + 1              # nothing to ask: nothing is read again
    outage.reset_all()
    asking.idle()
    asking.idle()
    assert [_filed(asking.conn, album) for album in down] == ["The Host"] * 3


def test_an_empty_answer_is_asked_for_again_by_itself(asking):
    """it can be an outage nobody noticed. nothing about the album changes, so
    without its own date it was never asked about again"""
    album, = _mixes(asking.conn, 1)
    asking.idle()
    asking.idle()
    assert asking.asked == [("deezer", "900")] and _filed(asking.conn, album) == "Performer deezer 0"
    reads = len(asking.read)
    assert asking.idle() == {} and len(asking.read) == reads      # and not looked at before its time
    asking.answers.update(_the_host_has(900))
    for table, column in (("library_provider_snapshots", "fetched_at"), ("lib2_release_rehome_to_ask", "due")):
        asking.conn.execute(f"UPDATE {table} SET {column}='2020-01-01T00:00:00.000000+00:00'")
    asking.conn.commit()
    asking.idle()
    assert len(asking.asked) == 2 and _filed(asking.conn, album) == "The Host"
    asking.idle()
    assert asking.idle() == {}


# --- the repair next to everything else that runs ------------------------------

def _unread_split(conn, host, performer, title):
    """a release filed under its performer whose file nobody read yet; the
    folder names the host, so the repair asks the file"""
    album = _album(conn, performer, title)
    track = _track(conn, album, "Cut", [(performer, "primary")], owned=False)
    file_id = conn.execute(
        "INSERT INTO lib2_track_files(track_id, path, is_primary, tags_json) VALUES(?,?,1,'{}')",
        (track, f"/music/{host}/{title}/01 Cut.flac")).lastrowid
    return album, track, file_id


def _filed(conn, album_id):
    return conn.execute(
        "SELECT ar.name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.id=?", (album_id,)).fetchone()[0]


def _files_say(monkeypatch, artist, seen=None, before=None):
    """every file read names ``artist`` as its album artist, stored like the
    real snapshot fetcher stores it"""
    from core.library2 import release_artist_repair as R
    real = R.rehome_track_lead_releases

    def fetch(conn, file_id, path):
        if before is not None:
            before()
        if seen is not None:
            seen.append(path)
        conn.execute("UPDATE lib2_track_files SET tags_json=?, updated_at=CURRENT_TIMESTAMP"
                     " WHERE id=?", (json.dumps({"albumartist": artist}), file_id))
        return True
    monkeypatch.setattr(R, "rehome_track_lead_releases",
                        lambda conn, **kw: real(conn, **{"fetch_snapshot": fetch, **kw}))
    return fetch


def test_reading_files_leaves_the_database_to_everyone_else(legacy_db, imported_conn, monkeypatch):
    """a pass may read thousands of files. the first snapshot it stored held
    the write lock until the last file was read, and every download, scan and
    page waited behind it"""
    from core.library2 import bootstrap
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    albums = [_unread_split(imported_conn, "16BL", rampa, f"Mix {n}")[0] for n in range(3)]
    imported_conn.commit()
    others = []

    def someone_else_writes():
        other = legacy_db._get_connection()
        try:
            other.execute("PRAGMA busy_timeout=200")
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
            others.append("wrote")
        finally:
            other.close()
    _files_say(monkeypatch, "16BL", before=someone_else_writes)

    stats = bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert others == ["wrote"] * 3 and stats["file_reads"] == 3
    assert {_filed(imported_conn, a) for a in albums} == {"16BL"}


def test_a_pass_cut_short_leaves_the_rest_for_the_next(legacy_db, imported_conn, monkeypatch):
    """stopped between two files: what it read stays read, and neither the
    version's mark nor the newest-change mark moves, or the rest would never
    be looked at again"""
    from core.library2 import bootstrap
    from core.library2.release_artist_repair import PASS_VERSION
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    albums = [_unread_split(imported_conn, "16BL", rampa, f"Mix {n}")[0] for n in range(3)]
    imported_conn.commit()
    seen = []
    _files_say(monkeypatch, "16BL", seen)

    stats = bootstrap._rehome_track_lead_releases(
        legacy_db, imported_conn, should_stop=lambda: len(seen) >= 2)
    assert stats["stopped"] and len(seen) == 2
    marks = {r[0] for r in imported_conn.execute("SELECT name FROM lib2_upgrade_repairs")}
    assert not marks & {f"track_lead_releases_rehomed_v{PASS_VERSION}", bootstrap._REHOME_SEEN}

    stats = bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert len(seen) == 3 and not stats.get("stopped")       # the third file, no file twice
    assert {_filed(imported_conn, a) for a in albums} == {"16BL"}


def test_a_pass_cut_short_between_two_releases_follows_up_what_it_moved(legacy_db, imported_conn,
                                                                       monkeypatch):
    from core.library2 import bootstrap
    from core.library2.various_artists_guard import take_findings_followups
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    albums = []
    for n in range(3):
        album = _album(imported_conn, rampa, f"Mix {n}")
        _track(imported_conn, album, "Cut", [(rampa, "primary")], album_artist_tag="16BL")
        albums.append(album)
    imported_conn.commit()

    def moved():
        return sum(_filed(imported_conn, a) == "16BL" for a in albums)
    stats = bootstrap._rehome_track_lead_releases(
        legacy_db, imported_conn, should_stop=lambda: moved() >= 1)
    assert stats["stopped"] and stats["albums_moved"] == 1 and moved() == 1
    assert len(take_findings_followups(imported_conn)["library_retag"]) == 1
    assert bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)["albums_moved"] == 2


@pytest.fixture
def idle_worker(legacy_db, imported_conn, monkeypatch):
    """a switched-on worker past its first two minutes, and a release its next
    idle pass will move"""
    from core.library2 import bootstrap
    from core.repair_worker import RepairWorker
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    album = _album(imported_conn, rampa, "Anjunadeep Open Air Prague")
    _track(imported_conn, album, "Tell Me Are We", [(rampa, "primary")], album_artist_tag="16BL")
    imported_conn.commit()
    worker = RepairWorker(legacy_db)
    worker.enabled = True
    worker._rehome_next = 0.0
    worker.moved = lambda: _filed(imported_conn, album) == "16BL"
    return worker


def test_the_idle_pass_waits_out_the_rush_of_a_start(idle_worker):
    """the start's own passes run in the first minutes, this repair with them"""
    del idle_worker._rehome_next
    assert idle_worker._maybe_rehome_releases() is None
    assert not idle_worker.moved()
    idle_worker._rehome_next = 0.0
    assert idle_worker._maybe_rehome_releases()["albums_moved"] == 1


def test_a_switched_off_worker_repairs_nothing_on_its_own(idle_worker):
    idle_worker.enabled = False
    assert idle_worker._maybe_rehome_releases() is None
    assert not idle_worker.moved()
    # a job someone started by hand still ends with it
    assert idle_worker._maybe_rehome_releases(force=True)["albums_moved"] == 1


def test_the_idle_pass_gives_way_to_a_queued_job(idle_worker):
    idle_worker._force_run_queue.append("dead_file_cleaner")
    assert idle_worker._maybe_rehome_releases() == {"stopped": True}
    assert not idle_worker.moved()
    idle_worker._force_run_queue.clear()
    idle_worker._rehome_next = 0.0
    assert idle_worker._maybe_rehome_releases()["albums_moved"] == 1


def test_after_a_job_the_pass_runs_to_its_end(idle_worker):
    """that job's safe fixes are applied next: another queued job is no reason
    to leave them the findings this settles"""
    idle_worker._force_run_queue.append("dead_file_cleaner")
    assert idle_worker._maybe_rehome_releases(force=True)["albums_moved"] == 1


def test_no_pass_beside_the_starts_own(idle_worker):
    from core.library2.migration_gate import migration_activity
    with migration_activity():
        assert idle_worker._maybe_rehome_releases(force=True) is None
        assert not idle_worker.moved()
    assert idle_worker._maybe_rehome_releases(force=True)["albums_moved"] == 1


def test_two_lanes_never_repair_at_the_same_time(idle_worker):
    """a job ending on the side lane asks for a pass while the worker's own
    may be at it: the idle one skips its turn"""
    from core import repair_worker
    with repair_worker._REHOME_TURN:
        assert idle_worker._maybe_rehome_releases() is None
    assert not idle_worker.moved()
    idle_worker._rehome_next = 0.0
    assert idle_worker._maybe_rehome_releases()["albums_moved"] == 1
    assert not repair_worker._REHOME_TURN.locked()


def test_an_idle_pass_at_a_slow_provider_gives_way_to_a_jobs_end(idle_worker, monkeypatch):
    """the idle pass asks up to 40 providers. a job ending on the side lane
    waited for the last of them"""
    import threading
    import time
    from core.library2 import bootstrap
    order, sides = [], []

    def repair(_db, _conn, *, should_stop, lookups, **_kw):
        if not lookups:
            order.append("job's end")
            return {}
        sides.append(threading.Thread(target=idle_worker._maybe_rehome_releases, kwargs={"force": True}))
        sides[0].start()
        patience = time.monotonic() + 10
        while not should_stop() and time.monotonic() < patience:
            time.sleep(0.01)
        order.append("idle gave way" if should_stop() else "idle finished")
        return {"stopped": True}
    monkeypatch.setattr(bootstrap, "_rehome_track_lead_releases", repair)

    assert idle_worker._maybe_rehome_releases() == {"stopped": True}
    sides[0].join(10)
    assert order == ["idle gave way", "job's end"]
    assert not idle_worker._rehome_wanted


def test_a_change_that_lands_during_a_pass_is_read_by_the_next(idle_worker, imported_conn,
                                                              legacy_db, monkeypatch):
    from core.library2 import release_artist_repair as R
    real = R.rehome_track_lead_releases
    rampa = imported_conn.execute("SELECT id FROM lib2_artists WHERE name='Rampa'").fetchone()[0]
    late = []

    def while_it_runs(conn, **kw):
        stats = real(conn, **kw)
        if not late:
            late.append(_album(imported_conn, rampa, "Another Mix"))
            track = _track(imported_conn, late[0], "Cut", [(rampa, "primary")],
                           album_artist_tag="16BL")
            imported_conn.execute("UPDATE lib2_track_files SET updated_at='2031-01-01 00:00:00'"
                                  " WHERE track_id=?", (track,))
            imported_conn.commit()
        return stats
    monkeypatch.setattr(R, "rehome_track_lead_releases", while_it_runs)

    assert idle_worker._maybe_rehome_releases(force=True)["albums_moved"] == 1
    assert _filed(imported_conn, late[0]) == "Rampa"
    assert idle_worker._maybe_rehome_releases(force=True)["albums_moved"] == 1
    assert _filed(imported_conn, late[0]) == "16BL"
    assert idle_worker._maybe_rehome_releases(force=True) == {}


def test_only_findings_about_the_album_artist_are_settled(imported_conn):
    """a wrong title is still wrong after the move. closed with the rest, it
    stayed unreported for a week"""
    from core.library2.release_artist_repair import rehome_track_lead_releases
    _findings_table(imported_conn)
    _artist(imported_conn, "16BL")
    rampa = _artist(imported_conn, "Rampa")
    album = _album(imported_conn, rampa, "Anjunadeep Open Air Prague")
    tracks = [_track(imported_conn, album, name, [(rampa, "primary")], number=n,
                     album_artist_tag="16BL")
              for n, name in enumerate(("One", "Two", "Three"), 1)]

    def finding(track, diff):
        return imported_conn.execute(
            "INSERT INTO repair_findings(job_id, finding_type, severity, status, entity_type,"
            " entity_id, title, details_json) VALUES('library_retag','library_retag','info',"
            "'pending','track',?,'Tags out of date',?)",
            (f"lib2:{track}", json.dumps({"diff": diff}))).lastrowid
    artist_row = {"field": "Album Artist", "file_key": "album_artist", "changed": True}
    title_row = {"field": "Title", "file_key": "title", "changed": True}
    wrong_artist = finding(tracks[0], [title_row, artist_row])
    wrong_title = finding(tracks[1], [title_row, {**artist_row, "changed": False}])
    elsewhere = finding(987654, [artist_row])

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert stats["albums_moved"] == 1 and stats["retag_findings_retired"] == 1
    status = dict(imported_conn.execute("SELECT id, status FROM repair_findings").fetchall())
    assert status == {wrong_artist: "resolved", wrong_title: "pending", elsewhere: "pending"}
