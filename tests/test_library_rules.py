"""#2332: secondary library rules. which albums go to the secondary folder
(holiday music, a genre, an album title, never a name), that an album is
decided once and never split, that downloads are filed there, that owned
albums move there with a preview first, and that ownership and the visibility
check see the folder."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core import audiobook_routing
from core import holiday_music as H
from core import library_rules as R
from core.library2.sql_util import on_server_sql
from database.music_database import MusicDatabase
from tests import lib2_seed as seed


class Config:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


@pytest.fixture
def folders(tmp_path, monkeypatch):
    main = tmp_path / "Transfer"
    second = tmp_path / "Holiday"
    main.mkdir()
    second.mkdir()
    monkeypatch.setattr("core.imports.paths.shared_transfer_root", lambda: str(main))
    return main, second


@pytest.fixture
def config(folders, monkeypatch):
    _, second = folders
    cfg = Config({"library.secondary_enabled": True, "library.secondary_path": str(second),
                  "library.secondary_name": "Holiday", "library.secondary_match_holiday": True})
    real = R.rules
    monkeypatch.setattr(R, "rules", lambda config=None: real(config or cfg))
    # the libraries after the secondary one read the same stand-in, never live config
    monkeypatch.setattr(R, "_config", lambda: cfg)
    # no profile has a library of its own unless a test says so
    monkeypatch.setattr(R, "_own_library_roots", lambda: [])
    # the primary metadata source, never the live one
    monkeypatch.setattr("core.metadata.registry.get_configured_primary_source", lambda: "spotify")
    R.forget_decisions()
    H.forget_cache()
    yield cfg
    R.forget_decisions()
    H.forget_cache()


@pytest.fixture
def db(tmp_path, monkeypatch):
    database = MusicDatabase(str(tmp_path / "music.db"))
    monkeypatch.setattr(audiobook_routing, "_database", lambda: database)
    monkeypatch.setattr("database.music_database.get_database", lambda: database)
    return database


def _ctx(artist, album, album_genres=(), artist_genres=()):
    return {"artist": {"name": artist, "genres": list(artist_genres)},
            "album": {"name": album, "genres": list(album_genres),
                      "artists": [{"name": artist}]},
            "track_info": {"name": "Track", "artists": [{"name": artist}]}}


# ── the settings ────────────────────────────────────────────────────────────

def test_off_by_default():
    current = R.rules(Config())
    assert not current.enabled and not current.active
    assert current.match_holiday and current.name == "Holiday"


def test_a_folder_inside_the_main_library_is_refused(folders):
    main, _ = folders
    current = R.rules(Config({"library.secondary_enabled": True,
                              "library.secondary_path": str(main / "Holiday")}))
    assert not current.active and "inside" in current.problem


def test_no_rule_no_routing(folders):
    _, second = folders
    current = R.rules(Config({"library.secondary_enabled": True,
                              "library.secondary_path": str(second),
                              "library.secondary_match_holiday": False}))
    assert not current.active and current.problem == "no rule set"


def test_terms_split_on_bars_and_commas():
    assert R._terms("Christmas | xmas,  holiday ") == ["christmas", "xmas", "holiday"]


# ── the album decision ──────────────────────────────────────────────────────

@pytest.mark.parametrize("artist,album,genres,artist_genres", [
    ("Billie Holiday", "Lady Day: The Best of Billie Holiday", ["jazz"], ["jazz"]),
    ("Billie Holiday", "The Billie Holiday Collection", [], []),
    ("Green Day", "American Idiot", ["punk"], ["punk"]),
    ("Madonna", "Madonna", ["pop"], ["pop"]),
    ("Weezer", "Holiday", ["holiday"], []),          # an album called holiday by anyone
    ("Mike Christmas", "First Record", [], ["mike christmas"]),
    ("Mariah Carey", "Daydream", ["pop"], ["pop", "christmas"]),
    ("Mariah Carey", "Daydream", ["pop"], ["Holiday", "pop"]),    # what services call her
    ("Mannheim Steamroller", "Fresh Aire 2", [], ["Christmas", "new age"]),  # a flag on the artist
])
def test_names_never_route(config, artist, album, genres, artist_genres):
    hit, _ = R.album_matches(R.rules(), artist=artist, album=album, album_genres=genres,
                             artist_genres=artist_genres)
    assert not hit


@pytest.mark.parametrize("artist,album,genres,artist_genres", [
    ("Mariah Carey", "Merry Christmas", [], ["pop"]),
    ("Various", "Now That's What I Call Xmas", [], []),
    ("Pentatonix", "That's Christmas to Me", [], []),
    ("Someone", "Winter Songs", ["Christmas"], []),
])
def test_holiday_albums_route(config, artist, album, genres, artist_genres):
    hit, why = R.album_matches(R.rules(), artist=artist, album=album, album_genres=genres,
                               artist_genres=artist_genres)
    assert hit and why == "holiday"


def test_genre_and_album_title_rules(config):
    config.values.update({"library.secondary_match_holiday": False,
                          "library.secondary_genres": "children|kids",
                          "library.secondary_album_titles": "lullaby"})
    current = R.rules()
    assert R.album_matches(current, artist="X", album="Y", album_genres=["Children's Music"]) == (True, "genre")
    assert R.album_matches(current, artist="X", album="Bedtime Lullaby Songs") == (True, "album title")
    # whole words: "lullabye" is not "lullaby"
    assert not R.album_matches(current, artist="X", album="Lullabye")[0]
    # holiday is off: a christmas album stays
    assert not R.album_matches(current, artist="X", album="Merry Christmas")[0]


def test_hand_flags_decide(config, db):
    H.set_override(db, "album", True, artist="Bing Crosby", album="Songs I Love")
    H.set_override(db, "album", False, artist="Someone", album="Christmas Island Surf")
    overrides = H.load_overrides(db)
    current = R.rules()
    assert R.album_matches(current, artist="Bing Crosby", album="Songs I Love",
                           overrides=overrides)[0]
    assert not R.album_matches(current, artist="Someone", album="Christmas Island Surf",
                               overrides=overrides)[0]


# ── downloads ───────────────────────────────────────────────────────────────

def test_a_holiday_album_download_goes_to_the_secondary_folder(config, db, folders):
    from core.imports.paths import transfer_root_for_context
    main, second = folders
    assert transfer_root_for_context(_ctx("Mariah Carey", "Merry Christmas")) == str(second)
    assert transfer_root_for_context(_ctx("Billie Holiday", "Lady in Satin")) == str(main)
    assert transfer_root_for_context(_ctx("Green Day", "Holiday")) == str(main)


def test_off_means_the_main_folder(config, db, folders):
    from core.imports.paths import transfer_root_for_context
    main, _ = folders
    config.values["library.secondary_enabled"] = False
    assert transfer_root_for_context(_ctx("Mariah Carey", "Merry Christmas")) == str(main)


def test_one_album_is_decided_once(config, db, folders):
    _, second = folders
    first = R.secondary_root_for_context(_ctx("Someone", "Winter Songs", ["Christmas"]), db)
    # a later track of the same album whose context lost its genres
    later = R.secondary_root_for_context(_ctx("Someone", "Winter Songs"), db)
    assert first == later == str(second)


def test_an_album_already_owned_stays_where_it_is(config, db, folders):
    main, second = folders
    with db._get_connection() as conn:
        seed.track(conn, "Mariah Carey", "Merry Christmas", "All I Want",
                   path=str(main / "Mariah Carey" / "Merry Christmas" / "01.flac"))
        seed.track(conn, "Someone", "Pop Record", "Song",
                   path=str(second / "Someone" / "Pop Record" / "01.flac"))
        conn.commit()
    # its other tracks join it in the main folder: it is never split
    assert R.secondary_root_for_context(_ctx("Mariah Carey", "Merry Christmas"), db) is None
    # an album someone put in the secondary folder keeps getting its tracks there
    assert R.secondary_root_for_context(_ctx("Someone", "Pop Record"), db) == str(second)


def test_library_genres_count(config, db, folders):
    _, second = folders
    with db._get_connection() as conn:
        seed.album(conn, "Someone", "Winter", genres='["Christmas"]')
        conn.commit()
    assert R.secondary_root_for_context(_ctx("Someone", "Winter"), db) == str(second)


def test_own_library_profiles_keep_their_folder(config, db, folders, monkeypatch, tmp_path):
    from core.imports import paths
    own = str(tmp_path / "own")
    monkeypatch.setattr(paths, "import_owner_id", lambda context: 2)
    monkeypatch.setattr(paths, "library_root_for_profile", lambda pid, **kw: own if pid == 2 else None)
    assert paths.transfer_root_for_context(_ctx("Mariah Carey", "Merry Christmas")) == own


def test_a_broken_rule_files_in_the_main_folder(config, folders, monkeypatch):
    from core.imports.paths import transfer_root_for_context
    main, _ = folders

    def boom(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(R, "decide_album", boom)
    assert transfer_root_for_context(_ctx("Mariah Carey", "Merry Christmas")) == str(main)


# ── albums already owned ────────────────────────────────────────────────────

def _album_on_disk(conn, folder, artist, album, titles, **album_cols):
    os.makedirs(folder, exist_ok=True)
    ids = []
    for i, title in enumerate(titles, 1):
        path = os.path.join(folder, f"{i:02d} - {title}.flac")
        with open(path, "wb") as fh:
            fh.write(b"x")
        ids.append(seed.track(conn, artist, album, title, path=path,
                              album_cols=album_cols or None))
    with open(os.path.join(folder, "cover.jpg"), "wb") as fh:
        fh.write(b"jpg")
    return ids


def test_preview_then_move(config, db, folders, monkeypatch):
    main, second = folders
    scans = []
    monkeypatch.setattr(R, "request_media_scan", lambda reason: scans.append(reason) or True)
    xmas = main / "Mariah Carey" / "Merry Christmas"
    pop = main / "Mariah Carey" / "Daydream"
    with db._get_connection() as conn:
        _album_on_disk(conn, str(xmas), "Mariah Carey", "Merry Christmas", ["All I Want", "Silent Night"])
        _album_on_disk(conn, str(pop), "Mariah Carey", "Daydream", ["Fantasy"])
        conn.commit()

    preview = R.move_owned(apply=False, database=db)
    assert [(i["title"], i["action"]) for i in preview["items"]] == [("Merry Christmas", "move")]
    assert xmas.is_dir() and not scans  # nothing touched

    done = R.move_owned(apply=True, database=db,
                        album_ids=[i["album_id"] for i in preview["items"]])
    assert done["moved"] == 1 and done["failed"] == 0
    moved = second / "Mariah Carey" / "Merry Christmas"
    assert (moved / "cover.jpg").is_file() and not xmas.exists()
    assert pop.is_dir()  # the artist folder still holds daydream
    with db._get_connection() as conn:
        paths = [r[0] for r in conn.execute(
            "SELECT f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
            " JOIN lib2_albums al ON al.id = t.album_id WHERE al.title = 'Merry Christmas'")]
    assert paths and all(p.startswith(str(moved)) for p in paths)
    assert scans


def test_loose_files_in_an_artist_folder_are_not_moved(config, db, folders):
    main, _ = folders
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "Bing"), "Bing", "White Christmas", ["White Christmas"])
        _album_on_disk(conn, str(main / "Bing"), "Bing", "Swinging", ["Swing"])
        conn.commit()
    items = R.plan_move(db)["items"]
    assert [(i["title"], i["action"]) for i in items] == [("White Christmas", "shared folder")]
    # nothing the preview would move can be named
    with pytest.raises(R.NotPreviewed):
        R.move_owned(apply=True, database=db, album_ids=[items[0]["album_id"]])


def test_an_existing_destination_is_never_overwritten(config, db, folders):
    main, second = folders
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "A" / "Christmas"), "A", "Christmas", ["Carol"])
        conn.commit()
    (second / "A" / "Christmas").mkdir(parents=True)
    assert R.plan_move(db)["items"][0]["action"] == "exists"


def test_mostly_holiday_albums_count_when_owned(config, db, folders):
    main, _ = folders
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "B" / "Winter Record"), "B", "Winter Record",
                       ["Jingle Bells", "Silent Night", "Snowfall"])
        conn.commit()
    items = R.plan_move(db)["items"]
    assert [i["title"] for i in items] == ["Winter Record"]


def test_move_needs_the_rules_on(config, db):
    config.values["library.secondary_enabled"] = False
    assert R.move_owned(apply=True, database=db)["active"] is False


# ── ownership and visibility ────────────────────────────────────────────────

def test_ownership_sees_the_secondary_folder(config, db, folders):
    _, second = folders
    with db._get_connection() as conn:
        seed.track(conn, "Mariah Carey", "Merry Christmas", "All I Want",
                   path=str(second / "Mariah Carey" / "Merry Christmas" / "01.flac"))
        seed.track(conn, "Queen", "Jazz", "Mustapha", path="/elsewhere/q.flac")
        conn.commit()
        for kind, alias, table in (("track", "t", "lib2_tracks"), ("album", "t", "lib2_albums")):
            sql, params = on_server_sql(kind, alias, "navidrome")
            rows = conn.execute(f"SELECT {alias}.id FROM {table} {alias} WHERE {sql}", params).fetchall()
            assert len(rows) == 1, kind
    # off: back to the server's word only
    config.values["library.secondary_enabled"] = False
    sql, params = on_server_sql("track", "t", "navidrome")
    assert len(params) == 2


def test_the_server_not_seeing_the_folder_is_a_warning(config, db, folders, monkeypatch):
    _, second = folders
    notes = []
    monkeypatch.setattr("core.profile_notify.notify_profile",
                        lambda pid, msg, kind="info", link=None: notes.append((kind, msg)))
    R._last_check.clear()
    folder = second / "Mariah Carey" / "Merry Christmas"
    folder.mkdir(parents=True)
    (folder / "01.flac").write_bytes(b"x")
    with db._get_connection() as conn:
        track_id = seed.track(conn, "Mariah Carey", "Merry Christmas", "All I Want",
                              path=str(folder / "01.flac"))
        conn.commit()
    real = R.visibility_check
    result = real(db, server="navidrome")
    assert result["hidden"] and result["files_on_disk"] == 1
    monkeypatch.setattr(R, "visibility_check",
                        lambda database=None, server=None, current=None: result)
    R.after_scan(db)
    R.after_scan(db)
    assert len(notes) == 1 and notes[0][0] == "warning"  # once, not every scan
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET server_source = 'navidrome' WHERE id = ?", (track_id,))
        conn.commit()
    # the same check, with the stand-in config still on: the server sees it now
    seen = real(db, server="navidrome")
    assert seen["checked"] and seen["server_sees"] and not seen["hidden"]
    # and a file beside the folder, not in it, is not the folder's
    beside = str(second) + "-old"
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET path = ? WHERE track_id = ?",
                     (os.path.join(beside, "01.flac"), track_id))
        conn.commit()
    assert real(db, server="navidrome")["hidden"]


def test_an_empty_folder_or_standalone_is_not_a_warning(config, db):
    assert not R.visibility_check(db, server="navidrome")["hidden"]
    assert not R.visibility_check(db, server="soulsync")["checked"]


def test_the_folder_is_a_shared_library_root(config, folders):
    from core.library2.library_roots import SHARED, desired_roots, normalize_prefix
    main, second = folders
    roots = desired_roots(str(main), [], [R.secondary_root()])
    assert roots == {normalize_prefix(main): SHARED, normalize_prefix(second): SHARED}


def test_the_folder_joins_the_library_folders_once(config, folders):
    _, second = folders
    config.values["library.music_paths"] = ["/archive"]
    assert R.ensure_library_folder(config)
    assert not R.ensure_library_folder(config)
    assert config.values["library.music_paths"] == ["/archive", str(second)]


# ── more libraries after the secondary one (genre, keyword, unmatched) ──────

@pytest.fixture
def extras(config, folders, tmp_path):
    """the secondary (holiday) library, then classical, karaoke and
    underground, in that order"""
    made = {}
    for name in ("Classical", "Karaoke", "Underground"):
        made[name] = tmp_path / name
        made[name].mkdir()
    config.values[R.EXTRA_KEY] = [
        {"id": "classical", "enabled": True, "name": "Classical",
         "path": str(made["Classical"]), "genres": "classical"},
        {"id": "karaoke", "enabled": True, "name": "Karaoke",
         "path": str(made["Karaoke"]), "keywords": "karaoke|sing along"},
        {"id": "underground", "enabled": True, "name": "Underground",
         "path": str(made["Underground"]), "unmatched": True},
    ]
    return made


def _tagged(ctx):
    """an auto-import whose metadata lookup missed: it fell back to the tags"""
    ctx["source"] = "tags"
    return ctx


def _not_found(conn, album_id, service=None, status="not_found"):
    """enrichment asked about the album and heard this. no service: the
    primary source (spotify here) and MusicBrainz both said no"""
    from core.library2.provider_attempts import record_attempt
    for one in ([service] if service else ["spotify", "musicbrainz"]):
        record_attempt(conn, entity_type="album", entity_id=album_id, service=one, status=status)


def _album_id(conn, title):
    return conn.execute("SELECT id FROM lib2_albums WHERE title = ?", (title,)).fetchone()[0]


def _matched(ctx, album_id="1A2B3C"):
    ctx["album"]["id"] = album_id
    ctx["source"] = "spotify"
    return ctx


def test_extra_libraries_read_in_order(config, extras):
    libs = R.all_rules()
    assert [lib.id for lib in libs] == ["secondary", "classical", "karaoke", "underground"]
    assert all(lib.active for lib in libs)
    # a new library leaves holiday matching off unless asked
    assert not libs[1].match_holiday and libs[1].roll_up and not libs[0].roll_up


def test_extra_library_entries_are_checked(config, folders):
    config.values[R.EXTRA_KEY] = [{"name": "A", "enabled": True}, "junk",
                                  {"id": "x", "name": "B"}, {"id": "x", "name": "C"}]
    libs = R.extra_rules()
    assert [lib.id for lib in libs] == ["library-2", "x", "x-x"]
    assert libs[0].problem == "no folder set" and not libs[1].enabled
    config.values[R.EXTRA_KEY] = "not a list"
    assert R.extra_rules() == []


def test_a_folder_inside_an_earlier_library_is_refused(config, folders):
    main, second = folders
    config.values[R.EXTRA_KEY] = [
        {"id": "kids", "enabled": True, "path": str(second / "Kids"), "genres": "kids"},
        {"id": "deep", "enabled": True, "path": str(main / "Deep"), "genres": "jazz"},
    ]
    kids, deep = R.all_rules()[1:]
    assert not kids.active and "Holiday" in kids.problem
    assert not deep.active and "inside the main library" in deep.problem
    assert R.secondary_roots() == [str(second)]


def test_genres_roll_up_in_extra_libraries_only(config, extras):
    classical = R.library_by_id("classical")
    # baroque and opera sit under classical in the genre tree (#2373)
    assert R.album_matches(classical, artist="X", album="Y", album_genres=["Baroque"]) == (True, "genre")
    assert R.album_matches(classical, artist="X", album="Y", album_genres=["Opera"])[0]
    assert not R.album_matches(classical, artist="X", album="Y", album_genres=["Jazz"])[0]
    # the secondary library keeps its plain "genre contains"
    config.values["library.secondary_genres"] = "classical"
    assert not R.album_matches(R.rules(), artist="X", album="Y", album_genres=["Baroque"])[0]


def test_keywords_are_whole_words_in_title_artist_or_genre(config, extras):
    karaoke = R.library_by_id("karaoke")
    assert R.album_matches(karaoke, artist="X", album="Karaoke Hits Vol. 2") == (True, "keyword")
    assert R.album_matches(karaoke, artist="The Karaoke Channel", album="Hits")[0]
    assert R.album_matches(karaoke, artist="X", album="Y", album_genres=["Karaoke"])[0]
    assert R.album_matches(karaoke, artist="X", album="Disney Sing Along Songs")[0]
    assert not R.album_matches(karaoke, artist="X", album="Karaokee Nights")[0]


def test_unmatched_only_counts_when_asked(config, extras):
    under = R.library_by_id("underground")
    assert R.album_matches(under, artist="X", album="Y", unmatched=True) == (True, "unmatched")
    assert not R.album_matches(under, artist="X", album="Y", unmatched=False)[0]
    assert not R.album_matches(R.library_by_id("classical"), artist="X", album="Y", unmatched=True)[0]
    assert R.album_is_unmatched("Someone", None, "", '{}')
    assert R.album_is_unmatched("Unknown Artist", "spotify-id")
    assert not R.album_is_unmatched("Someone", None, "mbid")
    assert not R.album_is_unmatched("Someone", None, '{"deezer": "123"}')


def test_downloads_go_to_the_first_library_that_matches(config, db, folders, extras):
    from core.imports.paths import transfer_root_for_context
    main, second = folders
    route = transfer_root_for_context
    # holiday is asked first: a christmas karaoke album is holiday music
    assert route(_matched(_ctx("Someone", "Christmas Karaoke"))) == str(second)
    assert route(_matched(_ctx("Yo-Yo Ma", "Bach", ["Baroque"]))) == str(extras["Classical"])
    assert route(_matched(_ctx("Someone", "Karaoke Party"))) == str(extras["Karaoke"])
    # no metadata source matched it
    assert route(_tagged(_ctx("Basement Tapes", "Demo"))) == str(extras["Underground"])
    assert route(_matched(_ctx("Queen", "Jazz", ["rock"]))) == str(main)


def test_order_decides_between_two_matching_libraries(config, db, folders, extras):
    unknown_baroque = _tagged(_ctx("Nobody", "Suites", ["Baroque"]))
    assert R.secondary_root_for_context(unknown_baroque, db) == str(extras["Classical"])
    config.values[R.EXTRA_KEY] = list(reversed(config.values[R.EXTRA_KEY]))
    R.forget_decisions()
    assert R.secondary_root_for_context(unknown_baroque, db) == str(extras["Underground"])


def test_an_owned_album_stays_in_its_extra_library(config, db, folders, extras):
    main, _ = folders
    with db._get_connection() as conn:
        seed.track(conn, "Someone", "Pop Record", "Song",
                   path=str(extras["Karaoke"] / "Someone" / "Pop Record" / "01.flac"))
        seed.track(conn, "Nobody", "Demo", "Song",
                   path=str(main / "Nobody" / "Demo" / "01.flac"))
        conn.commit()
    assert R.secondary_root_for_context(_matched(_ctx("Someone", "Pop Record")), db) == str(extras["Karaoke"])
    # unmatched, but already in the main library: it is never split
    assert R.secondary_root_for_context(_ctx("Nobody", "Demo"), db) is None


def test_owned_albums_preview_per_library_first_match_wins(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "Bach" / "Suites"), "Bach", "Suites", ["Prelude"],
                       genres='["Baroque"]')
        _album_on_disk(conn, str(main / "Basement" / "Demo"), "Basement", "Demo", ["Take 1"])
        _album_on_disk(conn, str(main / "Queen" / "Jazz"), "Queen", "Jazz", ["Mustapha"],
                       spotify_id="sp1", genres='["rock"]')
        for title in ("Suites", "Demo"):
            _not_found(conn, _album_id(conn, title))
        conn.commit()
    # bach has no ids either, but classical is asked before underground
    assert [i["title"] for i in R.plan_move(db, "classical")["items"]] == ["Suites"]
    under = R.plan_move(db, "underground")
    assert [i["title"] for i in under["items"]] == ["Demo"]
    assert under["items"][0]["why"] == "unmatched"
    assert R.plan_move(db, "karaoke")["items"] == []
    assert R.plan_move(db, "nope") == {"active": False, "items": [], "problem": "no such library"}
    # nothing moved by a preview
    assert (main / "Basement" / "Demo").is_dir()
    done = R.move_owned(apply=True, database=db, library="underground",
                        album_ids=[i["album_id"] for i in under["items"]])
    assert done["moved"] == 1
    assert (extras["Underground"] / "Basement" / "Demo").is_dir()
    assert (main / "Bach" / "Suites").is_dir() and (main / "Queen" / "Jazz").is_dir()


def test_extra_folders_are_owned_roots_and_library_folders(config, db, folders, extras):
    from core.library2.library_roots import SHARED, desired_roots, normalize_prefix
    main, second = folders
    roots = R.secondary_roots()
    assert roots == [str(second), str(extras["Classical"]), str(extras["Karaoke"]),
                     str(extras["Underground"])]
    assert desired_roots(str(main), [], roots)[normalize_prefix(extras["Karaoke"])] == SHARED
    with db._get_connection() as conn:
        seed.track(conn, "Someone", "Karaoke Night", "Song",
                   path=str(extras["Karaoke"] / "Someone" / "Karaoke Night" / "01.flac"))
        conn.commit()
        sql, params = on_server_sql("album", "a", "navidrome")
        assert len(conn.execute(f"SELECT a.id FROM lib2_albums a WHERE {sql}", params).fetchall()) == 1
    config.values["library.music_paths"] = [str(second)]
    assert R.ensure_library_folder(config)
    assert not R.ensure_library_folder(config)
    assert config.values["library.music_paths"] == [str(second), str(extras["Classical"]),
                                                    str(extras["Karaoke"]), str(extras["Underground"])]


def test_every_library_is_checked_after_a_scan(config, db, folders, extras, monkeypatch):
    notes = []
    monkeypatch.setattr("core.profile_notify.notify_profile",
                        lambda pid, msg, kind="info", link=None: notes.append(msg))
    monkeypatch.setattr(R, "_last_checks", {})
    folder = extras["Karaoke"] / "A" / "B"
    folder.mkdir(parents=True)
    (folder / "01.flac").write_bytes(b"x")
    real = R.visibility_check
    monkeypatch.setattr(R, "visibility_check",
                        lambda database=None, server=None, current=None: real(database, "navidrome", current))
    R.after_scan(db)
    R.after_scan(db)
    checks = R.last_checks()
    assert checks["karaoke"]["hidden"] and not checks["classical"]["hidden"]
    assert len(notes) == 1 and "Karaoke" in notes[0]
    from core.help import health
    found = {f["id"]: f for f in health.check_secondary_library()}
    assert found["paths.secondary_library.karaoke"]["severity"] == "warning"


# ── round 2: what counts as unmatched ───────────────────────────────────────

def test_an_album_nothing_looked_for_is_not_unmatched(config, db, folders, extras):
    main, _ = folders
    with db._get_connection() as conn:
        # scanned off a media server, enrichment never ran
        _album_on_disk(conn, str(main / "Scanned" / "Fresh"), "Scanned", "Fresh", ["One"])
        # enrichment matched the tracks, not the album
        _album_on_disk(conn, str(main / "Tracks" / "Only"), "Tracks", "Only", ["Two"])
        conn.execute("UPDATE lib2_tracks SET spotify_id = 'trk1' WHERE title = 'Two'")
        _not_found(conn, _album_id(conn, "Only"))
        # one provider missed, another matched
        _album_on_disk(conn, str(main / "Half" / "Found"), "Half", "Found", ["Three"])
        _not_found(conn, _album_id(conn, "Found"))
        _not_found(conn, _album_id(conn, "Found"), service="deezer", status="matched")
        # only a small source said no: the primary and MusicBrainz never answered
        _album_on_disk(conn, str(main / "Small" / "Source"), "Small", "Source", ["Five"])
        _not_found(conn, _album_id(conn, "Source"), service="audiodb")
        _not_found(conn, _album_id(conn, "Source"), service="jiosaavn")
        # the primary said no, MusicBrainz still pending
        _album_on_disk(conn, str(main / "Pending" / "Mb"), "Pending", "Mb", ["Six"])
        _not_found(conn, _album_id(conn, "Mb"), service="spotify")
        # both said no, but another source failed to answer
        _album_on_disk(conn, str(main / "Error" / "Deezer"), "Error", "Deezer", ["Seven"])
        _not_found(conn, _album_id(conn, "Deezer"))
        _not_found(conn, _album_id(conn, "Deezer"), service="deezer", status="error")
        # asked and nothing anywhere
        _album_on_disk(conn, str(main / "Really" / "Obscure"), "Really", "Obscure", ["Four"])
        _not_found(conn, _album_id(conn, "Obscure"))
        conn.commit()
    titles = [i["title"] for i in R.plan_move(db, "underground")["items"]]
    assert titles == ["Obscure"]


def test_the_primary_source_and_musicbrainz_settle_unmatched(monkeypatch):
    nos = {"spotify": "not_found", "musicbrainz": "not_found"}
    assert R.ledger_says_unmatched(nos, {"spotify", "musicbrainz"})
    assert not R.ledger_says_unmatched({"audiodb": "not_found"}, {"spotify", "musicbrainz"})
    assert not R.ledger_says_unmatched({**nos, "tidal": "error"}, {"spotify", "musicbrainz"})
    assert not R.ledger_says_unmatched({**nos, "tidal": "matched"}, {"spotify", "musicbrainz"})
    # the primary is whatever is configured, here deezer
    monkeypatch.setattr("core.metadata.registry.get_configured_primary_source", lambda: "deezer")
    must = R._sources_that_must_say_no()
    assert must == {"deezer", "musicbrainz"}
    assert not R.ledger_says_unmatched(nos, must)
    assert R.ledger_says_unmatched({"deezer": "not_found", "musicbrainz": "not_found"}, must)


def test_a_download_with_no_metadata_context_is_not_unmatched(config, db, folders, extras):
    main, _ = folders
    # a plain download carrying no ids: nothing looked yet
    assert R.secondary_root_for_context(_ctx("Basement", "Tape"), db) is None
    # an auto-import whose lookup missed and fell back to the tags
    assert R.secondary_root_for_context(_tagged(_ctx("Basement", "Tape 2")), db) == str(extras["Underground"])
    # the file nobody could identify
    assert R.secondary_root_for_context(_ctx("Unknown Artist", "Unknown"), db) == str(extras["Underground"])


def test_a_move_takes_only_what_the_preview_showed(config, db, folders, extras):
    main, _ = folders
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "Basement" / "Demo"), "Basement", "Demo", ["Take 1"])
        _not_found(conn, _album_id(conn, "Demo"))
        _album_on_disk(conn, str(main / "Basement" / "Demo 2"), "Basement", "Demo 2", ["Take 2"])
        _not_found(conn, _album_id(conn, "Demo 2"))
        conn.commit()
    preview = R.plan_move(db, "underground")
    shown = [i["album_id"] for i in preview["items"]]
    assert len(shown) == 2
    with pytest.raises(R.NotPreviewed):
        R.move_owned(apply=True, database=db, library="underground")  # names nothing
    # the rules change after the preview: what it showed is not what moves now
    config.values[R.EXTRA_KEY][2]["unmatched"] = False
    config.values[R.EXTRA_KEY][2]["keywords"] = "nothing"
    with pytest.raises(R.NotPreviewed):
        R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert (main / "Basement" / "Demo").is_dir()


def test_a_move_runs_in_the_background_with_progress(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_job", {})
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "Basement" / "Demo"), "Basement", "Demo", ["Take 1"])
        _not_found(conn, _album_id(conn, "Demo"))
        conn.commit()
    shown = [i["album_id"] for i in R.plan_move(db, "underground")["items"]]
    job = R.start_move_job(shown, library="underground", database=db, run_inline=True)
    assert job["state"] == "done" and job["done"] == job["total"] == 1
    assert job["result"]["moved"] == 1
    R._job["state"] = "running"
    with pytest.raises(RuntimeError):
        R.start_move_job(shown, library="underground", database=db)


# ── round 2: an album the library has keeps its library ─────────────────────

def test_a_renamed_album_is_found_by_its_provider_id(config, db, folders, extras):
    with db._get_connection() as conn:
        seed.track(conn, "The Beatles", "Abbey Road", "Something",
                   path=str(extras["Karaoke"] / "The Beatles" / "Abbey Road" / "01.flac"),
                   album_cols={"spotify_id": "0ETFjACtuP2ADo6LFhL6HN"})
        seed.track(conn, "澤野弘之", "Attack on Titan OST", "Vogel im Käfig",
                   path=str(extras["Karaoke"] / "Sawano" / "AoT" / "01.flac"),
                   album_cols={"spotify_id": "4pTNJ2Rh0LGhJQhDXXVbfl"})
        conn.commit()
    renamed = _matched(_ctx("The Beatles", "Abbey Road (Remastered 2019)"),
                       album_id="0ETFjACtuP2ADo6LFhL6HN")
    assert R.secondary_root_for_context(renamed, db) == str(extras["Karaoke"])
    other_script = _matched(_ctx("Hiroyuki Sawano", "Attack on Titan (Original Soundtrack)"),
                            album_id="4pTNJ2Rh0LGhJQhDXXVbfl")
    assert R.secondary_root_for_context(other_script, db) == str(extras["Karaoke"])


def test_a_file_the_library_has_keeps_its_folder(config, db, folders, extras):
    from core.imports.paths import transfer_root_for_context
    main, _ = folders
    # reorganize of a karaoke album filed in the main folder: it stays there,
    # whatever the rules say about it now
    ctx = _matched(_ctx("Someone", "Karaoke Party"))
    ctx["_library_current_path"] = str(main / "Someone" / "Karaoke Party" / "01.flac")
    assert transfer_root_for_context(ctx) == str(main)
    # and one filed in a library stays in that library
    ctx["_library_current_path"] = str(extras["Classical"] / "Someone" / "x.flac")
    assert transfer_root_for_context(ctx) == str(extras["Classical"])
    # by its library album id: the album's files decide
    with db._get_connection() as conn:
        seed.track(conn, "Bach", "Suites", "Prelude",
                   path=str(extras["Classical"] / "Bach" / "Suites" / "01.flac"))
        album_id = _album_id(conn, "Suites")
        conn.commit()
    other = _matched(_ctx("J.S. Bach", "Cello Suites BWV 1007"), album_id="zzz")
    other["_library_album_id"] = album_id
    assert R.secondary_root_for_context(other, db) == str(extras["Classical"])


def _reorganize_roots(db, main, album_title):
    """where a real reorganize plan files each track of the album: the
    planner builds the context, the real routing picks the folder"""
    from core.imports.paths import transfer_root_for_context
    from core.library2 import reorganize_plan

    def build(context, artist, album_info, file_ext, create_dirs=True):
        return os.path.join(transfer_root_for_context(context), "x" + file_ext), True

    with db._get_connection() as conn:
        plan = reorganize_plan.plan_album_reorganize(
            conn, _album_id(conn, album_title), build_final_path_fn=build,
            transfer_dir=str(main), resolve_file_path_fn=lambda p: p)
    assert plan["status"] == "planned", plan
    return {os.path.dirname(t["new_path_abs"]) for t in plan["tracks"]}


def test_reorganize_keeps_each_album_in_its_library(config, db, folders, extras):
    main, _ = folders
    with db._get_connection() as conn:
        # a karaoke album filed in the main folder before the rule existed
        seed.track(conn, "Someone", "Karaoke Party", "Song",
                   path=str(main / "Someone" / "Karaoke Party" / "01.flac"))
        seed.track(conn, "Bach", "Suites", "Prelude",
                   path=str(extras["Classical"] / "Bach" / "Suites" / "01.flac"))
        conn.commit()
    assert _reorganize_roots(db, main, "Karaoke Party") == {str(main)}
    assert _reorganize_roots(db, main, "Suites") == {str(extras["Classical"])}
    # turned off, the library still holds its files: reorganize never moves
    # them out to the main folder
    config.values[R.EXTRA_KEY][0]["enabled"] = False
    R.forget_decisions()
    assert _reorganize_roots(db, main, "Suites") == {str(extras["Classical"])}
    # nor with every library off
    for lib in config.values[R.EXTRA_KEY]:
        lib["enabled"] = False
    config.values["library.secondary_enabled"] = False
    R.forget_decisions()
    assert _reorganize_roots(db, main, "Suites") == {str(extras["Classical"])}


# ── round 2: genres, moves across drives, the folders a library keeps clear of

def test_extra_library_genres_never_match_a_piece_of_a_name(config, extras):
    classical = R.library_by_id("classical")
    assert not R.album_matches(classical, artist="X", album="Y",
                               album_genres=["Neoclassical Metal"])[0]
    assert R.album_matches(classical, artist="X", album="Y", album_genres=["Classical"])[0]
    rap = R.Rules(id="rap", genres=["rap"], roll_up=True, match_holiday=False)
    assert not R.album_matches(rap, artist="X", album="Y", album_genres=["Trap"])[0]
    # the secondary library's "genre contains" is unchanged
    config.values["library.secondary_genres"] = "classical"
    assert R.album_matches(R.rules(), artist="X", album="Y",
                           album_genres=["Neoclassical Metal"])[0]


def test_prefix_range_is_the_folder_only():
    low, high = R.prefix_range(os.path.join("m", "a"))
    inside, beside = os.path.join("m", "a", "x.flac"), os.path.join("m", "ab", "x.flac")
    assert low <= inside < high
    assert not (low <= beside < high)


def _owned_demo(db, main):
    with db._get_connection() as conn:
        _album_on_disk(conn, str(main / "Basement" / "Demo"), "Basement", "Demo", ["Take 1"])
        _not_found(conn, _album_id(conn, "Demo"))
        conn.commit()
    return [i["album_id"] for i in R.plan_move(db, "underground")["items"]]


def test_a_move_across_drives_copies_checks_then_deletes(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["moved"] == 1
    moved = extras["Underground"] / "Basement" / "Demo"
    assert (moved / "cover.jpg").is_file() and not (main / "Basement" / "Demo").exists()


def test_a_failed_move_across_drives_leaves_the_source(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)

    def broken(*args, **kwargs):
        raise RuntimeError("database locked")
    monkeypatch.setattr(R, "_repoint", broken)
    shown = _owned_demo(db, main)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["failed"] == 1 and done["moved"] == 0
    assert (main / "Basement" / "Demo" / "cover.jpg").is_file()
    assert not (extras["Underground"] / "Basement" / "Demo").exists()
    assert not list(extras["Underground"].rglob("*soulsync-moving*"))
    assert _journal_rows(db) == []


def _journal_rows(db):
    with db._get_connection() as conn:
        conn.execute(R._MOVES_DDL)
        return [tuple(r) for r in conn.execute(
            "SELECT album_id, stage FROM lib2_library_moves").fetchall()]


def _paths(db, title):
    with db._get_connection() as conn:
        return [r[0] for r in conn.execute(
            "SELECT f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
            " WHERE t.title = ?", (title,)).fetchall()]


def test_a_failed_move_never_removes_a_folder_it_did_not_make(config, db, folders, extras,
                                                              monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    # a download of the album made the destination while the move ran
    dst = extras["Underground"] / "Basement" / "Demo"
    real_copy = R._copy_file

    def copy_and_download(a, b):
        if not dst.exists():
            dst.mkdir(parents=True)
            (dst / "02 - New.flac").write_bytes(b"new")
        real_copy(a, b)
    monkeypatch.setattr(R, "_copy_file", copy_and_download)

    def broken(*args, **kwargs):
        raise RuntimeError("database locked")
    monkeypatch.setattr(R, "_repoint", broken)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["failed"] == 1
    # the download's file and folder stay; only this run's copies went
    assert sorted(p.name for p in dst.iterdir()) == ["02 - New.flac"]
    assert (main / "Basement" / "Demo" / "01 - Take 1.flac").is_file()


def test_a_share_that_refuses_file_times_still_moves(config, db, folders, extras, monkeypatch):
    import shutil
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)

    def refused(*args, **kwargs):
        raise PermissionError("operation not permitted")
    monkeypatch.setattr(shutil, "copystat", refused)
    shown = _owned_demo(db, main)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["moved"] == 1, done


def test_a_download_during_a_move_goes_to_the_new_library(config, db, folders, extras,
                                                         monkeypatch):
    from core.imports.paths import transfer_root_for_context
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    src = main / "Basement" / "Demo"
    routed = []
    real_copy = R._copy_file

    def copy_while_downloading(a, b):
        if not routed:
            # the album's next track is filed while the move runs
            routed.append(transfer_root_for_context(_ctx("Basement", "Demo")))
            # and one an earlier download already decided lands in the old folder
            (src / "03 - Late.flac").write_bytes(b"late")
        real_copy(a, b)
    monkeypatch.setattr(R, "_copy_file", copy_while_downloading)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert routed == [str(extras["Underground"])]
    assert done["moved"] == 1 and done["left"] == 1
    # the late file was never compared, so it is never deleted: it stays and is said
    assert (src / "03 - Late.flac").is_file()
    assert done["items"][0]["left"] == [str(src / "03 - Late.flac")]
    # what was copied and checked moved, catalogue and all
    moved = extras["Underground"] / "Basement" / "Demo"
    assert (moved / "01 - Take 1.flac").is_file() and not (src / "01 - Take 1.flac").exists()
    assert _paths(db, "Take 1") == [str(moved / "01 - Take 1.flac")]
    # and after the move the album is not moving any more
    assert R.moving_root(_ctx("Basement", "Demo"), db) is None


def test_a_file_changed_during_the_copy_is_kept(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    src = main / "Basement" / "Demo"
    real_copy = R._copy_file

    def copy_then_retag(a, b):
        real_copy(a, b)
        if a.endswith("cover.jpg"):
            (src / "cover.jpg").write_bytes(b"a new, bigger cover")
    monkeypatch.setattr(R, "_copy_file", copy_then_retag)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["moved"] == 1
    assert (src / "cover.jpg").read_bytes() == b"a new, bigger cover"


def test_a_move_copies_into_a_hidden_folder_and_keeps_a_journal(config, db, folders, extras,
                                                                monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    seen = []
    real_copy = R._copy_file

    def copy_and_look(a, b):
        seen.append((b, _journal_rows(db)))
        real_copy(a, b)
    monkeypatch.setattr(R, "_copy_file", copy_and_look)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["moved"] == 1
    tmp = R._beside(str(extras["Underground"] / "Basement" / "Demo"), R.MOVING_SUFFIX)
    assert os.path.basename(tmp) == ".Demo.soulsync-moving"
    # every file is copied into the hidden folder, with the move written down first
    assert seen and all(b.startswith(tmp + os.sep) for b, _rows in seen)
    assert all(rows == [(shown[0], "copying")] for _b, rows in seen)
    # and when it is over the journal is empty and the hidden folder gone
    assert _journal_rows(db) == [] and not os.path.exists(tmp)


def _cut_short(db, album_id, src, dst, stage, mode="copy", files=None):
    R._journal(db, album_id, src=str(src), dst=str(dst),
               tmp=str(R._beside(str(dst), R.MOVING_SUFFIX)) if mode == "copy" else "",
               mode=mode, stage=stage, files=files)


def test_a_restart_mid_copy_removes_the_copy(config, db, folders, extras):
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    tmp = Path(R._beside(str(dst), R.MOVING_SUFFIX))
    tmp.mkdir(parents=True)
    (tmp / "01 - Take 1.flac").write_bytes(b"x")
    _cut_short(db, album_id, src, dst, "copying", files=R._tree_files(str(src)))
    assert R.recover_moves(db)[0]["outcome"] == "unfinished copy removed"
    assert not tmp.exists() and not dst.exists()
    assert (src / "01 - Take 1.flac").is_file()
    assert _paths(db, "Take 1") == [str(src / "01 - Take 1.flac")]
    assert _journal_rows(db) == []


def test_a_restart_after_the_copy_finishes_the_move(config, db, folders, extras):
    import shutil
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    files = R._tree_files(str(src))
    shutil.copytree(src, dst)
    _cut_short(db, album_id, src, dst, "placing", files=files)
    assert R.recover_moves(db)[0]["outcome"] == "finished"
    assert _paths(db, "Take 1") == [str(dst / "01 - Take 1.flac")]
    assert not src.exists() and (dst / "cover.jpg").is_file()
    assert not list(main.rglob("*soulsync-old*"))
    assert _journal_rows(db) == []


def test_a_restart_after_a_rename_points_at_the_new_folder(config, db, folders, extras):
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    dst.parent.mkdir(parents=True)
    os.rename(src, dst)
    _cut_short(db, album_id, src, dst, "renaming", mode="rename")
    R.recover_moves(db)
    assert _paths(db, "Take 1") == [str(dst / "01 - Take 1.flac")]
    assert _journal_rows(db) == []


def test_the_scanners_skip_a_move_in_progress():
    from core.library.folder_watch_paths import ignored_dir_name
    for name in (".Demo.soulsync-moving", "Demo.soulsync-moving", ".Demo.soulsync-old",
                 "Demo.SoulSync-Old"):
        assert ignored_dir_name(name), name
    assert not ignored_dir_name("Demo")


def test_maintenance_jobs_skip_a_move_in_progress(tmp_path):
    from core.repair_jobs.base import is_internal_transfer_dir, skip_deleted_quarantine
    root = str(tmp_path)
    for inside in (os.path.join(root, "Artist", ".Demo.soulsync-old"),
                   os.path.join(root, "Artist", ".Demo.soulsync-old", "CD1"),
                   os.path.join(root, "Artist", "Demo.soulsync-moving", "01.flac")):
        assert is_internal_transfer_dir(inside, root), inside
    assert not is_internal_transfer_dir(os.path.join(root, "Artist", "Demo"), root)
    # the duplicate cleaner prunes them from its walk
    dirs = [".Demo.soulsync-old", "Demo"]
    skip_deleted_quarantine(os.path.join(root, "Artist"), dirs, root)
    assert dirs == ["Demo"]


def _two_demos(db, main):
    with db._get_connection() as conn:
        for title in ("Demo", "Demo 2"):
            _album_on_disk(conn, str(main / "Basement" / title), "Basement", title, [f"{title} take"])
            _not_found(conn, _album_id(conn, title))
        conn.commit()
    return [i["album_id"] for i in R.plan_move(db, "underground")["items"]]


def test_a_moved_album_routes_to_its_new_library_at_once(config, db, folders, extras,
                                                         monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _two_demos(db, main)
    # a missing track of the first album was filed before the move: the
    # decision (already in the main library) is cached
    assert R.secondary_root_for_context(_ctx("Basement", "Demo"), db) is None
    routed = []
    real_copy = R._copy_file

    def copy(a, b):
        if "Demo 2" in a and not routed:
            # the first album has moved; the job is still on the second
            routed.append(R.secondary_root_for_context(_ctx("Basement", "Demo"), db))
        real_copy(a, b)
    monkeypatch.setattr(R, "_copy_file", copy)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["moved"] == 2
    assert routed == [str(extras["Underground"])]


def test_an_old_file_still_open_is_retried(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    real_remove = os.remove

    def busy(path):
        if R.OLD_SUFFIX in str(path) and str(path).endswith(".flac"):
            raise PermissionError("the file is open in another program")
        real_remove(path)
    monkeypatch.setattr(os, "remove", busy)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    tomb = R._beside(str(main / "Basement" / "Demo"), R.OLD_SUFFIX)
    # moved and pointed at, never said finished while the old copy is there
    assert done["moved"] == 1 and done["pending"] == 1 and done["left"] == 0
    assert done["items"][0]["pending"] == [os.path.join(tomb, "01 - Take 1.flac")]
    assert _journal_rows(db) == [(shown[0], "deleting")]
    assert os.path.isfile(os.path.join(tomb, "01 - Take 1.flac"))
    # the next start, still open: still waiting, never dropped
    assert "still in use" in R.recover_moves(db)[0]["outcome"]
    assert _journal_rows(db) == [(shown[0], "deleting")]
    # the program lets go: the next start (or scan) clears it
    monkeypatch.setattr(os, "remove", real_remove)
    assert R.recover_moves(db)[0]["outcome"] == "finished"
    assert not os.path.exists(tomb) and _journal_rows(db) == []
    moved = extras["Underground"] / "Basement" / "Demo"
    assert _paths(db, "Take 1") == [str(moved / "01 - Take 1.flac")]


def test_an_old_folder_windows_will_not_rename_is_retried(config, db, folders, extras,
                                                          monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    src = main / "Basement" / "Demo"
    real_rename = os.rename

    def locked(a, b):
        if str(b).endswith(R.OLD_SUFFIX):
            raise PermissionError("[WinError 32] the folder is in use")
        real_rename(a, b)
    monkeypatch.setattr(os, "rename", locked)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["moved"] == 1 and done["left"] == 0 and done["pending"] == 2
    assert (src / "01 - Take 1.flac").is_file()
    assert _journal_rows(db) == [(shown[0], "deleting")]
    # a scan later, the folder is free
    monkeypatch.setattr(os, "rename", real_rename)
    R.after_scan(db)
    assert not src.exists() and _journal_rows(db) == []
    assert (extras["Underground"] / "Basement" / "Demo" / "cover.jpg").is_file()


def test_recovery_never_touches_a_move_in_flight(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    tmp = R._beside(str(extras["Underground"] / "Basement" / "Demo"), R.MOVING_SUFFIX)
    seen = []
    real_copy = R._copy_file

    def copy_while_a_scan_recovers(a, b):
        real_copy(a, b)
        if not seen:
            # a media server scan (or a job starting) runs recovery now,
            # with no job marked running: the live copy is not its business
            seen.append(R.recover_moves(db))
            seen.append(os.path.isdir(tmp))
    monkeypatch.setattr(R, "_copy_file", copy_while_a_scan_recovers)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert seen == [[], True]
    assert done["moved"] == 1 and _journal_rows(db) == []
    # and once the album is done, recovery runs again
    assert R._moves_lock.acquire(blocking=False)
    R._moves_lock.release()


def _rename_blocked(monkeypatch):
    real_rename = os.rename

    def locked(a, b):
        if str(b).endswith(R.OLD_SUFFIX):
            raise PermissionError("[WinError 32] the folder is in use")
        real_rename(a, b)
    monkeypatch.setattr(os, "rename", locked)
    return real_rename


def test_a_retry_never_deletes_a_file_the_library_took_back(config, db, folders, extras,
                                                            monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    src = main / "Basement" / "Demo"
    real_rename = _rename_blocked(monkeypatch)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["pending"] == 2
    # while the old folder could not go, a media server scan took its track back in
    with db._get_connection() as conn:
        seed.track(conn, "Basement", "Demo", "Take 1", path=str(src / "01 - Take 1.flac"))
        conn.commit()
    monkeypatch.setattr(os, "rename", real_rename)
    R.recover_moves(db)
    # the file a row names stays where the row says; the rest went
    assert (src / "01 - Take 1.flac").is_file()
    assert not (src / "cover.jpg").exists()
    assert _journal_rows(db) == []
    # the row the move pointed at the copy still points at the copy
    moved = extras["Underground"] / "Basement" / "Demo" / "01 - Take 1.flac"
    assert str(moved) in _paths(db, "Take 1") and str(src / "01 - Take 1.flac") in _paths(db, "Take 1")


def test_a_retag_of_the_copy_never_strands_the_old_files(config, db, folders, extras,
                                                         monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    src = main / "Basement" / "Demo"
    real_rename = _rename_blocked(monkeypatch)
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["pending"] == 2
    # the new copy is retagged before the retry: its size changes
    moved = extras["Underground"] / "Basement" / "Demo"
    (moved / "01 - Take 1.flac").write_bytes(b"x with a longer tag block")
    monkeypatch.setattr(os, "rename", real_rename)
    R.recover_moves(db)
    # the old copy still goes: the retry deletes what the catalogue was pointed at
    assert not src.exists() and _journal_rows(db) == []
    assert (moved / "01 - Take 1.flac").read_bytes() == b"x with a longer tag block"


def test_the_journal_keeps_what_the_catalogue_was_pointed_at(config, db, folders, extras,
                                                             monkeypatch):
    import json
    import shutil
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    files = R._tree_files(str(src))
    shutil.copytree(src, dst)
    os.remove(dst / "cover.jpg")  # one copied file is gone from the copy by now
    _cut_short(db, album_id, src, dst, "placing", files=files)
    _rename_blocked(monkeypatch)
    R._finish_copy(db, album_id, str(src), str(dst), files, str(extras["Underground"]))
    with db._get_connection() as conn:
        saved = json.loads(conn.execute("SELECT files FROM lib2_library_moves").fetchone()[0])
    # the retry deletes exactly what was pointed at: never the cover it has no copy of
    assert sorted(saved) == ["01 - Take 1.flac"]


def _remove_blocked(monkeypatch, name):
    real_remove = os.remove

    def busy(path):
        if R.OLD_SUFFIX in str(path) and str(path).endswith(name):
            raise PermissionError("the file is open in another program")
        real_remove(path)
    monkeypatch.setattr(os, "remove", busy)
    return real_remove


def test_a_crash_then_a_locked_database_never_loses_a_track(config, db, folders, extras,
                                                            monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    moved = extras["Underground"] / "Basement" / "Demo"
    # first pass: the cover's old copy is deleted, the track's is still open
    real_remove = _remove_blocked(monkeypatch, ".flac")
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["pending"] == 1
    assert _journal_rows(db) == [(shown[0], "deleting")]
    # a retry crashes part way (the server stops before it writes "deleting")
    real_journal = R._journal

    def crash_at_deleting(database, album_id, **fields):
        if fields.get("stage") == "deleting":
            raise RuntimeError("the server stopped")
        real_journal(database, album_id, **fields)
    monkeypatch.setattr(R, "_journal", crash_at_deleting)
    R.recover_moves(db)
    # the stage never goes back: the catalogue already points at the copy
    assert _journal_rows(db) == [(shown[0], "deleting")]
    # the next start finds the database locked: a repoint would fail now
    monkeypatch.setattr(R, "_journal", real_journal)
    monkeypatch.setattr(os, "remove", real_remove)

    def locked(*args, **kwargs):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(R, "_repoint", locked)
    R.recover_moves(db)
    # every track and the cover are still there, once, in the new folder
    assert (moved / "01 - Take 1.flac").is_file() and (moved / "cover.jpg").is_file()
    assert _journal_rows(db) == []


def test_a_failed_repoint_never_removes_the_only_copy(config, db, folders, extras, monkeypatch):
    import shutil
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    files = R._tree_files(str(src))
    shutil.copytree(src, dst)
    _cut_short(db, album_id, src, dst, "repointing", files=files)
    os.remove(src / "cover.jpg")  # its source is gone: the copy is the only one

    def locked(*args, **kwargs):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(R, "_repoint", locked)
    with pytest.raises(RuntimeError):
        R._finish_copy(db, album_id, str(src), str(dst), files, str(extras["Underground"]),
                       placed=files)
    assert (dst / "cover.jpg").is_file()
    # the track's source is there as it was: its copy goes, as before
    assert not (dst / "01 - Take 1.flac").exists() and (src / "01 - Take 1.flac").is_file()
    # and the next start tries the repoint again, for the stranded copy only
    assert _journal_rows(db) == [(album_id, "repointing")]
    with db._get_connection() as conn:
        saved = conn.execute("SELECT files FROM lib2_library_moves").fetchone()[0]
    assert list(json.loads(saved)) == ["cover.jpg"]


def test_a_failed_repoint_with_a_changed_source_keeps_every_source(config, db, folders,
                                                                  extras, monkeypatch):
    import shutil
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    files = R._tree_files(str(src))
    shutil.copytree(src, dst)
    _cut_short(db, album_id, src, dst, "repointing", files=files)
    (src / "01 - Take 1.flac").write_bytes(b"retagged since the copy")
    real_repoint = R._repoint

    def locked(*args, **kwargs):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(R, "_repoint", locked)
    with pytest.raises(RuntimeError):
        R._finish_copy(db, album_id, str(src), str(dst), files, str(extras["Underground"]),
                       placed=files)
    copies_left, rows = dst.exists(), _journal_rows(db)
    # the next start loses nothing
    monkeypatch.setattr(R, "_repoint", real_repoint)
    R.recover_moves(db)
    assert (src / "cover.jpg").is_file() and (src / "01 - Take 1.flac").is_file()
    # every source was still there, so no copy was the only one
    assert not copies_left and rows == []


def test_a_stale_journal_never_deletes_a_source_whose_copy_is_gone(config, db, folders,
                                                                    extras):
    import shutil
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    files = R._tree_files(str(src))
    shutil.copytree(src, dst)
    os.remove(dst / "cover.jpg")  # the copy went (a failed repoint, or by hand)
    for stage in ("repointing", "deleting"):
        _cut_short(db, album_id, src, dst, stage, files=files)
        R.recover_moves(db)
        assert (src / "cover.jpg").is_file()
    # the track's copy is there, so its old copy goes as before
    assert (dst / "01 - Take 1.flac").is_file() and not (src / "01 - Take 1.flac").exists()


def test_the_delete_step_checks_every_copy_itself(folders, extras, tmp_path):
    import shutil
    main, _ = folders
    src = tmp_path / "old"
    dst = tmp_path / "new"
    src.mkdir()
    (src / "cover.jpg").write_bytes(b"art")
    (src / "a.flac").write_bytes(b"audio")
    placed = R._tree_files(str(src))
    shutil.copytree(src, dst)
    os.remove(dst / "cover.jpg")
    (dst / "a.flac").write_bytes(b"cut")  # wrong size: not a copy
    left, pending = R._delete_compared(str(src), placed, str(dst))
    assert pending == []
    assert (src / "cover.jpg").is_file() and (src / "a.flac").is_file()
    # a copy the catalogue names may be retagged (another size) and still counts
    left, pending = R._delete_compared(str(src), placed, str(dst),
                                       tracked=[str(dst / "a.flac")])
    assert not (src / "a.flac").exists() and (src / "cover.jpg").is_file()


def test_a_kept_file_goes_back_while_others_wait(config, db, folders, extras, monkeypatch):
    main, _ = folders
    monkeypatch.setattr(R, "request_media_scan", lambda reason: True)
    monkeypatch.setattr(R, "_same_drive", lambda src, dst: False)
    shown = _owned_demo(db, main)
    src = main / "Basement" / "Demo"
    tomb = R._beside(str(src), R.OLD_SUFFIX)
    # the library names the old track again; the old cover is still open
    monkeypatch.setattr(R, "_active_paths",
                        lambda database, paths: {str(src / "01 - Take 1.flac")})
    _remove_blocked(monkeypatch, "cover.jpg")
    done = R.move_owned(apply=True, database=db, library="underground", album_ids=shown)
    assert done["pending"] == 1
    # the kept track is where its row says, not in the hidden old folder
    assert (src / "01 - Take 1.flac").is_file()
    assert sorted(os.listdir(tomb)) == ["cover.jpg"]
    assert done["items"][0]["left"] == [str(src / "01 - Take 1.flac")]


def test_recovery_waits_for_a_running_move(config, db, folders, extras, monkeypatch):
    main, _ = folders
    album_id = _owned_demo(db, main)[0]
    src = main / "Basement" / "Demo"
    dst = extras["Underground"] / "Basement" / "Demo"
    tmp = Path(R._beside(str(dst), R.MOVING_SUFFIX))
    tmp.mkdir(parents=True)
    _cut_short(db, album_id, src, dst, "copying", files=R._tree_files(str(src)))
    monkeypatch.setattr(R, "_job", {"state": "running"})
    assert R.recover_moves(db) == [] and tmp.exists()


def test_a_library_keeps_clear_of_other_folders(config, folders, tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    own = tmp_path / "kim"
    config.values["soulseek.download_path"] = str(downloads)
    monkeypatch.setattr(R, "_own_library_roots", lambda: [str(own)])
    config.values[R.EXTRA_KEY] = [
        {"id": "a", "enabled": True, "path": str(downloads / "classical"), "genres": "classical"},
        {"id": "b", "enabled": True, "path": str(own), "genres": "jazz"},
        {"id": "c", "enabled": True, "path": str(tmp_path / "fine"), "genres": "jazz"},
    ]
    R.forget_decisions()
    a, b, c = R.all_rules()[1:]
    assert "download folder" in a.problem and "own library" in b.problem and c.active


def test_no_clash_with_a_library_that_is_off(config, folders, tmp_path):
    _, second = folders
    config.values["library.secondary_enabled"] = False
    config.values[R.EXTRA_KEY] = [
        {"id": "kids", "enabled": True, "path": str(second / "Kids"), "genres": "kids"}]
    assert R.all_rules()[1].active
    # nor with one that is on but cannot work
    config.values["library.secondary_enabled"] = True
    config.values["library.secondary_match_holiday"] = False
    assert R.all_rules()[1].active


@pytest.mark.parametrize("value,error", [
    ("x", "must be a list"),
    ([{}] * (R.MAX_EXTRA + 1), "At most"),
    (["x"], "must be an object"),
    ([{"enabled": "yes"}], "true or false"),
    ([{"path": 5}], "must be text"),
    ([{"id": "a"}, {"id": "A"}], "used twice"),
    ([{"id": "secondary"}], "used twice"),
])
def test_a_bad_list_is_refused_on_save(value, error):
    assert error in R.validate_extra_libraries(value)


def test_a_good_list_saves():
    assert R.validate_extra_libraries([{"id": "a", "enabled": True, "path": "/x",
                                        "genres": "classical", "unmatched": False}]) == ""


def test_other_libraries_folders_are_for_admins(config, extras, monkeypatch):
    from flask import Flask

    from api import secondary_library as api
    app = Flask(__name__)
    view = api.secondary_library_status.__wrapped__
    for admin, shows in ((True, True), (False, False)):
        monkeypatch.setattr(api, "_is_admin", lambda admin=admin: admin)
        with app.test_request_context():
            data = view().get_json()
        paths = {lib["id"]: lib.get("path") for lib in data["libraries"]}
        assert paths["secondary"]  # the secondary card's folder, as before
        assert bool(paths["classical"]) is shows
