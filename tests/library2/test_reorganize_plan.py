"""Reorganize plans a PATH. It does not ask a provider what the album is called.

Until now the destination came from a live provider tracklist
(`get_album_tracks_for_source`), with the library's own values pulled back in
one special case at a time — `_keep_user_casing` for the album name, again for
the track title, `_keep_user_year` for the year. Three patches, each added
after a bug report, each saying the same thing: when the catalogue and the
provider disagree, the catalogue was right.

So the catalogue is the source, and the provider is not consulted at all. What
that buys:

* albums with no stored source id become reorganizable instead of being
  refused outright (`status: 'no_source_id'`),
* the plan is offline — no 4.4s preview, no `Invalid base62 id` 400s from
  candidate ids that were never Spotify's,
* the filename matches what the Library page displays, including a title
  someone corrected by hand, because both read through the same override
  projection.

What it costs is stated plainly: a manual match no longer changes the path on
its own. Re-tag moves the provider's values into the catalogue; reorganize
applies the template to what the catalogue says. Two steps, each visible.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

import pytest

from core.library2 import reorganize_plan


def _seed(conn, *, album_title="Views", year=2016, tracks=(("One Dance", 1, 1),),
          source_id=None, album_type="album", secondary_types=None):
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name) VALUES('Drake')")
    artist_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_albums(primary_artist_id, title, year, album_type, secondary_types, spotify_id)"
        " VALUES(?,?,?,?,?,?)", (artist_id, album_title, year, album_type,
                                  json.dumps(secondary_types or []), source_id))
    album_id = cur.lastrowid
    cur.execute("INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?,?)",
                (album_id, artist_id))
    track_ids = []
    for title, number, disc in tracks:
        cur.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number, disc_number)"
            " VALUES(?,?,?,?)", (album_id, title, number, disc))
        track_id = cur.lastrowid
        cur.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, position) VALUES(?,?,0)",
            (track_id, artist_id))
        cur.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(?,?)",
                    (track_id, f"/music/Drake/{album_title}/{number:02d} - {title}.flac"))
        track_ids.append(track_id)
    conn.commit()
    return artist_id, album_id, track_ids


def _recorder():
    """Stands in for `build_final_path_for_track` and keeps what it was fed —
    the assertions are about the DATA that reaches the path builder."""
    seen: List[Dict[str, Any]] = []

    def build(context, artist, album_info, file_ext, create_dirs=True):
        seen.append({"context": context, "artist": artist,
                     "album_info": album_info, "ext": file_ext,
                     "create_dirs": create_dirs})
        title = context["track_info"]["name"]
        return f"/music/out/{title}{file_ext}", True

    return build, seen


def _plan(conn, album_id, build, **kwargs):
    return reorganize_plan.plan_album_reorganize(
        conn, album_id,
        build_final_path_fn=build,
        transfer_dir=kwargs.pop("transfer_dir", "/music"),
        resolve_file_path_fn=kwargs.pop("resolve_file_path_fn", lambda p: p),
        **kwargs,
    )


def test_an_album_with_no_source_id_can_be_reorganized(imported_conn):
    """The old planner refused outright with 'No metadata source ID — run
    enrichment first'. Nothing about moving a file needs a provider."""
    conn = imported_conn
    _, album_id, _ = _seed(conn, source_id=None)
    build, seen = _recorder()

    plan = _plan(conn, album_id, build)

    assert plan["status"] == "planned"
    assert len(seen) == 1
    assert plan["tracks"][0]["matched"] is True


def test_the_provider_is_never_asked(imported_conn, monkeypatch):
    conn = imported_conn
    _, album_id, _ = _seed(conn, source_id="sp-album-1")
    build, _seen = _recorder()

    def _boom(*_a, **_k):
        raise AssertionError("reorganize must not call a metadata provider")

    monkeypatch.setattr("core.metadata.album_tracks.get_album_tracks_for_source", _boom)
    monkeypatch.setattr("core.metadata.album_tracks.get_album_for_source", _boom)

    assert _plan(conn, album_id, build)["status"] == "planned"


def test_the_path_uses_the_title_the_page_shows(imported_conn):
    """A hand-set title is the library's title (`lib2_metadata_overrides`), and
    the file has to be named after what the user sees — not after the base row
    the page stopped showing."""
    from core.library2.metadata_overrides import set_field_override

    conn = imported_conn
    _, album_id, track_ids = _seed(conn)
    set_field_override(conn, entity_type="track", entity_id=track_ids[0],
                       field_name="title", value="One Dance (Radio Edit)")
    conn.commit()
    build, seen = _recorder()

    _plan(conn, album_id, build)

    assert seen[0]["context"]["track_info"]["name"] == "One Dance (Radio Edit)"


def test_the_path_uses_the_album_title_the_page_shows(imported_conn):
    from core.library2.metadata_overrides import set_field_override

    conn = imported_conn
    _, album_id, _ = _seed(conn)
    set_field_override(conn, entity_type="release_group", entity_id=album_id,
                       field_name="title", value="Views (Deluxe)")
    conn.commit()
    build, seen = _recorder()

    _plan(conn, album_id, build)

    assert seen[0]["context"]["spotify_album"]["name"] == "Views (Deluxe)"


def test_disc_count_comes_from_the_catalogue(imported_conn):
    """`total_discs` decides whether a `Disc N` folder is created at all, and
    reading it off a live provider tracklist is how a half-downloaded album's
    layout oscillated (#1080)."""
    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=(("A", 1, 1), ("B", 1, 2)))
    build, seen = _recorder()

    _plan(conn, album_id, build)

    assert seen[0]["context"]["spotify_album"]["total_discs"] == 2


def test_the_preview_never_creates_a_folder(imported_conn):
    """#767: a dry run that mkdir'd its destination left empty folders all over
    the library."""
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    build, seen = _recorder()

    _plan(conn, album_id, build)

    assert seen[0]["create_dirs"] is False


def test_two_tracks_landing_on_one_path_are_flagged_as_a_collision(imported_conn):
    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=(("Same", 1, 1), ("Same", 2, 1)))
    build, _seen = _recorder()

    plan = _plan(conn, album_id, build)

    assert [t["collision"] for t in plan["tracks"]] == [True, True]


def test_a_track_whose_file_is_unreachable_is_reported_not_planned(imported_conn):
    """`current_path_abs = ''` reaching the mover is how a failed rename created
    the empty destination folder it then could not fill."""
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    build, _seen = _recorder()

    plan = _plan(conn, album_id, build, resolve_file_path_fn=lambda _p: None)

    track = plan["tracks"][0]
    assert track["file_exists"] is False
    assert track["matched"] is False
    assert track["current_path_abs"] == ""


def test_an_album_with_no_files_says_so(imported_conn):
    conn = imported_conn
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name) VALUES('Drake')")
    artist_id = cur.lastrowid
    cur.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Empty')",
                (artist_id,))
    album_id = cur.lastrowid
    conn.commit()
    build, _seen = _recorder()

    assert _plan(conn, album_id, build)["status"] == "no_tracks"


def test_disc_count_counts_discs_that_have_no_file_yet(imported_conn):
    """ARCH-03: the disc count is a property of the ALBUM, but it was computed
    after the tracks with no file had been filtered out.

    A known two-disc album with only disc 1 downloaded therefore declared
    itself single-disc — and `total_discs_declared=True` tells the shared path
    builder to suppress its own disc detection, so disc 1 was moved OUT of
    `Disc 1/`. The moment the first file of disc 2 landed, the same run moved
    it straight back. That is the #1080 oscillation from the other direction."""
    conn = imported_conn
    _, album_id, track_ids = _seed(conn, tracks=(("A", 1, 1), ("B", 1, 2)))
    # Disc 2's file has not arrived yet; its catalogue row still exists.
    conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (track_ids[1],))
    conn.commit()
    build, seen = _recorder()

    _plan(conn, album_id, build)

    assert len(seen) == 1, "only the track that has a file is planned"
    assert seen[0]["context"]["spotify_album"]["total_discs"] == 2


def test_the_track_count_is_the_releases_not_the_files(imported_conn):
    """$albumtype splits on the track count, and that count is the RELEASE's.
    Counting files planned three downloaded tracks of a twelve-track album
    into Single/, where the download -- which knew the release total --
    never put them."""
    conn = imported_conn
    _, album_id, track_ids = _seed(conn, tracks=tuple((f"T{n}", n, 1) for n in range(1, 13)))
    for track_id in track_ids[3:]:
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (track_id,))
    conn.commit()
    build, seen = _recorder()

    _plan(conn, album_id, build)

    assert len(seen) == 3
    assert {s["context"]["spotify_album"]["total_tracks"] for s in seen} == {12}

    conn.execute("UPDATE lib2_albums SET expected_track_count=14 WHERE id=?", (album_id,))
    conn.commit()
    build, seen = _recorder()
    _plan(conn, album_id, build)
    assert seen[0]["context"]["spotify_album"]["total_tracks"] == 14


def test_release_type_and_secondary_types_reach_the_path_builder(imported_conn):
    """Reorganize must preserve the catalogue's release labels for $albumtype
    and $atypes; losing them silently sends singles/EPs to album folders."""
    conn = imported_conn
    _, album_id, _ = _seed(conn, album_type="ep", secondary_types=["live"])
    build, seen = _recorder()

    _plan(conn, album_id, build)

    album = seen[0]["context"]["spotify_album"]
    assert album["album_type"] == "ep"
    assert album["record_type"] == "ep"
    assert album["secondary_types"] == ["live"]


def test_a_corrected_artist_name_reaches_the_path(imported_conn):
    """ARCH-04: the artist edit dialog writes a `name` override that the page
    honours. Reorganize read `lib2_artists.name` out of the join instead, so it
    kept building folders under the old name."""
    from core.library2.metadata_overrides import set_field_override

    conn = imported_conn
    artist_id, album_id, _ = _seed(conn)
    set_field_override(conn, entity_type="artist", entity_id=artist_id,
                       field_name="name", value="Corrected Artist")
    conn.commit()
    build, seen = _recorder()

    plan = _plan(conn, album_id, build)

    assert plan["artist"] == "Corrected Artist"
    assert seen[0]["artist"]["name"] == "Corrected Artist"
    assert seen[0]["context"]["track_info"]["artists"][0]["name"] == "Corrected Artist"


def test_a_track_landing_on_an_unchanged_file_is_a_collision(imported_conn):
    """An `unchanged` track is one already sitting at its destination. It never
    moves — but it is still the file another track would land on top of, and
    the detection used to skip unchanged rows outright, so the single most
    destructive shape was the one it could not see: a second track replacing a
    file the plan reported as needing no work at all.

    The occupant stays unflagged (it has nothing to skip); the mover is the one
    that must not run."""
    conn = imported_conn
    _, album_id, track_ids = _seed(conn, tracks=(("Keep", 1, 1), ("Move", 2, 1)))
    conn.execute("UPDATE lib2_track_files SET path='/music/out/Keep.flac' "
                 "WHERE track_id=?", (track_ids[0],))
    conn.commit()

    def build(_context, _artist, _album_info, _file_ext, create_dirs=True):
        return "/music/out/Keep.flac", True

    plan = _plan(conn, album_id, build)

    by_title = {t["title"]: t for t in plan["tracks"]}
    assert by_title["Keep"]["unchanged"] is True
    assert by_title["Keep"]["collision"] is False
    assert by_title["Move"]["collision"] is True



def test_a_file_already_in_place_is_unchanged_under_any_spelling(imported_conn, tmp_path):
    """#1080: an album that is already organized must plan as `unchanged`, or
    every run rewrites it. The catalogue often stores another spelling of the
    same location than the path builder returns: a media-server mount reached
    through a symlink, a `.` segment. Both name the file it would move, so
    neither may count as a move."""
    conn = imported_conn
    _, album_id, track_ids = _seed(conn, tracks=(("Linked", 1, 1), ("Dotted", 2, 1), ("Moves", 3, 1)))
    real = tmp_path / "lib" / "Drake" / "Views"
    real.mkdir(parents=True)
    (tmp_path / "mount").symlink_to(tmp_path / "lib")
    for name in ("Linked", "Dotted", "Moves"):
        (real / f"{name}.flac").write_bytes(b"audio")
    stored = {
        track_ids[0]: tmp_path / "mount" / "Drake" / "Views" / "Linked.flac",
        track_ids[1]: f"{tmp_path}/lib/./Drake/Views/Dotted.flac",
        track_ids[2]: real / "Moves.flac",
    }
    for track_id, path in stored.items():
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?", (str(path), track_id))
    conn.commit()

    def build(context, _artist, _album_info, file_ext, create_dirs=True):
        title = context["track_info"]["name"]
        folder = real if title != "Moves" else tmp_path / "lib" / "Drake" / "Elsewhere"
        return str(folder / f"{title}{file_ext}"), True

    plan = _plan(conn, album_id, build, transfer_dir=str(tmp_path / "lib"))

    by_title = {t["title"]: t for t in plan["tracks"]}
    assert by_title["Linked"]["unchanged"] is True
    assert by_title["Dotted"]["unchanged"] is True
    assert by_title["Moves"]["unchanged"] is False

# ── the release type a download filed the album under (upstream 558d96864) ──

class _Cfg:
    def __init__(self, vals):
        self.vals = vals

    def get(self, key, default=None):
        return self.vals.get(key, default)


def _real_builder(monkeypatch, tmp_path):
    """The real path builder with an $albumtype template, so the assertion is
    about the folder a file actually lands in."""
    from core.imports import paths

    monkeypatch.setattr(paths, "_get_config_manager", lambda: _Cfg({
        "file_organization.templates": {
            "album_path": "$albumartist/$albumtype/$album/$track - $title"},
        "file_organization.enabled": True,
        "soulseek.transfer_path": str(tmp_path),
    }))
    return paths.build_final_path_for_track


def _download_filing(monkeypatch, tmp_path, *, source, record_type, tracks, locked=False):
    """What a download's path builder decides and leaves on its context."""
    from core.library_reorganize import _build_album_info, _build_post_process_context

    build = _real_builder(monkeypatch, tmp_path)
    ctx = _build_post_process_context(
        {"id": "AL9", "name": "Views", "release_date": "2016-01-01",
         "total_tracks": tracks, "images": [{"url": ""}]},
        {"name": "One Dance", "track_number": 1, "disc_number": 1,
         "artists": [{"name": "Drake"}]},
        "Drake", "Views", 1, record_type=record_type)
    ctx["source"] = source
    ctx["spotify_album"]["album_type_locked"] = locked
    path, _ = build(ctx, ctx["spotify_artist"], _build_album_info(ctx), ".flac",
                    create_dirs=False)
    return ctx, os.path.basename(os.path.dirname(os.path.dirname(path)))


def _reorganized_type_folder(conn, album_id, monkeypatch, tmp_path):
    plan = reorganize_plan.plan_album_reorganize(
        conn, album_id, build_final_path_fn=_real_builder(monkeypatch, tmp_path),
        transfer_dir=str(tmp_path), resolve_file_path_fn=lambda p: p)
    return os.path.basename(os.path.dirname(os.path.dirname(plan["tracks"][0]["new_path_abs"])))


@pytest.mark.parametrize(("source", "record_type", "tracks", "locked", "folder"), [
    ("deezer", "single", 5, False, "Single"),   # deezer labels its singles itself
    ("deezer", "ep", 9, False, "EP"),
    ("spotify", "single", 5, False, "EP"),      # spotify's EP-as-single splits
    ("deezer", "album", 3, True, "Album"),      # locked to its artist-page section
])
def test_reorganize_files_a_release_where_its_download_did(
        imported_conn, monkeypatch, tmp_path, source, record_type, tracks, locked, folder):
    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=tuple((f"T{n}", n, 1) for n in range(1, tracks + 1)))
    conn.execute("UPDATE lib2_albums SET album_type=? WHERE id=?", (record_type, album_id))
    ctx, download_folder = _download_filing(
        monkeypatch, tmp_path, source=source, record_type=record_type, tracks=tracks,
        locked=locked)
    assert download_folder == folder

    reorganize_plan.record_filed_release(conn, album_id, ctx)
    conn.commit()

    assert _reorganized_type_folder(conn, album_id, monkeypatch, tmp_path) == folder


def test_without_a_recorded_filing_the_catalogue_type_is_split_by_count(
        imported_conn, monkeypatch, tmp_path):
    """Albums downloaded before the filing was kept: the catalogue type and the
    release's track count, as before."""
    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=tuple((f"T{n}", n, 1) for n in range(1, 6)))
    conn.execute("UPDATE lib2_albums SET album_type='single' WHERE id=?", (album_id,))
    conn.commit()

    assert _reorganized_type_folder(conn, album_id, monkeypatch, tmp_path) == "EP"


def test_a_type_set_by_hand_beats_the_recorded_filing(imported_conn, monkeypatch, tmp_path):
    from core.library2.metadata_overrides import set_field_override

    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=tuple((f"T{n}", n, 1) for n in range(1, 6)))
    conn.execute("UPDATE lib2_albums SET album_type='single' WHERE id=?", (album_id,))
    ctx, _ = _download_filing(monkeypatch, tmp_path, source="deezer", record_type="single",
                              tracks=5)
    reorganize_plan.record_filed_release(conn, album_id, ctx)
    set_field_override(conn, entity_type="release_group", entity_id=album_id,
                       field_name="album_type", value="album")
    conn.commit()

    assert _reorganized_type_folder(conn, album_id, monkeypatch, tmp_path) == "Album"


def test_recorded_secondary_types_fill_only_an_empty_list(imported_conn):
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    ctx = {"_filed_release": {"type": "ep", "total_tracks": 5, "source": "musicbrainz",
                              "locked": False, "secondary_types": ["live"]}}
    reorganize_plan.record_filed_release(conn, album_id, ctx)
    row = conn.execute("SELECT filed_release, secondary_types FROM lib2_albums WHERE id=?",
                       (album_id,)).fetchone()
    assert json.loads(row["secondary_types"]) == ["live"]
    assert json.loads(row["filed_release"]) == {
        "type": "ep", "total_tracks": 5, "source": "musicbrainz", "locked": False,
        "disambiguation": ""}

    conn.execute("UPDATE lib2_albums SET secondary_types='[\"soundtrack\"]' WHERE id=?",
                 (album_id,))
    reorganize_plan.record_filed_release(conn, album_id, ctx)
    row = conn.execute("SELECT secondary_types FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
    assert json.loads(row["secondary_types"]) == ["soundtrack"]


# ── #1299: a release's disambiguation keeps its own folder through reorganize ──

def _plain_builder(monkeypatch, tmp_path, *, auto=True):
    from core.imports import paths

    monkeypatch.setattr(paths, "_get_config_manager", lambda: _Cfg({
        "file_organization.templates": {"album_path": "$albumartist/$album/$track - $title"},
        "file_organization.enabled": True,
        "file_organization.auto_disambiguation": auto,
        "soulseek.transfer_path": str(tmp_path),
    }))
    return paths.build_final_path_for_track


def _album_folder(conn, album_id, build, tmp_path, resolve=lambda p: p):
    plan = reorganize_plan.plan_album_reorganize(
        conn, album_id, build_final_path_fn=build, transfer_dir=str(tmp_path),
        resolve_file_path_fn=resolve)
    return os.path.basename(os.path.dirname(plan["tracks"][0]["new_path_abs"]))


def _downloaded_with(monkeypatch, tmp_path, disambiguation):
    from core.library_reorganize import _build_album_info, _build_post_process_context

    build = _plain_builder(monkeypatch, tmp_path)
    ctx = _build_post_process_context(
        {"id": "MB1", "name": "Views", "release_date": "2016-01-01", "total_tracks": 1,
         "images": [{"url": ""}], "disambiguation": disambiguation},
        {"name": "One Dance", "track_number": 1, "disc_number": 1,
         "artists": [{"name": "Drake"}]},
        "Drake", "Views", 1, record_type="album")
    path, _ = build(ctx, ctx["spotify_artist"], _build_album_info(ctx), ".flac",
                    create_dirs=False)
    return ctx, os.path.basename(os.path.dirname(path))


def test_a_disambiguated_release_stays_in_the_folder_its_download_made(
        imported_conn, monkeypatch, tmp_path):
    """import, press reorganize, nothing moves: the download filed it under
    "Views (baby punk version)" and reorganize used to pull it into "Views",
    on top of the other release of that name"""
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    ctx, download_folder = _downloaded_with(monkeypatch, tmp_path, "baby punk version")
    assert download_folder == "Views (baby punk version)"

    reorganize_plan.record_filed_release(conn, album_id, ctx)
    conn.commit()

    assert _album_folder(conn, album_id, _plain_builder(monkeypatch, tmp_path), tmp_path) == \
        "Views (baby punk version)"


def test_an_upgraded_album_reads_the_disambiguation_off_its_files(
        imported_conn, monkeypatch, tmp_path):
    """3.6.1 libraries have no recorded filing: the file's MusicBrainz album
    comment answers, the way 3.6.1's reorganize read it"""
    from tests.test_album_consistency_adopt import _make_flac

    conn = imported_conn
    _, album_id, _ = _seed(conn)
    song = tmp_path / "song.flac"
    _make_flac(song, {"MUSICBRAINZ_ALBUMCOMMENT": "baby punk version"})

    folder = _album_folder(conn, album_id, _plain_builder(monkeypatch, tmp_path), tmp_path,
                           resolve=lambda _p: str(song))

    assert folder == "Views (baby punk version)"


def test_a_recorded_plain_filing_wins_over_a_tag(imported_conn, monkeypatch, tmp_path):
    """a download that filed it plain stays plain even if a later tag says otherwise"""
    from tests.test_album_consistency_adopt import _make_flac

    conn = imported_conn
    _, album_id, _ = _seed(conn)
    ctx, download_folder = _downloaded_with(monkeypatch, tmp_path, "")
    assert download_folder == "Views"
    reorganize_plan.record_filed_release(conn, album_id, ctx)
    conn.commit()
    song = tmp_path / "song.flac"
    _make_flac(song, {"MUSICBRAINZ_ALBUMCOMMENT": "baby punk version"})

    assert _album_folder(conn, album_id, _plain_builder(monkeypatch, tmp_path), tmp_path,
                         resolve=lambda _p: str(song)) == "Views"


def test_the_auto_disambiguation_setting_still_decides(imported_conn, monkeypatch, tmp_path):
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    ctx, _ = _downloaded_with(monkeypatch, tmp_path, "baby punk version")
    reorganize_plan.record_filed_release(conn, album_id, ctx)
    conn.commit()

    assert _album_folder(conn, album_id, _plain_builder(monkeypatch, tmp_path, auto=False),
                         tmp_path) == "Views"


# --- 3.6.1 lossy-copy twins an upgraded library never catalogued ---------------


def _lossy_copy(monkeypatch, enabled=True, codec="opus"):
    from core.settings import config_manager
    real = config_manager.get
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: (
        enabled if key == "lossy_copy.enabled" else codec if key == "lossy_copy.codec"
        else real(key, default)))


def _twin_on_disk(tmp_path, twin_ext=".opus"):
    from tests.test_album_consistency_adopt import _make_flac
    folder = tmp_path / "old" / "Views"
    folder.mkdir(parents=True)
    song = folder / "01 - One Dance.flac"
    _make_flac(song, {})
    twin = folder / f"01 - One Dance{twin_ext}"
    twin.write_bytes(b"lossy copy")
    return song, twin


def _siblings(conn, album_id, monkeypatch, tmp_path, song):
    plan = reorganize_plan.plan_album_reorganize(
        conn, album_id, build_final_path_fn=_plain_builder(monkeypatch, tmp_path),
        transfer_dir=str(tmp_path), resolve_file_path_fn=lambda _p: str(song))
    return plan["tracks"][0]["sibling_files"]


def test_the_lossy_copy_no_row_knows_travels_with_its_track(imported_conn, monkeypatch, tmp_path):
    """an upgraded 3.6.1 library catalogued the flac only; its opus copy
    stayed in the old folder and the folder never emptied (Foxxify)"""
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    song, twin = _twin_on_disk(tmp_path)
    _lossy_copy(monkeypatch)

    siblings = _siblings(conn, album_id, monkeypatch, tmp_path, song)

    assert siblings == [{"file_id": None, "source_db_path": None,
                         "current_path_abs": str(twin), "uncatalogued": True}]


def test_a_same_named_file_the_lossy_copy_does_not_explain_stays(imported_conn, monkeypatch, tmp_path):
    conn = imported_conn
    _, album_id, _ = _seed(conn)
    song, _twin = _twin_on_disk(tmp_path, twin_ext=".mp3")
    _lossy_copy(monkeypatch, codec="opus")      # an mp3 is no opus copy
    assert _siblings(conn, album_id, monkeypatch, tmp_path, song) == []

    _lossy_copy(monkeypatch, enabled=False)     # no lossy copy at all
    assert _siblings(conn, album_id, monkeypatch, tmp_path, song) == []


def test_another_tracks_file_is_never_carried_as_a_twin(imported_conn, monkeypatch, tmp_path):
    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=(("One Dance", 1, 1), ("Hype", 2, 1)))
    song, twin = _twin_on_disk(tmp_path)
    other = conn.execute("SELECT id FROM lib2_tracks WHERE title='Hype'").fetchone()[0]
    conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                 ("/server/Views/01 - One Dance.opus", other))
    conn.commit()
    _lossy_copy(monkeypatch)

    plan = reorganize_plan.plan_album_reorganize(
        conn, album_id, build_final_path_fn=_plain_builder(monkeypatch, tmp_path),
        transfer_dir=str(tmp_path),
        resolve_file_path_fn=lambda p: str(twin) if p.endswith(".opus") else str(song))
    first = next(t for t in plan["tracks"] if t["title"] == "One Dance")
    assert first["sibling_files"] == []


def test_reorganize_dates_an_album_the_way_its_download_did():
    """a download files under the album's year when its release_date is
    another edition's (core.library2.release_dates). a reorganize preferring
    the release_date moved those files to a second [year] folder."""
    from core.library2.reorganize_plan import _as_provider_album

    album = {"title": "Different Route", "year": 2017, "release_date": "2021-03-05"}
    assert _as_provider_album(album, 6, 1)["release_date"] == "2017"
    album = {"title": "Different Route", "year": 2017, "release_date": "2017-08-25"}
    assert _as_provider_album(album, 6, 1)["release_date"] == "2017-08-25"
    album = {"title": "Different Route", "year": 2017, "release_date": None}
    assert _as_provider_album(album, 6, 1)["release_date"] == "2017"


def test_reorganize_files_explicit_and_artist_identity_like_the_download(imported_conn):
    """#1859/#1860: $explicit, $contentrating and $albumartistinfo. the catalogue
    planner never handed the path builder the flags or the artist's mbid, so a
    reorganize stripped [E] off a folder the next download put back."""
    conn = imported_conn
    artist_id, album_id, track_ids = _seed(conn)
    conn.execute("UPDATE lib2_tracks SET explicit=1 WHERE id=?", (track_ids[0],))
    conn.execute("UPDATE lib2_albums SET explicit=1 WHERE id=?", (album_id,))
    conn.execute("UPDATE lib2_artists SET musicbrainz_id='mb-drake' WHERE id=?", (artist_id,))
    conn.commit()
    build, seen = _recorder()

    _plan(conn, album_id, build)

    context = seen[0]["context"]
    assert context["track_info"]["explicit"] is True
    assert context["spotify_album"]["explicit"] is True
    assert context["spotify_artist"]["musicbrainz_id"] == "mb-drake"


def test_reorganize_uses_an_explicit_flag_set_by_hand(imported_conn):
    """#2009: the explicit flag a user set on the track or album page was
    ignored; reorganize read the raw column, so $explicit rendered nothing"""
    from core.library2.metadata_overrides import set_field_override
    conn = imported_conn
    _artist_id, album_id, track_ids = _seed(conn)
    conn.execute("UPDATE lib2_tracks SET explicit=NULL WHERE id=?", (track_ids[0],))
    conn.execute("UPDATE lib2_albums SET explicit=NULL WHERE id=?", (album_id,))
    set_field_override(conn, entity_type="track", entity_id=track_ids[0], field_name="explicit", value=True)
    set_field_override(conn, entity_type="release_group", entity_id=album_id, field_name="explicit", value=True)
    conn.commit()
    build, seen = _recorder()

    _plan(conn, album_id, build)

    context = seen[0]["context"]
    assert context["track_info"]["explicit"] is True
    assert context["spotify_album"]["explicit"] is True


def test_reorganize_refuses_an_unknown_artist_album(imported_conn):
    """3.6.1 refused placeholder metadata and pointed at Fix Unknown Artists.
    planning it moved a hand-sorted folder into 'Unknown Artist/'."""
    conn = imported_conn
    artist_id, album_id, _ = _seed(conn, album_title="OK Computer")
    conn.execute("UPDATE lib2_artists SET name='Unknown Artist' WHERE id=?", (artist_id,))
    conn.commit()
    build, seen = _recorder()

    plan = _plan(conn, album_id, build)

    assert plan["status"] == "placeholder_metadata"
    assert "Fix Unknown Artists" in plan["error"]
    assert seen == []


def test_reorganize_refuses_an_album_titled_with_an_id(imported_conn):
    conn = imported_conn
    _, album_id, _ = _seed(conn, album_title="1234567890")
    build, seen = _recorder()

    assert _plan(conn, album_id, build)["status"] == "placeholder_metadata"
    assert seen == []


# ── #2044 follow-up: Reorganize on a multi-track single ──────────────────────

def test_reorganize_numbers_each_track_of_a_multi_track_single(imported_conn, monkeypatch, tmp_path):
    """Ericsson's library, Nov 13 2026: "How You Love Me (remixes)", a 4-track
    single, came out of a Reorganize as four files numbered 01 on his
    customized Single Path Template. the download-side fix has its own test;
    this is the same release through Reorganize, with his exact templates."""
    from core.imports import paths

    monkeypatch.setattr(paths, "_get_config_manager", lambda: _Cfg({
        "file_organization.templates": {
            "album_path": "$albumartist ($albumartistdisambiguation)/$albumtype/"
                          "$albumartist - $album ($year)/$disc-$track - $title",
            "single_path": "$albumartist ($albumartistdisambiguation)/$albumtype/"
                           "$albumartist - $album ($year)/$track - $title",
        },
        "file_organization.enabled": True,
        "soulseek.transfer_path": str(tmp_path),
    }))
    titles = ("How You Love Me (Arston remix)", "How You Love Me (Kill FM)",
              "How You Love Me (Lazy Rich remix)", "How You Love Me (Panda remix)")
    _, album_id, _ = _seed(imported_conn, album_title="How You Love Me (remixes)", year=2014,
                           album_type="single",
                           tracks=tuple((title, n, 1) for n, title in enumerate(titles, 1)))

    plan = reorganize_plan.plan_album_reorganize(
        imported_conn, album_id, build_final_path_fn=paths.build_final_path_for_track,
        transfer_dir=str(tmp_path), resolve_file_path_fn=lambda p: p)

    names = sorted(os.path.basename(t["new_path_abs"]) for t in plan["tracks"])
    assert names == [f"{n:02d} - {title}.flac" for n, title in enumerate(titles, 1)]


# ── #2195: $quality comes from the file, as a download fills it ─────────────

def _quality_setup(conn, monkeypatch, tmp_path, template):
    from core.imports import file_ops, paths

    monkeypatch.setattr(paths, "_get_config_manager", lambda: _Cfg({
        "file_organization.templates": {"album_path": template},
        "file_organization.enabled": True,
        "soulseek.transfer_path": str(tmp_path),
    }))
    asked = []

    def _quality(path, **_k):
        asked.append(path)
        return "FLAC 24bit_44.1kHz"

    monkeypatch.setattr(file_ops, "get_audio_quality_string", _quality)
    _, album_id, _ = _seed(conn, album_title="Ballbreaker", tracks=(("Hard As a Rock", 1, 1),))
    on_disk = tmp_path / "01 - Hard As a Rock.flac"
    on_disk.write_bytes(b"x")
    plan = reorganize_plan.plan_album_reorganize(
        conn, album_id, build_final_path_fn=paths.build_final_path_for_track,
        transfer_dir=str(tmp_path), resolve_file_path_fn=lambda p: str(on_disk))
    return plan, asked, str(on_disk)


def test_a_rename_keeps_quality_in_the_name(imported_conn, monkeypatch, tmp_path):
    plan, asked, on_disk = _quality_setup(
        imported_conn, monkeypatch, tmp_path,
        "$albumartist/$album ($year)/$albumartist - $album - $track - $title - $quality")
    assert asked == [on_disk]
    name = os.path.basename(plan["tracks"][0]["new_path_abs"])
    assert name.endswith("Hard As a Rock - FLAC 24bit_44.1kHz.flac"), name


def test_files_are_not_opened_when_no_template_uses_quality(imported_conn, monkeypatch, tmp_path):
    plan, asked, _ = _quality_setup(
        imported_conn, monkeypatch, tmp_path, "$albumartist/$album/$track - $title")
    assert asked == []
    assert os.path.basename(plan["tracks"][0]["new_path_abs"]) == "01 - Hard As a Rock.flac"


# ── disc folders of an album whose tracks no edition places ─────────────────

@pytest.mark.parametrize(("template", "media", "expected"), [
    # an unplaced track's disc was blanked: the album planned as one disc, disc 1 moved out
    ("$albumartist/$album/$track - $title", [],
     ["Drake/Views/Disc 1/01 - Side A.flac", "Drake/Views/Disc 2/01 - Side B.flac"]),
    ("$albumartist/$album/$media $disc/$track - $title", ["CD", "Vinyl"],
     ["Drake/Views/CD 01/01 - Side A.flac", "Drake/Views/Vinyl 02/01 - Side B.flac"]),
    # a per-disc entry renders at its own disc, not its place in the list
    ("$albumartist/$album/$media $disc/$track - $title",
     [{"format": "Vinyl", "disc": 2}, {"format": "CD", "disc": 1}],
     ["Drake/Views/CD 01/01 - Side A.flac", "Drake/Views/Vinyl 02/01 - Side B.flac"]),
], ids=["disc_folders", "media_and_disc", "media_stored_per_disc"])
def test_unbound_tracks_keep_their_disc_folders(
        imported_conn, monkeypatch, tmp_path, template, media, expected):
    from core.imports import paths

    _, album_id, _ = _seed(imported_conn, tracks=(("Side A", 1, 1), ("Side B", 1, 2)))
    imported_conn.execute(
        "INSERT INTO lib2_release_editions(release_group_id, is_default, media) VALUES(?,1,?)",
        (album_id, json.dumps(media)))
    monkeypatch.setattr(paths, "_get_config_manager", lambda: _Cfg({
        "file_organization.templates": {"album_path": template},
        "file_organization.enabled": True,
        "soulseek.transfer_path": str(tmp_path),
    }))
    plan = _plan(imported_conn, album_id, paths.build_final_path_for_track, transfer_dir=str(tmp_path))

    assert [os.path.relpath(t["new_path_abs"], str(tmp_path)).replace(os.sep, "/")
            for t in plan["tracks"]] == expected


def test_media_by_disc_fills_gaps_and_falls_back_to_list_order():
    by_disc = reorganize_plan._media_by_disc

    assert by_disc([{"format": "CD", "disc": 3}, {"format": "Vinyl", "disc": 1}]) == ["Vinyl", None, "CD"]
    assert by_disc([{"format": "CD"}, {"format": "Vinyl", "disc": "x"}]) == ["CD", "Vinyl"]
    assert by_disc([{"format": "", "disc": 1}, {"format": "Vinyl", "disc": 2}]) == ["", "Vinyl"]
    assert by_disc(["CD", "Digital Media"]) == ["CD", "Digital Media"]
    assert by_disc([]) == [] and by_disc(None) == []
